"""Compiled MS/MS reference libraries: built from MSP files, read without
being held in memory.

Each library is a directory under ``config.MSMS_DIR``:

``library.json``
    Its name and label, ion mode, who may search it (``public``, or ``cms``
    for CMS members only), counts, and an ``id`` that is new with every build.
``precursor.npy``
    float64 per spectrum, ascending: spectra are stored in precursor order.
``neutral.npy``, ``neutral_order.npy``, ``neutral_sorted.npy``
    The neutral mass each spectrum's precursor type gives (NaN when the type
    cannot be read), and the spectra that have one, in order of that mass.
``structure.npy``
    int64 per spectrum: a hash of the first InChIKey block, so spectra of one
    structure can be counted once across libraries; -1 when there is none.
``ptr.npy``, ``mz.npy``, ``weight.npy``
    The cleaned peaks (``plotdata.msms.clean_peaks``); spectrum ``i`` is
    ``ptr[i]:ptr[i + 1]``.
``bin_ptr.npy``, ``bin_spectrum.npy``, ``bin_weight.npy``
    The same peaks grouped by m/z bin, for the analogue search's screen.
``meta.sqlite``
    Names, formulae, structures and the rest of the text, looked up only for
    the spectra being shown or filtered.

The arrays are opened memory-mapped. The operating system reads in the pages
a search touches and can drop them again when memory is short, so an open
library of a million spectra adds almost nothing to the server process's own
memory, and the text is never loaded as a whole.
"""

import bisect
import hashlib
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from pathlib import Path

import numpy as np

from . import config
from .plotdata import formula

FORMAT = 1
ACCESS = ('public', 'cms')
BIN_WIDTH = 0.02          # Da; the analogue screen's m/z bins
META = ('name', 'formula', 'ontology', 'inchikey', 'smiles')
SPECTRUM_META = ('precursortype', 'collisionenergy', 'instrument', 'source')
IONMODES = {'positive': 'pos', 'negative': 'neg'}


# --- precursor types --------------------------------------------------------

ISOTOPE = 1.003355        # 13C - 12C, for NIST's ``+2i`` (an isotope precursor)
# Abbreviations used in precursor types, as formulae.
ALIASES = {'FA': 'CH2O2', 'Hac': 'C2H4O2', 'HAc': 'C2H4O2', 'ACN': 'C2H3N', 'MeOH': 'CH4O',
           'DMSO': 'C2H6OS', 'IsoProp': 'C3H8O', 'TFA': 'C2HF3O2'}
_ION = re.compile(r'^\[(\d*)M((?:[+-][^\[\]]+?)*)\](\d*)([+-])$')
_TERM = re.compile(r'([+-])(\d*)([A-Za-z][A-Za-z0-9]*)')
_SIGN = {'pos': '+', 'neg': '-'}


def precursor_ion(label, mode=None):
    """``(molecules, charge, mass added)`` for a precursor type such as
    ``[M+H]+``, ``[2M-2H+Na]-`` or ``[M+H-C6H10O5]+``, so that the ion's m/z
    is ``(molecules * M + added) / charge``. None when it cannot be read
    (``NA``, ``[Unknown]+``, a permanent cation's ``[Cat]+``). Of two types
    written as one (``[M+CH3COO]-/[M-CH3]-``) the first is taken, and a
    radical's mark (``[M]+.``) is ignored. With the library's ``mode``, a type
    missing its brackets or its sign (``M+H``, ``[M-H]``) is read as that
    mode's."""
    text = str(label or '').split('/')[0].strip().rstrip('.*')
    if mode in _SIGN and text:
        if not text.startswith('['):
            text = f'[{text}]'
        if text.endswith(']'):
            text += _SIGN[mode]
    match = _ION.match(text)
    if not match:
        return None
    molecules = int(match.group(1) or 1)
    charge = int(match.group(3) or 1)
    sign = 1 if match.group(4) == '+' else -1
    body = match.group(2)
    added, at = 0.0, 0
    for term in _TERM.finditer(body):
        if term.start() != at:
            return None
        at = term.end()
        count = int(term.group(2) or 1)
        token = term.group(3)
        if token == 'i':
            mass = ISOTOPE
        else:
            parsed = formula.parse(ALIASES.get(token, token))
            if parsed is None or parsed[1]:
                return None
            mass = formula.mass(parsed[0])
        added += (1 if term.group(1) == '+' else -1) * count * mass
    if at != len(body) or molecules < 1 or charge < 1:
        return None
    # A cation is short of the electrons its charge took; an anion has them over.
    added -= sign * charge * formula.ELECTRON
    return molecules, charge, added


