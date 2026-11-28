"""Hit-level filters for the feature table: hit name, taxonomy, substructure
and activity class of the compounds within a feature's ppm window (the MS1
compound database, compounds.py) or of its MS/MS library matches.

A feature passes when at least one of its hits meets every active criterion.
The feature -> hit index is built once per run. Activity classes are worked
out when the database is built; names, structures and organisms are read
only for hits, and RDKit work only ever touches hits, memoised.
"""

import functools
import hashlib
import itertools
import threading

import numpy as np
import pandas as pd

from .. import compounds, config, ions

TAXON_LEVELS = ('kingdom', 'phylum', 'class', 'order', 'family', 'genus', 'species')
ACTIVITIES = ('electrophile', 'siderophore', 'chromophore')
# Which hits a hit filter is applied to: the mass matches, the MS/MS
# library matches, or either.
SCOPES = ('both', 'ms1', 'ms2')
DEFAULT_CHROMOPHORE_MIN = 14

# (label, SMARTS)
WARHEADS = (
    ('Epoxide', 'C1OC1'),
    ('Aziridine', 'C1NC1'),
    ('Thiirane', 'C1SC1'),
    ('β-Lactone', 'O=C1OCC1'),
    ('β-Lactam', 'O=C1NCC1'),
    ('Michael acceptor',
     '[CX3;!$(C-[N,O,S])]=[CX3]-[CX3;!$(C(=O)[O,N,S])]=[OX1]'),
    ('Michael acceptor', '[CH2]=[CX3]-[CX3]=[OX1]'),
    ('Michael acceptor', '[C;R;!$(C-[N,O,S])]=[C;R]-[C;R](=[OX1])-[O;R]'),
    ('Michael acceptor', 'O=C1C=CC(=O)N1'),
    ('Michael acceptor', 'C=C-S(=O)(=O)'),
    ('Michael acceptor', 'C=C-[N+](=O)[O-]'),
    ('Michael acceptor', 'C#C-C=O'),
    ('Quinone', 'O=[#6]1[#6]=,:[#6][#6](=O)[#6]=,:[#6]1'),
    ('Quinone', 'O=[#6]1[#6](=O)[#6]=,:[#6][#6]=,:[#6]1'),
    ('α-Halocarbonyl', '[Cl,Br,I][CX4][CX3]=O'),
    ('Aldehyde', '[CX3H1](=O)[#6]'),
    ('Isothiocyanate', 'N=C=S'),
    ('Isocyanate', 'N=C=O'),
    ('Diazocarbonyl', 'C(=O)C=[N+]=[N-]'),
)

_LOCK = threading.Lock()
_REFERENCES = {}
_INDEXES = {}
_PATTERNS = None


def _rdkit():
    try:
        from rdkit import Chem, RDLogger
    except ImportError as exc:
        raise ValueError('substructure and activity filters need RDKit on the server') from exc
    RDLogger.DisableLog('rdApp.*')
    return Chem


def _patterns():
    global _PATTERNS
    if _PATTERNS is None:
        Chem = _rdkit()
        _PATTERNS = [(label, Chem.MolFromSmarts(smarts)) for label, smarts in WARHEADS]
    return _PATTERNS


_IMIDIC_ACID = None


