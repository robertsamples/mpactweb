"""The MS1 compound database: NPAtlas, the supplemental table (SIDERITE
siderophores, the lab's compound list) and COCONUT, merged by structure into
one compiled store (scripts/build_compound_db.py).

Organisms come only from referenced records: each NPAtlas or supplemental
compound's own source organism, and the LOTUS and MIBiG records an
alignment-style taxonomy table keeps. COCONUT's organism lists are not used.

The store is a directory, ``config.COMPOUNDS_DIR``:

``compounds.json``   counts, sources, the chemistry rules it was built with,
                     and an ``id`` that is new with every build
``mass.npy``         float64 neutral monoisotopic mass, ascending: compounds
                     are stored in mass order, so every ion form's m/z
                     (mass + a constant) is in order too
``flags.npy``        uint8: which databases a compound came from, and whether
                     it is a siderophore
``warheads.npy``, ``conjugated.npy``
                     the hit filter's chemistry, worked out at build time
``org_ptr.npy``, ``org_ids.npy``, ``org_compound.npy``
                     compound -> organism links, and each link's compound
``structure.npy``    int64 hash of each compound's InChIKey skeleton (first
                     block), as the MS/MS libraries have one per spectrum:
                     how a library spectrum finds its compound's organisms
``organisms.tsv``    one row per organism: kingdom ... genus, species
``meta.sqlite``      names, formulae, structures, identifiers and synonyms,
                     looked up only for the compounds being shown or filtered

Opened memory-mapped, like the MS/MS libraries (msmslib.py): three quarters
of a million compounds cost the server process a few MB of its own memory.
"""

import functools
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
import pandas as pd

from . import config
from .msmslib import structure_hash

FORMAT = 2
TAXON_LEVELS = ('kingdom', 'phylum', 'class', 'order', 'family', 'genus', 'species')

NPATLAS, COCONUT, SUPPLEMENTAL, SIDEROPHORE = 1, 2, 4, 8

# One name per kingdom-level group. NPAtlas writes its two in the singular,
# and runs set up before the merge carry those.
KINGDOMS = {'bacterium': 'Bacteria', 'bacteria': 'Bacteria', 'fungus': 'Fungi',
            'fungi': 'Fungi', 'plant': 'Plants', 'plants': 'Plants', 'animal': 'Animals',
            'animals': 'Animals', 'alga': 'Algae', 'algae': 'Algae', 'archaea': 'Archaea'}

META = ('name', 'formula', 'inchikey', 'smiles', 'npaid', 'coconut_id', 'sources', 'synonyms')

# Bacterial phyla by their current names, as NPAtlas has them; LOTUS has the
# older ones.
PHYLA = {'actinobacteria': 'Actinomycetota', 'proteobacteria': 'Pseudomonadota',
         'firmicutes': 'Bacillota', 'bacteroidetes': 'Bacteroidota',
         'cyanobacteria': 'Cyanobacteriota', 'chloroflexi': 'Chloroflexota',
         'planctomycetes': 'Planctomycetota', 'verrucomicrobia': 'Verrucomicrobiota',
         'spirochaetes': 'Spirochaetota', 'deinococcus-thermus': 'Deinococcota',
         'acidobacteria': 'Acidobacteriota', 'tenericutes': 'Mycoplasmatota',
         'fusobacteria': 'Fusobacteriota', 'chlamydiae': 'Chlamydiota'}


def kingdom_name(value):
    text = str(value or '').strip()
    return KINGDOMS.get(text.lower(), text)


def phylum_name(value):
    text = str(value or '').strip()
    return PHYLA.get(text.lower(), text)


# Registry numbers and catalogue codes, which COCONUT sometimes gives as a
# compound's name: CAS numbers, and letters then digits (AKOS040735409,
# DTXSID001108936, CHEMBL1234, NSC 5678, ZINC000012345).
_IDENTIFIER = re.compile(r'\d{2,7}-\d{2}-\d|[A-Za-z]{2,}[-_ :]?\d{4,}[\d-]*|InChI=.*|CNP\d+(\.\d+)?')