def neutral_mass(precursor, label):
    ion = precursor_ion(label)
    if ion is None:
        return float('nan')
    molecules, charge, added = ion
    return (precursor * charge - added) / molecules


def structure_hash(inchikey):
    """An int64 for the first InChIKey block (the skeleton), -1 if none."""
    block = str(inchikey or '').split('-')[0].strip().upper()
    if not block:
        return -1
    return int.from_bytes(hashlib.blake2b(block.encode(), digest_size=8).digest(),
                          'little') & 0x7FFF_FFFF_FFFF_FFFF


# --- reading MSP ------------------------------------------------------------

def records(path):
    """``(fields, peaks)`` per record; field names lower-cased."""
    fields, peaks = {}, []
    with open(path, encoding='utf-8', errors='replace') as handle:
        for line in handle:
            line = line.strip()
            if not line:
                if fields:
                    yield fields, peaks
                fields, peaks = {}, []
                continue
            if line[0].isdigit():
                parts = line.replace(',', ' ').split()
                if len(parts) >= 2:
                    try:
                        peaks.append((float(parts[0]), float(parts[1])))
                    except ValueError:
                        pass
                continue
            key, _, value = line.partition(':')
            fields[key.strip().lower()] = value.strip()
    if fields:
        yield fields, peaks


def detect_mode(path):
    """The ion mode of the first record that states one, or None."""
    with open(path, encoding='utf-8', errors='replace') as handle:
        for line in handle:
            key, _, value = line.partition(':')
            if key.strip().lower() == 'ionmode':
                return IONMODES.get(value.strip().lower())
    return None


def _source(comment):
    """Where a spectrum came from, as its comment says: ``library=`` in the
    merged files, ``origin=`` in MS-DIAL's."""
    for part in str(comment or '').split(';'):
        key, _, value = part.strip().partition('=')
        if key.strip().lower() in ('library', 'origin') and value.strip():
            return value.strip()
    return ''


# --- building ---------------------------------------------------------------