def standardize(molecule):
    """Imidic acids drawn as such (-C(OH)=N-, common for peptides in the
    libraries) rewritten as the amides they are, including non-aromatic
    lactims. Stereocentres are kept; the InChIKey does not change."""
    global _IMIDIC_ACID
    if molecule is None:
        return None
    Chem = _rdkit()
    if _IMIDIC_ACID is None:
        _IMIDIC_ACID = Chem.MolFromSmarts('[NX2;!a]=[CX3;!a]-[OX2H1]')
    if not molecule.HasSubstructMatch(_IMIDIC_ACID):
        return molecule
    editable = Chem.RWMol(molecule)
    for _ in range(500):
        found = editable.GetSubstructMatches(_IMIDIC_ACID, maxMatches=1)
        if not found:
            break
        n, c, o = found[0]
        bond = editable.GetBondBetweenAtoms(n, c)
        bond.SetBondType(Chem.BondType.SINGLE)
        bond.SetStereo(Chem.BondStereo.STEREONONE)
        editable.GetBondBetweenAtoms(c, o).SetBondType(Chem.BondType.DOUBLE)
        for index in (n, c):
            for neighbour in editable.GetAtomWithIdx(index).GetBonds():
                neighbour.SetBondDir(Chem.BondDir.NONE)
        for index in (n, o):
            atom = editable.GetAtomWithIdx(index)
            atom.SetNumExplicitHs(0)
            atom.SetNoImplicit(False)
        Chem.SanitizeMol(editable)
    out = editable.GetMol()
    Chem.AssignStereochemistry(out, cleanIt=True, force=True)
    return out


@functools.lru_cache(maxsize=20000)
def canonical_smiles(smiles):
    """Canonical SMILES of the standardized structure; the input if RDKit
    is unavailable or cannot read it."""
    if not smiles:
        return smiles
    try:
        Chem = _rdkit()
    except ValueError:
        return smiles
    molecule = Chem.MolFromSmiles(str(smiles))
    if molecule is None:
        return smiles
    return Chem.MolToSmiles(standardize(molecule))


def chemistry_signature():
    """Changes whenever the warhead patterns, the conjugation rule or the
    structure standardization do, so a precomputed table built from older
    rules is ignored."""
    return hashlib.sha1((repr(WARHEADS) + 'conjugated-pi-v1-amide').encode()).hexdigest()[:12]


def _mtime(path):
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


class _Chemistry:
    """Memoised RDKit work over ``self.smiles``, by position."""

    # Parsed structures kept per object; past this many they are dropped and
    # parsed again as needed.
    BINARY_CACHE = 50_000

    def _init_chemistry(self):
        self._binary = {}
        self._chem = {}
        self._substructure = {}

    def names_at(self, positions):
        """Lower-cased names at ``positions``, as a Series."""
        return self.names.iloc[positions]

    def taxon_at(self, positions, level, value):
        """Which ``positions`` have an organism at ``level`` named ``value``.
        None do unless the source records organisms."""
        return np.zeros(len(positions), dtype=bool)

    def name_match(self, positions, text):
        """Which ``positions`` have ``text`` in their name or a synonym."""
        return self.names_at(positions).str.contains(text, regex=False).to_numpy()

    def activity(self, positions, wanted, chromophore_min):
        """Which ``positions`` are any of the ``wanted`` activity classes."""
        out = np.zeros(len(positions), dtype=bool)
        for i, position in enumerate(positions):
            ok = 'siderophore' in wanted and self.siderophore[position]
            if not ok and wanted & {'electrophile', 'chromophore'}:
                labels, conjugated = self.chemistry(position)
                ok = (('electrophile' in wanted and bool(labels))
                      or ('chromophore' in wanted and conjugated >= chromophore_min))
            out[i] = ok
        return out

    def prefetch(self, positions):
        """Read what ``positions`` will need in one go (see LibraryAnnotations)."""

    def mol(self, position):
        Chem = _rdkit()
        binary = self._binary.get(position)
        if binary is None:
            molecule = (standardize(Chem.MolFromSmiles(self.smiles[position]))
                        if self.smiles[position] else None)
            binary = molecule.ToBinary() if molecule is not None else b''
            if len(self._binary) >= self.BINARY_CACHE:
                self._binary.clear()
            self._binary[position] = binary
            return molecule
        return Chem.Mol(binary) if binary else None

    def chemistry(self, position):
        """(warhead labels, largest conjugated pi system in atoms)."""
        cached = self._chem.get(position)
        if cached is None:
            molecule = self.mol(position)
            if molecule is None:
                cached = ((), 0)
            else:
                labels = []
                for label, pattern in _patterns():
                    if label not in labels and molecule.HasSubstructMatch(pattern):
                        labels.append(label)
                cached = (tuple(labels), conjugated_size(molecule))
            self._chem[position] = cached
        return cached

    def substructure(self, query_key, query, positions):
        memo = self._substructure.get(query_key)
        if memo is None:
            if len(self._substructure) >= 8:
                self._substructure.pop(next(iter(self._substructure)))
            memo = self._substructure[query_key] = {}
        out = np.zeros(len(positions), dtype=bool)
        for i, position in enumerate(positions):
            hit = memo.get(position)
            if hit is None:
                molecule = self.mol(position)
                hit = memo[position] = bool(molecule is not None
                                            and molecule.HasSubstructMatch(query))
            out[i] = hit
        return out