def is_identifier(text):
    return bool(_IDENTIFIER.fullmatch(str(text).strip()))


def _systematic(text):
    """A systematic name rather than a trivial one: long, or numbered."""
    return len(text) > 60 or ',' in text or '[' in text


def readable_name(candidates):
    """The first trivial name among ``candidates``, else the first that is
    not a registry number, else ''."""
    names = [str(c).strip() for c in candidates if str(c or '').strip()]
    names = [n for n in names if not is_identifier(n)]
    for name in names:
        if not _systematic(name):
            return name
    return names[0] if names else ''


def shown_synonyms(text, limit=8):
    """A compound's synonyms as worth showing: no registry numbers, nothing
    too long to read."""
    return [s for s in str(text or '').split('|')
            if s and len(s) <= 80 and not is_identifier(s)][:limit]


# --- building -----------------------------------------------------------------

def _text(value):
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return ''
    return str(value).strip()


def _block(inchikey):
    return _text(inchikey).split('-')[0].upper()


FP_BITS = 1024


def fingerprint(molecule):
    """The RDKit pattern fingerprint, packed: a structure can contain a
    substructure only if it has every bit the substructure has."""
    from rdkit import DataStructs
    from rdkit.Chem import rdmolops
    bits = np.zeros(FP_BITS, dtype=np.uint8)
    DataStructs.ConvertToNumpyArray(rdmolops.PatternFingerprint(molecule, fpSize=FP_BITS), bits)
    return np.packbits(bits)


def _chemistry_chunk(smiles_list):
    """(warhead labels, conjugated size, fingerprint) per SMILES; (None, -1,
    None) when RDKit cannot read one. Run in worker processes."""
    from .plotdata import hits
    Chem = hits._rdkit()
    out = []
    for smiles in smiles_list:
        try:
            molecule = hits.standardize(Chem.MolFromSmiles(smiles)) if smiles else None
        except Exception:  # noqa: BLE001 - one bad structure must not stop the build
            molecule = None
        if molecule is None:
            out.append((None, -1, None))
            continue
        labels = []
        for label, pattern in hits._patterns():
            if label not in labels and molecule.HasSubstructMatch(pattern):
                labels.append(label)
        out.append((tuple(labels), hits.conjugated_size(molecule), fingerprint(molecule).tobytes()))
    return out


def _chemistry(smiles, workers, log):
    """{smiles: (labels, conjugated)} for every distinct SMILES."""
    distinct = sorted({s for s in smiles if s})
    chunks = [distinct[i:i + 2000] for i in range(0, len(distinct), 2000)]
    started = time.time()
    results = []
    if workers > 1 and len(chunks) > 1:
        import multiprocessing
        with multiprocessing.get_context('spawn').Pool(workers) as pool:
            for i, part in enumerate(pool.imap(_chemistry_chunk, chunks)):
                results.extend(part)
                if i % 50 == 49:
                    log(f'  chemistry: {len(results):,} of {len(distinct):,} structures, '
                        f'{time.time() - started:.0f}s')
    else:
        for chunk in chunks:
            results.extend(_chemistry_chunk(chunk))
    return dict(zip(distinct, results))


def _read_table(path, **kwargs):
    path = Path(path)
    if path.suffix == '.pkl':
        return pd.read_pickle(path)
    sep = '\t' if path.suffix in ('.tsv', '.txt') else ','
    return pd.read_csv(path, sep=sep, dtype=str, keep_default_na=False, **kwargs)