def build(msp, out_dir, name, label=None, access='public', mode=None, log=print):
    """Compile ``msp`` into ``out_dir/name``. The library is written beside
    it and moved into place at the end, so a server never sees half of one.
    Returns ``library.json``'s contents."""
    from .plotdata.hits import canonical_smiles
    from .plotdata.msms import clean_peaks
    if access not in ACCESS:
        raise ValueError(f'access must be one of {", ".join(ACCESS)}')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', name):
        raise ValueError('a library name may use letters, digits, ".", "-" and "_" only')
    mode = mode or detect_mode(msp) or 'pos'
    started = time.time()

    precursors, neutrals, structures, mzs, weights = [], [], [], [], []
    entries, entry_ids, spectrum_text = [], {}, []
    smiles_cache, ions = {}, {}
    skipped = 0
    for fields, peaks in records(msp):
        # A record that states no mode is taken to be of the library's mode.
        if IONMODES.get(fields.get('ionmode', '').lower(), mode) != mode:
            skipped += 1
            continue
        try:
            precursor = float(fields.get('precursormz', ''))
        except ValueError:
            skipped += 1
            continue
        mz, weight = clean_peaks(np.array(peaks, dtype=float).reshape(-1, 2))
        if mz.size < 3:
            skipped += 1
            continue
        precursortype = fields.get('precursortype', '')
        if precursortype not in ions:
            ions[precursortype] = precursor_ion(precursortype, mode)
        ion = ions[precursortype]
        neutrals.append((precursor * ion[1] - ion[2]) / ion[0] if ion else np.nan)
        precursors.append(precursor)
        mzs.append(mz.astype(np.float32))
        weights.append(weight.astype(np.float32))
        smiles = fields.get('smiles', '')
        if smiles not in smiles_cache:
            smiles_cache[smiles] = canonical_smiles(smiles)
        entry = (fields.get('name', '').split(';')[0].strip(), fields.get('formula', ''),
                 fields.get('ontology', ''), fields.get('inchikey', ''), smiles_cache[smiles])
        entry_id = entry_ids.get(entry)
        if entry_id is None:
            entry_id = entry_ids[entry] = len(entries)
            entries.append(entry)
        structures.append(structure_hash(entry[3]))
        spectrum_text.append((entry_id, precursortype, fields.get('collisionenergy', ''),
                              fields.get('instrument') or fields.get('instrumenttype', ''),
                              _source(fields.get('comment'))))
    if not precursors:
        raise ValueError(f'{msp}: no usable {mode} spectra ({skipped} skipped)')

    # Spectra in precursor order: a precursor window is then one slice.
    precursor = np.asarray(precursors, dtype=np.float64)
    order = np.argsort(precursor, kind='stable')
    precursor = precursor[order]
    neutral = np.asarray(neutrals, dtype=np.float64)[order]
    structure = np.asarray(structures, dtype=np.int64)[order]
    sizes = np.array([mzs[i].size for i in order], dtype=np.int64)
    ptr = np.concatenate([[0], np.cumsum(sizes)]).astype(np.int64)
    mz = np.concatenate([mzs[i] for i in order])
    weight = np.concatenate([weights[i] for i in order])
    del mzs, weights
    known = np.flatnonzero(np.isfinite(neutral))
    neutral_order = known[np.argsort(neutral[known], kind='stable')].astype(np.int32)

    # The peaks again, by m/z bin: for each bin, which spectra have a peak in
    # it and how strong. int32 throughout, so scipy can use the arrays as
    # they are on disk rather than copying them.
    bins = np.floor(mz / BIN_WIDTH).astype(np.int64)
    by_bin = np.argsort(bins, kind='stable')
    bin_ptr = np.concatenate([[0], np.cumsum(np.bincount(bins, minlength=int(bins.max()) + 2))])
    spectrum_of_peak = np.repeat(np.arange(len(precursor), dtype=np.int32), sizes)
    bin_spectrum = spectrum_of_peak[by_bin]
    bin_weight = weight[by_bin]
    del bins, by_bin, spectrum_of_peak
    if len(mz) >= 2 ** 31:
        raise ValueError('library too large for 32-bit peak indices')

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    final = out_dir / name
    partial = out_dir / f'.{name}.partial'
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir()
    arrays = {
        'precursor': precursor, 'neutral': neutral, 'neutral_order': neutral_order,
        'neutral_sorted': neutral[neutral_order], 'structure': structure, 'ptr': ptr,
        'mz': mz, 'weight': weight, 'bin_ptr': bin_ptr.astype(np.int32),
        'bin_spectrum': bin_spectrum, 'bin_weight': bin_weight,
    }
    for key, array in arrays.items():
        np.save(partial / f'{key}.npy', np.ascontiguousarray(array))

    conn = sqlite3.connect(partial / 'meta.sqlite')
    try:
        conn.executescript('''
            PRAGMA journal_mode = OFF;
            PRAGMA synchronous = OFF;
            CREATE TABLE entries (id INTEGER PRIMARY KEY, name TEXT, formula TEXT,
                                  ontology TEXT, inchikey TEXT, smiles TEXT);
            CREATE TABLE spectra (id INTEGER PRIMARY KEY, entry INTEGER, precursortype TEXT,
                                  collisionenergy TEXT, instrument TEXT, source TEXT);
        ''')
        conn.executemany('INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?)',
                         ((i, *entry) for i, entry in enumerate(entries)))
        conn.executemany('INSERT INTO spectra VALUES (?, ?, ?, ?, ?, ?)',
                         ((i, *spectrum_text[old]) for i, old in enumerate(order.tolist())))
        conn.commit()
    finally:
        conn.close()

    with_neutral = int(np.isfinite(neutral).sum())
    info = {
        'format': FORMAT, 'id': uuid.uuid4().hex, 'name': name, 'label': label or name,
        'mode': mode, 'access': access, 'spectra': int(len(precursor)), 'peaks': int(len(mz)),
        'entries': len(entries), 'with_neutral_mass': with_neutral, 'skipped': skipped,
        'bin_width': BIN_WIDTH, 'source_file': Path(msp).name,
        'built': time.strftime('%Y-%m-%d %H:%M:%S'),
    }
    (partial / 'library.json').write_text(json.dumps(info, indent=2), encoding='utf-8')
    _swap(partial, final)

    unread = {kind: count for kind, count in _count(text[1] for text in spectrum_text).items()
              if ions.get(kind) is None}
    log(f'{final} ({mode}, {access}): {info["spectra"]:,} spectra, {info["peaks"]:,} peaks, '
        f'{len(entries):,} entries, {skipped:,} skipped, in {time.time() - started:.0f}s')
    log(f'  neutral mass from the precursor type for {with_neutral:,} spectra'
        + (f'; unreadable types: {dict(sorted(unread.items(), key=lambda kv: -kv[1])[:8])}'
           if unread else ''))
    return info