class _ByPosition:
    """``thing[position]`` through a function."""

    def __init__(self, get):
        self._get = get

    def __getitem__(self, position):
        return self._get(position)


class LibraryAnnotations(_Chemistry):
    """The MS/MS libraries' spectra, for the same hit criteria. A library
    records no source organism; a spectrum has the referenced organisms of
    its structure (InChIKey skeleton) in the compound database, so taxon
    criteria apply to it as to a mass match.

    The libraries are too large to hold their text in memory, and the
    criteria are only ever asked of a search's hits, so each spectrum's name
    and structure are read from the library when first asked for and kept
    in a bounded cache."""

    CACHE = 50_000

    def __init__(self, libset):
        self.libset = libset
        self.size = libset.size
        self._rows = {}
        self.smiles = _ByPosition(lambda position: self._row(position)[1])
        self.siderophore = _ByPosition(
            lambda position: self._row(position)[2] in _siderite_keys())
        self._init_chemistry()

    def prefetch(self, positions):
        missing = [int(p) for p in positions if int(p) not in self._rows]
        if not missing:
            return
        if len(self._rows) + len(missing) > self.CACHE:
            self._rows.clear()
        for position, row in self.libset.rows(missing).items():
            self._rows[position] = (row['name'].lower(), row['smiles'],
                                    row['inchikey'].split('-')[0])
        for position in missing:
            self._rows.setdefault(position, ('', '', ''))

    def _row(self, position):
        position = int(position)
        if position not in self._rows:
            self.prefetch([position])
        return self._rows[position]

    def names_at(self, positions):
        self.prefetch(positions)
        return pd.Series([self._row(position)[0] for position in positions], dtype=object)

    def taxon_at(self, positions, level, value):
        db = compounds.open_or_none()
        if db is None:
            return super().taxon_at(positions, level, value)
        passing = db.structures_with_taxon(level, value)
        hashes = self.libset.structures(positions)
        return (hashes >= 0) & np.isin(hashes, passing)

    def activity(self, positions, wanted, chromophore_min):
        self.prefetch(positions)
        return super().activity(positions, wanted, chromophore_min)

    def substructure(self, query_key, query, positions):
        self.prefetch(positions)
        return super().substructure(query_key, query, positions)


_LIBRARY_ANNOTATIONS = {}


def library_annotations(results):
    """Annotations for the MS/MS libraries a search of ``results`` uses, or
    None if there are none."""
    from . import msms
    libset = msms.library_set(results)
    if not libset:
        return None
    # One per set of libraries (each ion mode, public or with the internal
    # ones); a rebuilt library is a new set.
    with _LOCK:
        cached = _LIBRARY_ANNOTATIONS.get(libset.signature)
        if cached is None:
            if len(_LIBRARY_ANNOTATIONS) >= 4:
                _LIBRARY_ANNOTATIONS.pop(next(iter(_LIBRARY_ANNOTATIONS)))
            cached = _LIBRARY_ANNOTATIONS[libset.signature] = LibraryAnnotations(libset)
    return cached