def build(out_dir, npatlas=None, supplemental=None, coconut=None, taxa=None, lineage=None,
          siderite=None, workers=None, log=print):
    """Compile the compound database into ``out_dir``. Every input is
    optional, but at least one compound source is needed.

    ``taxa`` is a table of referenced organism records by structure
    (alignment's ``taxa_clean``: ``ik14, organism, source, keep, group,
    phylum, class, order, family, genus``); rows not kept, and COCONUT's own,
    are left out. ``lineage`` is ``npatlas_taxonomy.tsv`` (genus -> phylum
    ... family) for NPAtlas's organisms; ``siderite`` the siderophore InChIKey
    blocks."""
    from .plotdata.hits import WARHEADS, chemistry_signature
    started = time.time()
    workers = workers or max(1, (os.cpu_count() or 2) - 1)

    # Records: [mass, flags, name, formula, inchikey, smiles, npaid, coconut_id,
    # sources (list), synonyms (list), organisms (list of tuples)].
    records, by_key = [], {}
    lineage_of = {}
    if lineage:
        table = _read_table(lineage)
        for origin, genus, *ranks in zip(*(table[c] for c in (
                'origin_type', 'genus', 'phylum', 'class', 'order', 'family'))):
            lineage_of[(kingdom_name(origin), genus)] = tuple(ranks)

    def curated(path, flag, default_source):
        frame = _read_table(path)
        for row in frame.to_dict('records'):
            try:
                mass = float(row.get('compound_accurate_mass'))
            except (TypeError, ValueError):
                continue
            key = _text(row.get('compound_inchikey')).upper()
            source = _text(row.get('source_database')) or default_source
            kingdom = kingdom_name(row.get('origin_type'))
            genus = _text(row.get('genus'))
            species = ' '.join(filter(None, [genus, _text(row.get('origin_species'))]))
            organisms = []
            if genus or kingdom:
                organisms.append((kingdom, *lineage_of.get((kingdom, genus), ('', '', '', '')),
                                  genus, species))
            synonyms = [s.strip() for s in _text(row.get('synonyms')).split('|') if s.strip()]
            record = [mass, flag | (SIDEROPHORE if source == 'SIDERITE' else 0),
                      _text(row.get('compound_name')), _text(row.get('compound_molecular_formula')),
                      key, _text(row.get('compound_smiles')), _text(row.get('npaid')), '',
                      [source], synonyms, organisms]
            if key and key in by_key:
                continue
            if key:
                by_key[key] = len(records)
            records.append(record)

    if npatlas:
        curated(npatlas, NPATLAS, 'NPAtlas')
        log(f'NPAtlas: {len(records):,} compounds')
    if supplemental:
        before = len(records)
        curated(supplemental, SUPPLEMENTAL, 'Supplemental')
        log(f'supplemental: {len(records) - before:,} compounds')

    if coconut:
        frame = _read_table(coconut, usecols=lambda c: c in (
            'identifier', 'canonical_smiles', 'standard_inchi_key', 'name',
            'exact_molecular_weight', 'molecular_formula', 'synonyms'))
        curated_blocks = {}
        for index, record in enumerate(records):
            curated_blocks.setdefault(_block(record[4]), []).append(index)
        coconut_blocks = {}
        merged = added = 0
        for row in frame.itertuples(index=False):
            key = row.standard_inchi_key.strip().upper()
            identifier = row.identifier.split('.')[0]
            synonyms = [s.strip() for s in row.synonyms.split('|') if s.strip()][:20] \
                if row.synonyms else []
            index = by_key.get(key)
            if index is not None:
                record = records[index]
                record[1] |= COCONUT
                record[7] = record[7] or identifier
                if 'COCONUT' not in record[8]:
                    record[8].append('COCONUT')
                if row.name and row.name.lower() != record[2].lower():
                    record[9].append(row.name)
                merged += 1
                continue
            try:
                mass = float(row.exact_molecular_weight)
            except ValueError:
                continue
            by_key[key] = len(records)
            coconut_blocks.setdefault(_block(key), []).append(len(records))
            # Half of COCONUT has no name, and some names are catalogue codes:
            # a trivial name among the synonyms is better.
            name = readable_name([row.name, *synonyms])
            records.append([mass, COCONUT, name, row.molecular_formula, key,
                            row.canonical_smiles, '', identifier, ['COCONUT'], synonyms, []])
            added += 1
        # A curated compound with no exact COCONUT match is usually COCONUT's
        # one entry for its skeleton with the stereochemistry drawn another
        # way: merged when there is exactly one such entry.
        dropped = set()
        for block, curated_indices in curated_blocks.items():
            candidates = coconut_blocks.get(block, [])
            if len(curated_indices) != 1 or len(candidates) != 1:
                continue
            record = records[curated_indices[0]]
            if record[1] & COCONUT:
                continue
            other = records[candidates[0]]
            record[1] |= COCONUT
            record[7] = other[7]
            record[8].append('COCONUT')
            if other[2] and other[2].lower() != record[2].lower():
                record[9].append(other[2])
            dropped.add(candidates[0])
        if dropped:
            records = [record for i, record in enumerate(records) if i not in dropped]
        log(f'COCONUT: {added - len(dropped):,} compounds added, '
            f'{merged + len(dropped):,} merged into curated ones')
        del frame

    if not records:
        raise ValueError('no compounds: give at least one of npatlas, supplemental, coconut')

    if taxa:
        table = _read_table(taxa)
        if 'keep' in table:
            keep = table['keep'].astype(str).str.lower().isin(('true', '1'))
            table = table[keep]
        table = table[table['source'].isin(('LOTUS', 'MIBiG'))]
        by_block = {}
        for block, group, *ranks in zip(*(table[c] for c in (
                'ik14', 'group', 'phylum', 'class', 'order', 'family', 'genus', 'organism'))):
            phylum, *rest = (_text(rank) for rank in ranks)
            organism = (kingdom_name(group), phylum_name(phylum), *rest)
            by_block.setdefault(block, set()).add(organism)
        linked = 0
        for record in records:
            found = by_block.get(_block(record[4]))
            if found:
                known = set(record[10])
                record[10].extend(sorted(found - known))
                linked += 1
        log(f'referenced organisms (LOTUS, MIBiG) for {linked:,} compounds')
        del table, by_block

    if siderite:
        keys = set(Path(siderite).read_text(encoding='utf-8').split())
        for record in records:
            if _block(record[4]) in keys:
                record[1] |= SIDEROPHORE

    records.sort(key=lambda record: record[0])
    log(f'{len(records):,} compounds; working out the hit filter chemistry '
        f'with {workers} processes')
    chemistry = _chemistry([record[5] for record in records], workers, log)
    labels = list(dict.fromkeys(label for label, _ in WARHEADS))
    bit = {label: 1 << i for i, label in enumerate(labels)}
    warheads = np.zeros(len(records), dtype=np.uint16)
    conjugated = np.full(len(records), -1, dtype=np.int16)
    # A structure RDKit cannot read keeps every bit set, so the substructure
    # screen passes it on to be tried (and fail) as it always has.
    fingerprints = np.full((len(records), FP_BITS // 8), 255, dtype=np.uint8)
    for i, record in enumerate(records):
        found, size, packed = chemistry.get(record[5], (None, -1, None))
        if found is not None:
            warheads[i] = sum(bit[label] for label in found)
            conjugated[i] = min(size, 32767)
            fingerprints[i] = np.frombuffer(packed, dtype=np.uint8)
    del chemistry

    organisms, organism_ids = [], {}
    ptr, ids = [0], []
    for record in records:
        for organism in record[10]:
            index = organism_ids.get(organism)
            if index is None:
                index = organism_ids[organism] = len(organisms)
                organisms.append(organism)
            ids.append(index)
        ptr.append(len(ids))
    ptr = np.asarray(ptr, dtype=np.int32)
    ids = np.asarray(ids, dtype=np.int32)

    out_dir = Path(out_dir)
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    partial = out_dir.parent / f'.{out_dir.name}.partial'
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir()
    arrays = {
        'mass': np.asarray([record[0] for record in records], dtype=np.float64),
        'flags': np.asarray([record[1] for record in records], dtype=np.uint8),
        'warheads': warheads, 'conjugated': conjugated, 'fingerprint': fingerprints,
        'org_ptr': ptr, 'org_ids': ids,
        'org_compound': np.repeat(np.arange(len(records), dtype=np.int32), np.diff(ptr)),
        'structure': np.asarray([structure_hash(record[4]) for record in records], dtype=np.int64),
    }
    for key, array in arrays.items():
        np.save(partial / f'{key}.npy', np.ascontiguousarray(array))
    pd.DataFrame(organisms, columns=TAXON_LEVELS).to_csv(
        partial / 'organisms.tsv', sep='\t', index=False)
    conn = sqlite3.connect(partial / 'meta.sqlite')
    try:
        conn.executescript('''
            PRAGMA journal_mode = OFF;
            PRAGMA synchronous = OFF;
            CREATE TABLE compounds (id INTEGER PRIMARY KEY, name TEXT, formula TEXT,
                                    inchikey TEXT, smiles TEXT, npaid TEXT, coconut_id TEXT,
                                    sources TEXT, synonyms TEXT);
        ''')
        conn.executemany('INSERT INTO compounds VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', (
            (i, record[2], record[3], record[4], record[5], record[6], record[7],
             ', '.join(record[8]), '|'.join(dict.fromkeys(record[9])))
            for i, record in enumerate(records)))
        conn.commit()
    finally:
        conn.close()
    flags = arrays['flags']
    info = {
        'format': FORMAT, 'id': uuid.uuid4().hex, 'compounds': len(records),
        'npatlas': int(np.count_nonzero(flags & NPATLAS)),
        'coconut': int(np.count_nonzero(flags & COCONUT)),
        'supplemental': int(np.count_nonzero(flags & SUPPLEMENTAL)),
        'with_organism': int(np.count_nonzero(np.diff(ptr))), 'organisms': len(organisms),
        'warhead_labels': labels, 'chemistry': chemistry_signature(), 'fp_bits': FP_BITS,
        'built': time.strftime('%Y-%m-%d %H:%M:%S'),
    }
    (partial / 'compounds.json').write_text(json.dumps(info, indent=2), encoding='utf-8')
    from .msmslib import _swap
    _swap(partial, out_dir)
    log(f'{out_dir}: {info["compounds"]:,} compounds ({info["npatlas"]:,} NPAtlas, '
        f'{info["coconut"]:,} COCONUT, {info["supplemental"]:,} supplemental), '
        f'{info["with_organism"]:,} with a referenced organism, in {time.time() - started:.0f}s')
    return info


# --- reading ------------------------------------------------------------------

class CompoundDB:
    """The compiled database, memory-mapped. Positions are compound ids for
    the life of one build."""

    def __init__(self, directory):
        self.directory = Path(directory)
        self.info = json.loads((self.directory / 'compounds.json').read_text(encoding='utf-8'))
        if self.info.get('format') != FORMAT:
            raise ValueError(f'{directory}: compound database format {self.info.get("format")}, '
                             f'expected {FORMAT}; rebuild it')
        self.signature = self.info['id']

        def load(key):
            return np.load(self.directory / f'{key}.npy', mmap_mode='r')
        self.mass = load('mass')
        self.flags = load('flags')
        self.warheads = load('warheads')
        self.conjugated = load('conjugated')
        self.fingerprints = load('fingerprint')
        self.org_ptr = load('org_ptr')
        self.org_ids = load('org_ids')
        self.org_compound = load('org_compound')
        self.structure = load('structure')
        self.size = len(self.mass)
        self.organisms = pd.read_csv(self.directory / 'organisms.tsv', sep='\t', dtype=str,
                                     keep_default_na=False)
        self._lower = {level: self.organisms[level].str.lower().to_numpy()
                       for level in TAXON_LEVELS}
        self.labels = tuple(self.info.get('warhead_labels', ()))
        self._meta_uri = (self.directory / 'meta.sqlite').resolve().as_uri() + '?mode=ro&immutable=1'
        self._masks = {}
        self._by_structure = None
        self._lock = threading.Lock()

    @property
    def chemistry_current(self):
        from .plotdata.hits import chemistry_signature
        return self.info.get('chemistry') == chemistry_signature()

    def chemistry_at(self, position):
        """(warhead labels, conjugated size), or None if not worked out."""
        size = int(self.conjugated[position])
        if size < 0:
            return (), 0
        mask = int(self.warheads[position])
        return tuple(label for i, label in enumerate(self.labels) if mask & (1 << i)), size

    def window(self, low, high):
        return (int(np.searchsorted(self.mass, low, side='left')),
                int(np.searchsorted(self.mass, high, side='right')))

    def activity_mask(self, positions, wanted, chromophore_min):
        """Per position: a siderophore, an electrophile (any warhead) or a
        chromophore of at least ``chromophore_min`` conjugated atoms, as
        ``wanted`` asks."""
        positions = np.asarray(positions, dtype=np.int64)
        out = np.zeros(len(positions), dtype=bool)
        if 'siderophore' in wanted:
            out |= (np.asarray(self.flags[positions]) & SIDEROPHORE) != 0
        if 'electrophile' in wanted:
            out |= np.asarray(self.warheads[positions]) != 0
        if 'chromophore' in wanted:
            out |= np.asarray(self.conjugated[positions]) >= chromophore_min
        return out

    def screen(self, query, positions):
        """Which positions could contain substructure ``query`` (a molecule):
        a fingerprint test that never rules out a true match."""
        wanted = fingerprint(query)
        positions = np.asarray(positions, dtype=np.int64)
        out = np.zeros(len(positions), dtype=bool)
        for start in range(0, len(positions), 50_000):
            found = np.asarray(self.fingerprints[positions[start:start + 50_000]])
            out[start:start + 50_000] = np.all((found & wanted) == wanted, axis=1)
        return out

    def name_mask(self, text):
        """Compounds whose name or a synonym contains ``text`` (any case).
        One pass over the whole table, kept for the next few searches."""
        text = str(text).strip().lower()
        key = ('name', text)
        with self._lock:
            cached = self._masks.get(key)
        if cached is not None:
            return cached
        mask = np.zeros(self.size, dtype=bool)
        conn = sqlite3.connect(self._meta_uri, uri=True, check_same_thread=False)
        try:
            rows = conn.execute("SELECT id FROM compounds WHERE instr(lower(name || char(10) || "
                                "synonyms), ?) > 0", (text,)).fetchall()
        finally:
            conn.close()
        if rows:
            mask[np.fromiter((row[0] for row in rows), dtype=np.int64, count=len(rows))] = True
        with self._lock:
            if len(self._masks) >= 16:
                self._masks.pop(next(iter(self._masks)))
            self._masks[key] = mask
        return mask

    def rows(self, positions):
        """``{position: {name, formula, inchikey, smiles, npaid, coconut_id,
        sources, synonyms}}``."""
        positions = sorted({int(p) for p in positions})
        out = {}
        if not positions:
            return out
        conn = sqlite3.connect(self._meta_uri, uri=True, check_same_thread=False)
        try:
            for start in range(0, len(positions), 500):
                chunk = positions[start:start + 500]
                marks = ','.join('?' * len(chunk))
                for row in conn.execute(
                        f'SELECT id, {", ".join(META)} FROM compounds WHERE id IN ({marks})', chunk):
                    out[row[0]] = dict(zip(META, row[1:]))
        finally:
            conn.close()
        return out

    def organisms_of(self, position):
        return np.asarray(self.org_ids[int(self.org_ptr[position]):int(self.org_ptr[position + 1])])

    def _organism_match(self, level, value):
        value = str(value or '').strip().lower()
        if level == 'kingdom':
            value = kingdom_name(value).lower()
        elif level == 'phylum':
            value = phylum_name(value).lower()
        column = self._lower[level]
        if level == 'species':
            return np.array([v == value or v.startswith(value + ' ') for v in column], dtype=bool)
        return column == value

    def taxon_mask(self, level, value):
        """Compounds with a referenced organism at ``level`` named ``value``."""
        if level not in TAXON_LEVELS:
            raise ValueError(f'unknown taxonomic level {level!r}')
        key = (level, str(value).strip().lower())
        with self._lock:
            cached = self._masks.get(key)
        if cached is not None:
            return cached
        hit = self._organism_match(level, value)
        mask = np.zeros(self.size, dtype=bool)
        if hit.any():
            mask[np.asarray(self.org_compound)[hit[np.asarray(self.org_ids)]]] = True
        with self._lock:
            if len(self._masks) >= 16:
                self._masks.pop(next(iter(self._masks)))
            self._masks[key] = mask
        return mask

    def structures_with_taxon(self, level, value):
        """The skeleton hashes (sorted) of the compounds ``taxon_mask``
        gives: what an MS/MS library spectrum needs to meet it."""
        key = ('structures', level, str(value).strip().lower())
        with self._lock:
            cached = self._masks.get(key)
        if cached is not None:
            return cached
        hashes = np.asarray(self.structure)[self.taxon_mask(level, value)]
        found = np.unique(hashes[hashes >= 0])
        with self._lock:
            if len(self._masks) >= 16:
                self._masks.pop(next(iter(self._masks)))
            self._masks[key] = found
        return found

    def _structures_with_organisms(self):
        """(skeleton hashes, sorted; their compounds) for the compounds that
        have an organism."""
        if self._by_structure is None:
            with self._lock:
                if self._by_structure is None:
                    have = np.flatnonzero(np.diff(np.asarray(self.org_ptr)) > 0)
                    hashes = np.asarray(self.structure)[have]
                    order = np.argsort(hashes, kind='stable')
                    self._by_structure = (hashes[order], have[order])
        return self._by_structure

    def organisms_for_structures(self, hashes):
        """``{hash: ((kingdom, genus, species), organisms)}`` for skeletons
        with a referenced organism: the first one, and how many the
        skeleton's compounds have between them."""
        sorted_hashes, compounds = self._structures_with_organisms()
        out = {}
        for value in {int(h) for h in hashes if int(h) >= 0}:
            lo = int(np.searchsorted(sorted_hashes, value, side='left'))
            hi = int(np.searchsorted(sorted_hashes, value, side='right'))
            if lo == hi:
                continue
            ids = [self.organisms_of(int(position)) for position in compounds[lo:hi]]
            first = self.organisms.iloc[int(ids[0][0])]
            out[value] = ((first['kingdom'], first['genus'], first['species']),
                          len(np.unique(np.concatenate(ids))))
        return out

    def taxa_at(self, positions, level):
        """Per position, the ``level`` names of its organisms, lower-cased."""
        column = self._lower[level]
        return [[column[i] for i in self.organisms_of(p)] for p in positions]

    def taxon_counts(self, level, allowed=None):
        """``{name: compounds}`` at ``level``, among ``allowed`` when given."""
        ids = np.asarray(self.org_ids)
        compound = np.asarray(self.org_compound)
        if allowed is not None:
            keep = allowed[compound]
            ids, compound = ids[keep], compound[keep]
        names = self.organisms[level].to_numpy()[ids]
        frame = pd.DataFrame({'name': names, 'compound': compound})
        frame = frame[frame['name'] != ''].drop_duplicates()
        return frame['name'].value_counts()


_OPEN = {}
_LOCK = threading.Lock()


def _stamp():
    try:
        stat = (Path(config.COMPOUNDS_DIR) / 'compounds.json').stat()
    except OSError:
        return None
    return str(config.COMPOUNDS_DIR), stat.st_mtime_ns, stat.st_size


def available():
    return _stamp() is not None


def open_db():
    """The installed compound database; FileNotFoundError if there is none."""
    stamp = _stamp()
    if stamp is None:
        raise FileNotFoundError('the compound database is not installed on this server; '
                                'run scripts/build_compound_db.py')
    with _LOCK:
        cached = _OPEN.get('db')
        if cached is None or cached[0] != stamp:
            cached = _OPEN['db'] = (stamp, CompoundDB(config.COMPOUNDS_DIR))
    return cached[1]


def open_or_none():
    """The compound database, or None if it is missing or cannot be read
    (an older build): for what only adds to a result, like a library
    match's organisms."""
    try:
        return open_db() if available() else None
    except (OSError, ValueError):
        return None


def signature():
    return open_db().signature if available() else None


def forget():
    with _LOCK:
        _OPEN.clear()