def _swap(partial, final):
    """Put the new library in place of the old. On Linux a running server
    keeps reading the old files until it notices the new ``library.json``;
    Windows refuses to move files a running server has open."""
    old = final.parent / f'.{final.name}.old'
    shutil.rmtree(old, ignore_errors=True)
    try:
        if final.exists():
            os.replace(final, old)
        try:
            os.replace(partial, final)
        except OSError:
            if old.exists() and not final.exists():
                os.replace(old, final)
            raise
    except PermissionError as exc:
        shutil.rmtree(partial, ignore_errors=True)
        raise ValueError(f'{final} is in use, probably by a running MPACT server; '
                         'stop it and build again') from exc
    shutil.rmtree(old, ignore_errors=True)


def _count(values):
    counts = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return counts


# --- reading ----------------------------------------------------------------

class Library:
    """One compiled library, memory-mapped."""

    def __init__(self, directory):
        self.directory = Path(directory)
        self.info = json.loads((self.directory / 'library.json').read_text(encoding='utf-8'))
        if self.info.get('format') != FORMAT:
            raise ValueError(f'{directory}: library format {self.info.get("format")}, '
                             f'expected {FORMAT}; rebuild it')
        self.id = self.info['id']
        self.name = self.info['name']
        self.label = self.info.get('label') or self.name
        self.mode = self.info['mode']
        self.access = self.info['access']
        self.bin_width = float(self.info.get('bin_width', BIN_WIDTH))

        def load(key):
            return np.load(self.directory / f'{key}.npy', mmap_mode='r')
        self.precursor = load('precursor')
        self.neutral = load('neutral')
        self.neutral_order = load('neutral_order')
        self.neutral_sorted = load('neutral_sorted')
        self.structure = load('structure')
        self.ptr = load('ptr')
        self.mz = load('mz')
        self.weight = load('weight')
        self._bins = (load('bin_ptr'), load('bin_spectrum'), load('bin_weight'))
        self.size = len(self.precursor)
        self._matrix = None
        self._lock = threading.Lock()
        self._meta_uri = (self.directory / 'meta.sqlite').resolve().as_uri() + '?mode=ro&immutable=1'

    def peaks(self, index):
        start, stop = int(self.ptr[index]), int(self.ptr[index + 1])
        return np.asarray(self.mz[start:stop]), np.asarray(self.weight[start:stop])

    def window(self, low, high):
        """Indices of spectra whose precursor is in ``[low, high]``."""
        return (int(np.searchsorted(self.precursor, low, side='left')),
                int(np.searchsorted(self.precursor, high, side='right')))

    def candidates(self, mz, window, feature_ions):
        """Spectra whose own ion, or whose neutral mass as one of
        ``feature_ions`` (``(label, mass added)``), is within ``window`` Da
        of ``mz``."""
        lo, hi = self.window(mz - window, mz + window)
        found = [np.arange(lo, hi)]
        for _, added in feature_ions:
            target = mz - added
            lo = np.searchsorted(self.neutral_sorted, target - window, side='left')
            hi = np.searchsorted(self.neutral_sorted, target + window, side='right')
            found.append(np.asarray(self.neutral_order[lo:hi], dtype=np.int64))
        return np.unique(np.concatenate(found))

    @property
    def matrix(self):
        """bins x spectra, sharing the arrays on disk."""
        if self._matrix is None:
            from scipy import sparse
            with self._lock:
                if self._matrix is None:
                    bin_ptr, spectra, weight = self._bins
                    self._matrix = sparse.csr_matrix((weight, spectra, bin_ptr),
                                                     shape=(len(bin_ptr) - 1, self.size),
                                                     copy=False)
        return self._matrix

    def rows(self, indices):
        """``{index: {name, formula, ..., precursortype, source}}``."""
        indices = sorted({int(i) for i in indices})
        out = {}
        if not indices:
            return out
        conn = sqlite3.connect(self._meta_uri, uri=True, check_same_thread=False)
        try:
            for start in range(0, len(indices), 500):
                chunk = indices[start:start + 500]
                marks = ','.join('?' * len(chunk))
                for row in conn.execute(
                        f'SELECT s.id, e.name, e.formula, e.ontology, e.inchikey, e.smiles, '
                        f's.precursortype, s.collisionenergy, s.instrument, s.source '
                        f'FROM spectra s JOIN entries e ON e.id = s.entry WHERE s.id IN ({marks})',
                        chunk):
                    out[row[0]] = dict(zip(META + SPECTRUM_META, row[1:]))
        finally:
            conn.close()
        return out