_SERIALS = itertools.count(1)


class Reference(_Chemistry):
    """The compound database (compounds.py) as a run sees it: searched as
    the run's ion forms, with memoised chemistry. Positions are the
    database's own compound positions. Taxa are the hit filter's to narrow
    by; a taxon a run was made with is not used."""

    ROW_CACHE = 50_000

    def __init__(self, params):
        # Identifies this object in cache keys. ``id()`` did that job, but an
        # id is only unique among objects alive at the same time: once a
        # Reference was evicted, the next one built could be handed the same
        # address, and a hit index computed against the old one would then be
        # served for the new one.
        self.serial = next(_SERIALS)
        self.db = compounds.open_db()
        self.size = self.db.size
        self.ions = tuple(params.get('ions') or ions.LEGACY_SEARCH)
        # A compound's m/z as an ion form is its mass plus the form's
        # constant, so the mass order is every form's order.
        self.added = {label: ions.added(label) for label in self.ions}
        self.siderophore = (np.asarray(self.db.flags) & compounds.SIDEROPHORE) != 0
        self.smiles = _ByPosition(lambda position: self.row(position)['smiles'])
        self._rows = {}
        self._init_chemistry()

    # -- the database's text, read as needed --------------------------------

    def prefetch(self, positions):
        missing = [int(p) for p in positions if int(p) not in self._rows]
        if not missing:
            return
        if len(self._rows) + len(missing) > self.ROW_CACHE:
            self._rows.clear()
        found = self.db.rows(missing)
        for position in missing:
            self._rows[position] = found.get(position) or dict.fromkeys(compounds.META, '')

    def row(self, position):
        position = int(position)
        if position not in self._rows:
            self.prefetch([position])
        return self._rows[position]

    def names_at(self, positions):
        self.prefetch(positions)
        return pd.Series([(self.row(p)['name'] + '\n' + self.row(p)['synonyms']).lower()
                          for p in positions], dtype=object)

    def display_name(self, position):
        return display_name(self.row(position))

    # -- hit criteria, over arrays where the database has them ---------------

    def name_match(self, positions, text):
        # One pass over the whole table beats reading every hit's names.
        return self.db.name_mask(text)[np.asarray(positions, dtype=np.int64)]

    def activity(self, positions, wanted, chromophore_min):
        if self.db.chemistry_current:
            return self.db.activity_mask(positions, wanted, chromophore_min)
        return super().activity(positions, wanted, chromophore_min)

    def substructure(self, query_key, query, positions):
        """The fingerprint screen first; only structures that pass it are
        parsed, a chunk of names and structures read at a time."""
        positions = np.asarray(positions, dtype=np.int64)
        out = np.zeros(len(positions), dtype=bool)
        maybe = np.flatnonzero(self.db.screen(query, positions))
        for start in range(0, len(maybe), 5000):
            chunk = maybe[start:start + 5000]
            self.prefetch(positions[chunk])
            out[chunk] = super().substructure(query_key, query, positions[chunk])
        return out

    def organism(self, position):
        """(kingdom, genus, species) of a compound's first organism, and how
        many it has."""
        found = self.db.organisms_of(position)
        if not found.size:
            return ('', '', ''), 0
        first = self.db.organisms.iloc[int(found[0])]
        return (first['kingdom'], first['genus'], first['species']), int(found.size)

    def taxon_at(self, positions, level, value):
        return self.db.taxon_mask(level, value)[np.asarray(positions, dtype=np.int64)]

    def chemistry(self, position):
        if self.db.chemistry_current:
            return self.db.chemistry_at(position)
        return super().chemistry(position)

    # -- mass matching --------------------------------------------------------

    def window(self, mz, ppm, label):
        """Positions within ``ppm`` of ``mz`` as ``label``, and their ppm."""
        added = self.added[label]
        t = ppm / 1e6
        lo, hi = self.db.window(mz * (1 - 2 * t) - added, mz * (1 + 2 * t) - added)
        positions = np.arange(lo, hi)
        values = np.asarray(self.db.mass[lo:hi], dtype=float) + added
        with np.errstate(divide='ignore', invalid='ignore'):
            error = np.abs(1e6 * (values - mz) / values)
        keep = error < ppm
        return positions[keep], error[keep]

    def matches(self, mz, ppm):
        """``[(position, ion form, ppm)]`` within ``ppm`` of ``mz``, closest
        first."""
        found = []
        for label in self.ions:
            positions, error = self.window(mz, ppm, label)
            found.extend(zip(positions.tolist(), [label] * len(positions), error.tolist()))
        return sorted(found, key=lambda match: match[2])


def display_name(row):
    """A compound's name, or its NPAtlas or COCONUT id when it has none."""
    return row.get('name') or row.get('npaid') or row.get('coconut_id') or ''


def conjugated_size(molecule):
    """Atoms in the largest conjugated pi system (aromatic or multiply bonded
    atoms joined by multiple bonds or conjugated single bonds)."""
    BondType = _rdkit().BondType
    count = molecule.GetNumAtoms()
    pi = [atom.GetIsAromatic() or any(bond.GetBondType() in (BondType.DOUBLE, BondType.TRIPLE)
                                      for bond in atom.GetBonds())
          for atom in molecule.GetAtoms()]
    parent = list(range(count))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for bond in molecule.GetBonds():
        a, b = bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()
        if not (pi[a] and pi[b]):
            continue
        if bond.GetBondType() == BondType.SINGLE and not bond.GetIsConjugated():
            continue
        parent[find(a)] = find(b)
    sizes = {}
    for i in range(count):
        if pi[i]:
            root = find(i)
            sizes[root] = sizes.get(root, 0) + 1
    return max(sizes.values(), default=0)


_SIDERITE = {}


def _siderite_keys():
    path = config.SIDERITE_KEYS_PATH
    key = _mtime(path)
    if key not in _SIDERITE:
        _SIDERITE.clear()
        _SIDERITE[key] = (frozenset(path.read_text(encoding='utf-8').split())
                          if key is not None else frozenset())
    return _SIDERITE[key]


def reference(params):
    forms = tuple(ions.run_ions(params))
    key = (forms, compounds.signature())
    with _LOCK:
        cached = _REFERENCES.get(key)
        if cached is None:
            cached = Reference({'ions': forms})
            if len(_REFERENCES) >= 2:
                _REFERENCES.pop(next(iter(_REFERENCES)))
            _REFERENCES[key] = cached
    return cached


def hit_index(results, ref):
    """{compound: database positions within the run's ppm window}."""
    params = results.params()
    ppm = float(params.get('ppmthresh', 10))
    key = (str(results.iondict_path), _mtime(results.iondict_path), ppm, ref.serial)
    with _LOCK:
        cached = _INDEXES.get(key)
    if cached is not None:
        return cached

    iondict = results.iondict(copy=False)
    masses = pd.to_numeric(iondict['m/z'], errors='coerce').to_numpy(dtype=float)
    features = iondict['Compound'].astype(str).to_numpy()
    index = {}
    for i, feature in enumerate(features):
        if np.isnan(masses[i]):
            continue
        found = [ref.window(masses[i], ppm, label)[0] for label in ref.ions]
        positions = np.unique(np.concatenate(found))
        if positions.size:
            index[feature] = positions
    with _LOCK:
        if len(_INDEXES) >= 8:
            _INDEXES.pop(next(iter(_INDEXES)))
        _INDEXES[key] = index
    # The chemistry was worked out with the database unless the rules have
    # changed since; only then is it worth starting on the hits early.
    if index and not ref.db.chemistry_current:
        try:
            surviving = results.surviving()
        except Exception:  # noqa: BLE001 - only an ordering hint
            surviving = frozenset()
        first = [p for c, p in index.items() if c in surviving]
        rest = [p for c, p in index.items() if c not in surviving]
        first = np.unique(np.concatenate(first)) if first else np.array([], dtype=int)
        rest = np.setdiff1d(np.unique(np.concatenate(rest)), first) if rest else np.array([], dtype=int)
        threading.Thread(target=_warm, args=(ref, np.concatenate([first, rest])),
                         daemon=True).start()
    return index