class LibrarySet:
    """The libraries one search uses, presented as one: spectrum ``i`` of the
    ``k``th library is ``offsets[k] + i``."""

    def __init__(self, libraries):
        self.libraries = list(libraries)
        self.offsets = []
        total = 0
        for lib in self.libraries:
            self.offsets.append(total)
            total += lib.size
        self.size = total
        self.signature = '+'.join(lib.id for lib in self.libraries)
        self.labels = [lib.label for lib in self.libraries]

    def __bool__(self):
        return bool(self.libraries)

    def locate(self, index):
        k = bisect.bisect_right(self.offsets, int(index)) - 1
        return self.libraries[k], int(index) - self.offsets[k]

    def peaks(self, index):
        lib, local = self.locate(index)
        return lib.peaks(local)

    def precursor_at(self, index):
        lib, local = self.locate(index)
        return float(lib.precursor[local])

    def neutral_at(self, index):
        lib, local = self.locate(index)
        return float(lib.neutral[local])

    def structure_at(self, index):
        lib, local = self.locate(index)
        return int(lib.structure[local])

    def structures(self, indices):
        """Skeleton hashes of spectra ``indices`` (-1 for none), in order."""
        indices = np.asarray(indices, dtype=np.int64)
        out = np.full(len(indices), -1, dtype=np.int64)
        for lib, offset in zip(self.libraries, self.offsets):
            inside = (indices >= offset) & (indices < offset + lib.size)
            if inside.any():
                out[inside] = np.asarray(lib.structure[indices[inside] - offset])
        return out

    def library_of(self, index):
        return self.locate(index)[0]

    def candidates(self, mz, window, feature_ions):
        found = [lib.candidates(mz, window, feature_ions) + offset
                 for lib, offset in zip(self.libraries, self.offsets)]
        return np.concatenate(found) if found else np.empty(0, dtype=np.int64)

    def rows(self, indices):
        by_library = {}
        for index in {int(i) for i in indices}:
            k = bisect.bisect_right(self.offsets, index) - 1
            by_library.setdefault(k, []).append(index - self.offsets[k])
        out = {}
        for k, local in by_library.items():
            offset = self.offsets[k]
            for index, row in self.libraries[k].rows(local).items():
                out[index + offset] = {**row, 'library': self.libraries[k].label}
        return out


# --- which libraries there are ----------------------------------------------

_LOCK = threading.Lock()
_OPEN = {}      # directory -> (library.json stamp, Library)


def _stamp(path):
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


def installed():
    """Every library in ``config.MSMS_DIR``, by name."""
    root = Path(config.MSMS_DIR)
    out = []
    try:
        candidates = sorted(entry for entry in root.iterdir()
                            if entry.is_dir() and not entry.name.startswith('.'))
    except OSError:
        return out
    with _LOCK:
        for directory in candidates:
            stamp = _stamp(directory / 'library.json')
            if stamp is None:
                continue
            cached = _OPEN.get(str(directory))
            if cached is None or cached[0] != stamp:
                try:
                    cached = _OPEN[str(directory)] = (stamp, Library(directory))
                except (OSError, ValueError, KeyError):
                    continue
            out.append(cached[1])
    return out


def library_set(mode, access='public'):
    """The libraries for ``mode`` that ``access`` may search: public ones,
    then (for ``cms``) the internal ones."""
    allowed = ('public', 'cms') if access == 'cms' else ('public',)
    chosen = [lib for lib in installed() if lib.mode == mode and lib.access in allowed]
    chosen.sort(key=lambda lib: (ACCESS.index(lib.access), lib.name))
    return LibrarySet(chosen)


def forget():
    """Close every library (tests, and before replacing one on Windows)."""
    with _LOCK:
        _OPEN.clear()