def prewarm():
    """Open the compound database in the background, once per process. Its
    chemistry is worked out when it is built, so nothing is parsed here."""
    def work():
        try:
            reference({})
        except Exception:  # noqa: BLE001 - best effort
            pass
    threading.Thread(target=work, daemon=True, name='hits-prewarm').start()


_PREPARED = set()


def prepare(results):
    """Build a run's hit index in the background, ahead of the first filter."""
    key = (str(results.iondict_path), _mtime(results.iondict_path))
    with _LOCK:
        if key in _PREPARED:
            return
        if len(_PREPARED) > 512:
            # Only a "seen it" marker, but one per run ever opened otherwise.
            _PREPARED.clear()
        _PREPARED.add(key)

    def work():
        try:
            hit_index(results, reference(results.params()))
        except Exception:  # noqa: BLE001 - best effort
            with _LOCK:
                _PREPARED.discard(key)
    threading.Thread(target=work, daemon=True).start()


def _warm(ref, positions):
    try:
        _rdkit()
        for position in positions:
            ref.chemistry(position)
            ref.mol(position)
    except Exception:  # noqa: BLE001 - warming is best effort
        pass


def parse_query(text):
    Chem = _rdkit()
    text = str(text).strip()
    query = Chem.MolFromSmiles(text) or Chem.MolFromSmarts(text)
    if query is None or query.GetNumAtoms() == 0:
        raise ValueError(f'could not read substructure {text!r}')
    return query


def normalise(spec):
    """The active parts of a hit-filter spec, or None if nothing is active."""
    spec = spec or {}
    out = {}
    name = str(spec.get('name') or '').strip().lower()
    if name:
        out['name'] = name
    taxon = spec.get('taxon') or {}
    level = str(taxon.get('level') or '').lower()
    value = str(taxon.get('value') or '').strip().lower()
    if value:
        if level not in TAXON_LEVELS:
            raise ValueError(f'unknown taxonomic level {level!r}')
        out['taxon'] = (level, value)
    substructure = str(spec.get('substructure') or '').strip()
    if substructure:
        out['substructure'] = substructure
    activity = [a for a in (spec.get('activity') or []) if a in ACTIVITIES]
    if activity:
        out['activity'] = activity
        out['chromophore_min'] = int(spec.get('chromophore_min') or DEFAULT_CHROMOPHORE_MIN)
    if not out:
        return None
    scope = str(spec.get('scope') or 'both').lower()
    if scope not in SCOPES:
        raise ValueError(f'unknown hit filter scope {scope!r}')
    out['scope'] = scope
    return out


def for_source(spec, source):
    """``spec`` if it applies to the hits of ``source`` ('ms1', the compound
    database, or 'ms2', the MS/MS libraries), else None."""
    if spec and spec.get('scope', 'both') in ('both', source):
        return spec
    return None


def passing_positions(ref, positions, spec):
    """The subset of atlas ``positions`` meeting every criterion in ``spec``."""
    positions = np.asarray(positions, dtype=np.int64)
    mask = np.ones(len(positions), dtype=bool)
    if 'name' in spec:
        mask &= ref.name_match(positions, spec['name'])
    if 'taxon' in spec:
        level, value = spec['taxon']
        mask &= ref.taxon_at(positions, level, value)
    if 'activity' in spec and mask.any():
        selected = np.flatnonzero(mask)
        mask[selected] = ref.activity(positions[selected], set(spec['activity']),
                                      spec['chromophore_min'])
    if 'substructure' in spec and mask.any():
        query = parse_query(spec['substructure'])
        selected = np.flatnonzero(mask)
        mask[selected] = ref.substructure(spec['substructure'], query, positions[selected])
    return positions[mask]


def _passing(ref, index, spec):
    index = {c: np.asarray(p, dtype=int) for c, p in index.items() if len(p)}
    if not index:
        return set()
    candidates = np.unique(np.concatenate(list(index.values())))
    ok = np.zeros(ref.size, dtype=bool)
    ok[passing_positions(ref, candidates, spec)] = True
    return {compound for compound, positions in index.items() if ok[positions].any()}


def passing_features(results, spec, compounds=None):
    """Compound ids with at least one hit meeting ``spec``, among
    ``compounds`` when given. The hits are the feature's mass matches, its
    MS/MS library matches once an MS/MS search has run, or both, as the
    spec's ``scope`` says."""
    from . import feature, msms
    keep = (lambda c: True) if compounds is None else (lambda c: c in compounds)
    scope = spec.get('scope', 'both')
    passing = set()
    searched = False
    if scope in ('both', 'ms1') and feature.atlas_available():
        searched = True
        ref = reference(results.params())
        passing |= _passing(ref, {c: p for c, p in hit_index(results, ref).items() if keep(c)}, spec)
    record = msms.stored(results) if scope in ('both', 'ms2') else None
    if record is not None:
        searched = True
        index = {c: [hit[0] for hit in found] for c, found in record['hits'].items() if keep(c)}
        passing |= _passing(library_annotations(results), index, spec)
    if not searched:
        if scope == 'ms2':
            raise ValueError('MS/MS not searched')
        raise FileNotFoundError('no database is installed on this server')
    return passing


def _allowed(ref, groups, spec):
    """A mask over ``ref`` of the positions meeting ``spec`` (all of them
    when there is no spec), given the candidate position arrays."""
    if not spec:
        return None
    groups = [np.asarray(g, dtype=int) for g in groups if len(g)]
    ok = np.zeros(ref.size, dtype=bool)
    if groups:
        ok[passing_positions(ref, np.unique(np.concatenate(groups)), spec)] = True
    return ok


def top_matches(results, compounds, spec=None):
    """``{compound: (name, formula, ppm, organism)}`` -- each feature's
    closest mass match in the compound database, among those meeting
    ``spec`` when given. Features with no match are left out."""
    ref = reference(results.params())
    index = hit_index(results, ref)
    found = {compound: index[compound] for compound in compounds if compound in index}
    ok = _allowed(ref, found.values(), spec)

    iondict = results.iondict(copy=False)
    where = results.feature_positions()
    masses = pd.to_numeric(iondict['m/z'], errors='coerce').to_numpy(dtype=float)

    chosen = {}
    for compound, positions in found.items():
        if ok is not None:
            positions = positions[ok[positions]]
        if not len(positions):
            continue
        mass = masses[where[compound]]
        neutral = np.asarray(ref.db.mass[positions], dtype=float)
        with np.errstate(divide='ignore', invalid='ignore'):
            ppm = functools.reduce(np.fmin, [
                np.abs(1e6 * (neutral + added - mass) / (neutral + added))
                for added in ref.added.values()])
        if not np.isfinite(ppm).any():
            continue
        at = int(np.nanargmin(ppm))
        chosen[compound] = (int(positions[at]), round(float(ppm[at]), 3))
    # Read here rather than through the reference's cache: an export can
    # want a row for every feature.
    rows = ref.db.rows(position for position, _ in chosen.values())
    return {compound: (display_name(rows.get(position, {})),
                       rows.get(position, {}).get('formula', ''), ppm,
                       ref.organism(position)[0][2])
            for compound, (position, ppm) in chosen.items()}


def top_library_matches(results, compounds, spec=None):
    """``{compound: (name, score)}`` -- each feature's highest-scoring MS/MS
    library match from the run's last search, among those meeting ``spec``."""
    from . import msms
    record = msms.stored(results)
    if record is None:
        return {}
    found = {compound: record['hits'][compound] for compound in compounds
             if record['hits'].get(compound)}
    ann = library_annotations(results) if spec else None
    ok = _allowed(ann, [[hit[0] for hit in hits] for hits in found.values()], spec) \
        if ann is not None else None
    chosen = {}
    for compound, hits in found.items():
        # Stored best-first.
        for index, score, _matched in hits:
            if ok is None or ok[index]:
                chosen[compound] = (index, score)
                break
    rows = msms.library_set(results).rows(index for index, _ in chosen.values())
    return {compound: (str(rows.get(index, {}).get('name', '')), score)
            for compound, (index, score) in chosen.items()}


def annotate_matches(params, matches, spec=None):
    """Add warhead labels, siderophore flag and conjugated size to matches,
    and ``passes`` when a hit-filter ``spec`` is given."""
    try:
        ref = reference(params)
    except FileNotFoundError:
        return matches
    try:
        _rdkit()
        chemistry = True
    except ValueError:
        chemistry = False
    def position_of(compound_id):
        try:
            position = int(compound_id)
        except (TypeError, ValueError):
            return None
        return position if 0 <= position < ref.size else None
    positions = [position_of(match.get('compound_id')) for match in matches]
    for match, position in zip(matches, positions):
        if position is None:
            continue
        match['siderophore'] = bool(ref.siderophore[position])
        if chemistry:
            labels, conjugated = ref.chemistry(position)
            match['warheads'] = list(labels)
            match['conjugated'] = int(conjugated)
    if spec:
        known = np.array([p for p in positions if p is not None], dtype=int)
        passing = set(passing_positions(ref, known, spec).tolist()) if known.size else set()
        for match, position in zip(matches, positions):
            match['passes'] = position in passing
    return matches


def annotate_library_matches(results, matches, spec=None):
    """Tags and, with a ``spec``, ``passes`` for a run's MS/MS library
    matches."""
    ann = library_annotations(results)
    if ann is None:
        return matches
    ann.prefetch([match['index'] for match in matches])
    try:
        _rdkit()
        chemistry = True
    except ValueError:
        chemistry = False
    for match in matches:
        index = match['index']
        match['siderophore'] = bool(ann.siderophore[index])
        if chemistry:
            labels, conjugated = ann.chemistry(index)
            match['warheads'] = list(labels)
            match['conjugated'] = int(conjugated)
    if spec:
        indices = np.array([match['index'] for match in matches], dtype=int)
        passing = set(passing_positions(ann, indices, spec).tolist()) if indices.size else set()
        for match in matches:
            match['passes'] = match['index'] in passing
    return matches


def suggest_taxa(params, level, text, limit=30):
    """Names at ``level`` containing ``text``, prefix matches first, with
    compound counts."""
    if level not in TAXON_LEVELS:
        raise ValueError(f'unknown taxonomic level {level!r}')
    ref = reference(params)
    counts = ref.db.taxon_counts(level)
    text = str(text or '').strip().lower()
    names = counts.index.to_series()
    lower = names.str.lower()
    if text:
        found = lower.str.contains(text, regex=False)
        counts, lower = counts[found.to_numpy()], lower[found]
        prefix = lower.str.startswith(text).to_numpy()
        frame = pd.DataFrame({'name': counts.index, 'count': counts.to_numpy(), 'prefix': prefix})
        frame = frame.sort_values(['prefix', 'count', 'name'], ascending=[False, False, True])
    else:
        frame = pd.DataFrame({'name': counts.index, 'count': counts.to_numpy()})
    return [{'name': str(row['name']), 'count': int(row['count'])}
            for row in frame.head(limit).to_dict('records')]
