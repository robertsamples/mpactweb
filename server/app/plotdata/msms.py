"""MS/MS spectral search of a run's fragment spectra against the compiled
reference libraries (``app/msmslib.py``, built by
scripts/build_msms_library.py).

Libraries are per ion mode, and each is either public or for CMS members
only. A run is searched against every library of its own ion mode that the
person looking at it may use (``results.msms_access``, set from their role),
taken together as one. A saved search records exactly which libraries it
used, so it is only shown to someone who would search the same ones: a
search with the internal libraries is never shown to anyone without them.

With ``match_precursor`` a library spectrum is a candidate when its precursor
is within the run's ppm window or ``PRECURSOR_DA``, whichever is wider, and
is scored by cosine. Without it every library spectrum within ``MAX_SHIFT``
is a candidate: a binned sparse dot product screens them and the best are
rescored by modified cosine (fragments may also match shifted by the
precursor difference), which is what finds analogues.

Results are written to ``msms_hits.json`` in the run's output directory.
"""

import json

import numpy as np

from .. import compounds, ions, msmslib, storage
from ..results import Memo, file_key

TOLERANCE = 0.02        # Da, fragment matching
# Da, the least a precursor match allows. The run's ppm window is set for
# matching a measured mass to a calculated one; here both sides are measured.
# A fifth of the library's recorded precursors are themselves more than
# 10 ppm from their formula, and so are three in ten of the CHM350 features,
# so a 10 ppm window alone left real matches out of the candidates. 10 mDa is
# MS-DIAL's own default, and the spectrum still has to match: precursors
# shifted to masses no true match could have scored no hits at this width.
PRECURSOR_DA = 0.01
MIN_MATCHED = 2         # peaks a feature's spectrum needs to be searched
# Fragments (matched peaks more than PRECURSOR_WINDOW from the precursor, so
# not the precursor or its isotopes) a match needs, unless a run's search
# settings say otherwise.
MIN_FRAGMENTS = 4
MIN_FRAGMENTS_ANALOGUE = 6
MAX_SHIFT = 200.0       # Da, analogue precursor difference
PRECURSOR_WINDOW = 1.5  # Da around the precursor ignored in analogue scoring
TOP_PEAKS = 50
RELATIVE_FLOOR = 0.01   # of the base peak
MAX_RESULTS = 10        # per feature, after de-duplicating by structure
SCREEN = 60             # analogue candidates rescored per feature
# Analogue queries screened per sparse product. Each product row can hold an
# entry for most of a large library, so this bounds the memory one takes.
SCREEN_CHUNK = 8
DEFAULT_MIN_SCORE = 0.5

PROTON = 1.007276
SODIUM = 22.989218
# What a feature's m/z is taken to be, besides the library entry's own ion:
# the run's database-search forms. This pair is the default, kept with the
# masses it has always had.
FEATURE_IONS = (('[M+H]+', PROTON), ('[M+Na]+', SODIUM))
# Shown when there is no library to search a run against.
MISSING = {
    'pos': ('no positive-mode MS/MS library is installed on this server; '
            'run scripts/build_msms_library.py on a positive-mode MSP file'),
    'neg': ('no negative-mode MS/MS library is installed on this server; '
            'run scripts/build_msms_library.py on a negative-mode MSP file'),
}
RESULTS_FILE = 'msms_hits.json'


def feature_ions(params):
    """``((label, mass added), ...)`` for a run's ion forms."""
    labels = tuple(ions.run_ions(params))
    if labels == ions.LEGACY_SEARCH:
        return FEATURE_IONS
    return tuple((label, ions.added(label)) for label in labels)


def clean_peaks(array):
    """(mz, weight) sorted by m/z: floor, top peaks, sqrt, unit norm."""
    array = np.asarray(array, dtype=float)
    if array.ndim != 2 or array.shape[0] == 0:
        return np.empty(0), np.empty(0)
    mz, intensity = array[:, 0], array[:, 1]
    keep = np.isfinite(mz) & np.isfinite(intensity) & (intensity > 0)
    mz, intensity = mz[keep], intensity[keep]
    if mz.size == 0:
        return np.empty(0), np.empty(0)
    keep = intensity >= intensity.max() * RELATIVE_FLOOR
    mz, intensity = mz[keep], intensity[keep]
    top = np.argsort(-intensity, kind='stable')[:TOP_PEAKS]
    mz, intensity = mz[top], intensity[top]
    order = np.argsort(mz, kind='stable')
    weight = np.sqrt(intensity[order])
    return mz[order], weight / np.linalg.norm(weight)


def without_precursor(mz, weight, precursor):
    keep = np.abs(mz - precursor) > PRECURSOR_WINDOW
    mz, weight = mz[keep], weight[keep]
    norm = np.linalg.norm(weight)
    return (mz, weight / norm) if norm > 0 else (mz, weight)


def _match(qmz, qw, lmz, lw, shift=None):
    """(cosine, the query peaks matched), greedy one-to-one."""
    close = np.abs(qmz[:, None] - lmz[None, :]) <= TOLERANCE
    if shift is not None and abs(shift) > TOLERANCE:
        close |= np.abs(qmz[:, None] - (lmz[None, :] + shift)) <= TOLERANCE
    qi, li = np.nonzero(close)
    if qi.size == 0:
        return 0.0, []
    products = qw[qi] * lw[li]
    order = np.argsort(-products, kind='stable')
    used_q, used_l = set(), set()
    total = 0.0
    for k in order:
        a, b = qi[k], li[k]
        if a in used_q or b in used_l:
            continue
        used_q.add(a)
        used_l.add(b)
        total += products[k]
    return float(total), sorted(used_q)


def score(qmz, qw, lmz, lw, shift=None):
    """(cosine, matched peaks), greedy one-to-one; ``shift`` (query precursor
    minus library precursor) makes it the modified cosine."""
    total, used = _match(qmz, qw, lmz, lw, shift)
    return total, len(used)


# --- which libraries -------------------------------------------------------

def mode_of(results):
    """The ion mode of a run, which picks the libraries it is searched against."""
    return ions.run_mode(results.params())


def access_of(results):
    """``cms`` when the person looking at the run may use the internal
    libraries, else ``public``."""
    return 'cms' if getattr(results, 'msms_access', 'public') == 'cms' else 'public'


def library_set(results):
    return msmslib.library_set(mode_of(results), access_of(results))


def available(mode=None, access='public'):
    """Whether there is a library for ``mode`` (any mode when None) that
    ``access`` may search."""
    modes = ions.MODES if mode is None else (mode,)
    return any(msmslib.library_set(each, access) for each in modes)


def installed_modes(access='public'):
    return [mode for mode in ions.MODES if msmslib.library_set(mode, access)]


def signature(results):
    """Identifies the libraries a search of this run would use, for cache keys."""
    return library_set(results).signature


def relation(libset, index, mz, feature_ions=FEATURE_IONS):
    """(label, Δm/z) for how ``mz`` matches spectrum ``index``: its own ion
    (label None) or the closest of ``feature_ions``."""
    options = [(None, mz - libset.precursor_at(index))]
    neutral = libset.neutral_at(index)
    if np.isfinite(neutral):
        options += [(label, mz - added - neutral) for label, added in feature_ions]
    return min(options, key=lambda option: abs(option[1]))


# --- searching ---------------------------------------------------------------

def _screen(lib, queries, min_score):
    """{query position: candidate indices in ``lib``} by binned dot product,
    among the spectra within ``MAX_SHIFT`` of the query's precursor."""
    from scipy import sparse
    matrix = lib.matrix                  # bins x spectra
    width = matrix.shape[0]
    out = {}
    for start in range(0, len(queries), SCREEN_CHUNK):
        block = queries[start:start + SCREEN_CHUNK]
        rows, cols, vals = [], [], []
        for row, (mz, weight, _) in enumerate(block):
            bins = np.floor(mz / lib.bin_width).astype(np.int64)
            for offset in (-1, 0, 1):
                spread = bins + offset
                keep = (spread >= 0) & (spread < width)
                rows.append(np.full(int(keep.sum()), row))
                cols.append(spread[keep])
                vals.append(weight[keep])
        q = sparse.csr_matrix((np.concatenate(vals).astype(np.float32),
                               (np.concatenate(rows), np.concatenate(cols))),
                              shape=(len(block), width))
        product = (q @ matrix).tocsr()
        for row, (_, _, precursor) in enumerate(block):
            lo, hi = product.indptr[row], product.indptr[row + 1]
            values, indices = product.data[lo:hi], product.indices[lo:hi]
            first, last = lib.window(precursor - MAX_SHIFT, precursor + MAX_SHIFT)
            keep = (values >= min_score * 0.5) & (indices >= first) & (indices < last)
            values, indices = values[keep], indices[keep]
            if values.size > SCREEN:
                top = np.argpartition(-values, SCREEN)[:SCREEN]
                values, indices = values[top], indices[top]
            out[start + row] = (indices.astype(np.int64), values)
        del product
    return out


def _gather(lib, local):
    """The peaks of spectra ``local`` (indices in ``lib``), flat:
    ``(mz, weight, owner)`` where ``owner`` is each peak's position in
    ``local``. One read of the mapped arrays rather than one per spectrum."""
    starts = np.asarray(lib.ptr[local], dtype=np.int64)
    lengths = np.asarray(lib.ptr[local + 1], dtype=np.int64) - starts
    total = int(lengths.sum())
    owner = np.repeat(np.arange(len(local)), lengths)
    flat = np.repeat(starts - np.concatenate([[0], np.cumsum(lengths)[:-1]]), lengths) \
        + np.arange(total)
    return (np.asarray(lib.mz[flat], dtype=np.float64),
            np.asarray(lib.weight[flat], dtype=np.float64), owner)


def _bounds(qmz, qw, lmz, lw, owner, count, shift=None):
    """Per spectrum: an upper bound on its cosine with the query, and on the
    peaks it can match. The bound sums the products of every pair of peaks
    within the tolerance, of which ``score`` keeps only a one-to-one subset,
    so no spectrum it rules out could have scored higher. ``qmz`` ascending;
    ``shift`` per spectrum, for the modified cosine."""
    cumulative = np.concatenate([[0.0], np.cumsum(qw)])
    slack = TOLERANCE + 1e-9

    def near(mz):
        lo = np.searchsorted(qmz, mz - slack, side='left')
        hi = np.searchsorted(qmz, mz + slack, side='right')
        return cumulative[hi] - cumulative[lo], hi > lo
    total, close = near(lmz)
    if shift is not None:
        shifted, close_shifted = near(lmz + shift[owner])
        total = total + shifted
        close = close | close_shifted
    upper = np.bincount(owner, weights=lw * total, minlength=count)
    matched = np.bincount(owner, weights=close, minlength=count)
    return upper, matched


def _score_candidates(libset, candidates, mz, weight, precursor, min_score, needed, analogue):
    """``[(global index, cosine, matched)]`` for the candidates meeting
    ``min_score`` and matching ``needed`` fragments: peaks away from the
    feature's precursor, so a precursor and its isotope alone never make a
    match. (An analogue search has taken the precursor out already.)"""
    fragment = np.abs(mz - precursor) > PRECURSOR_WINDOW
    out = []
    candidates = np.sort(np.asarray(candidates, dtype=np.int64))
    for lib, offset in zip(libset.libraries, libset.offsets):
        lo, hi = np.searchsorted(candidates, [offset, offset + lib.size])
        local = candidates[lo:hi] - offset
        if not local.size:
            continue
        shift = None
        if analogue:
            library_precursor = np.asarray(lib.precursor[local], dtype=np.float64)
            shift = precursor - library_precursor
            keep = np.abs(shift) <= MAX_SHIFT
            local, shift, library_precursor = local[keep], shift[keep], library_precursor[keep]
            if not local.size:
                continue
        lmz, lw, owner = _gather(lib, local)
        if analogue:
            # Each spectrum less the peaks around its own precursor, renormalised.
            keep = np.abs(lmz - library_precursor[owner]) > PRECURSOR_WINDOW
            lmz, lw, owner = lmz[keep], lw[keep], owner[keep]
            norms = np.sqrt(np.bincount(owner, weights=lw ** 2, minlength=local.size))
            lw = lw / np.where(norms > 0, norms, 1.0)[owner]
        upper, matched = _bounds(mz, weight, lmz, lw, owner, local.size, shift)
        promising = np.flatnonzero((upper >= min_score) & (matched >= needed))
        if not promising.size:
            continue
        bounds = np.concatenate([[0], np.cumsum(np.bincount(owner, minlength=local.size))])
        for k in promising:
            start, stop = bounds[k], bounds[k + 1]
            value, used = _match(mz, weight, lmz[start:stop], lw[start:stop],
                                 None if shift is None else float(shift[k]))
            if value >= min_score and int(fragment[used].sum()) >= needed:
                out.append((int(local[k]) + offset, value, len(used)))
    return out


def _screen_set(libset, queries, min_score):
    """{query position: global indices}, the ``SCREEN`` best across libraries."""
    merged = {i: ([], []) for i in range(len(queries))}
    for lib, offset in zip(libset.libraries, libset.offsets):
        for i, (indices, values) in _screen(lib, queries, min_score).items():
            merged[i][0].append(indices + offset)
            merged[i][1].append(values)
    out = {}
    for i, (indices, values) in merged.items():
        indices = np.concatenate(indices) if indices else np.empty(0, dtype=np.int64)
        values = np.concatenate(values) if values else np.empty(0)
        if values.size > SCREEN:
            indices = indices[np.argpartition(-values, SCREEN)[:SCREEN]]
        out[i] = indices
    return out


def min_fragments(params, match_precursor=True):
    """Fragments a match needs, from a run's search settings."""
    key, default = (('msms_min_fragments', MIN_FRAGMENTS) if match_precursor
                    else ('msms_min_fragments_analogue', MIN_FRAGMENTS_ANALOGUE))
    try:
        return max(1, int(params.get(key, default)))
    except (TypeError, ValueError):
        return default


def search(results, fragdb, min_score=DEFAULT_MIN_SCORE, match_precursor=True):
    """Search every filtered feature that has a spectrum; write and return
    the results."""
    params = results.params()
    mode = ions.run_mode(params)
    libset = library_set(results)
    if not libset:
        raise FileNotFoundError(MISSING[mode])
    ppm = float(params.get('ppmthresh', 10))
    min_score = float(min_score)
    taken_as = feature_ions(params)

    iondict = results.iondict()
    iondict = iondict.set_index(iondict['Compound'].astype(str))
    try:
        compounds = list(results.filtered_ids())
    except Exception:  # noqa: BLE001
        compounds = list(iondict.index)
    spectra = getattr(fragdb, 'ions', {}) if fragdb else {}

    queries = []
    for compound in compounds:
        entry = spectra.get(compound)
        if entry is None or compound not in iondict.index:
            continue
        mz, weight = clean_peaks(entry.pattern)
        if mz.size < MIN_MATCHED:
            continue
        try:
            precursor = float(iondict.at[compound, 'm/z'])
        except (TypeError, ValueError):
            continue
        queries.append((compound, mz, weight, precursor))

    if match_precursor:
        candidates = {i: libset.candidates(precursor, max(precursor * ppm / 1e6, PRECURSOR_DA),
                                           taken_as)
                      for i, (_, _, _, precursor) in enumerate(queries)}
    else:
        candidates = _screen_set(libset, [(m, w, p) for _, m, w, p in queries], min_score)

    hits = {}
    needed = min_fragments(params, match_precursor)
    for i, (compound, mz, weight, precursor) in enumerate(queries):
        found = {}
        if not match_precursor:
            mz, weight = without_precursor(mz, weight, precursor)
        if np.count_nonzero(np.abs(mz - precursor) > PRECURSOR_WINDOW) < needed:
            hits[compound] = []
            continue
        scored = _score_candidates(libset, candidates.get(i, ()), mz, weight, precursor,
                                   min_score, needed, analogue=not match_precursor)
        for index, value, matched in scored:
            structure = libset.structure_at(index)
            key = structure if structure >= 0 else f'#{index}'
            value = round(value, 4)
            # Candidates come in index order, so of tied spectra of one
            # structure the first is kept, and ties sort the same every time.
            if key not in found or value > found[key][1]:
                found[key] = (index, value, matched)
        hits[compound] = sorted(found.values(), key=lambda hit: (-hit[1], hit[0]))[:MAX_RESULTS]

    # Where the features went, so a short hit list can be read for what it
    # is: most features have no spectrum to search, and many of the rest
    # have no library compound at their mass.
    record = {'library': libset.signature, 'libraries': libset.labels, 'mode': mode,
              'min_score': min_score, 'match_precursor': bool(match_precursor), 'ppm': ppm,
              'min_fragments': needed,
              'features': len(compounds), 'searched': len(queries),
              'with_candidates': (sum(1 for found in candidates.values() if len(found))
                                  if match_precursor else None),
              'hits': hits}
    # Written beside the target and renamed over it, so a table refresh that
    # lands mid-search reads the previous results rather than half a file.
    storage.write_text_atomic(results.outputdir / RESULTS_FILE, json.dumps(record))
    return record


# --- reading a saved search -------------------------------------------------

_STORED = Memo(limit=16)


def stored(results):
    """The run's saved search, or None if there is none for the libraries
    this viewer would search the run against."""
    path = results.outputdir / RESULTS_FILE
    if not path.exists():
        return None
    libset = library_set(results)
    if not libset:
        return None

    def read():
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None
    try:
        # Read on every table refresh and every feature click; parsed once
        # per search instead.
        record = _STORED.get(file_key(path), read)
    except OSError:
        return None
    if record is None or record.get('library') != libset.signature:
        return None
    return record


def counts(results):
    """{compound: number of MS/MS hits} for searched features, or None."""
    record = stored(results)
    if record is None:
        return None
    return {compound: len(found) for compound, found in record['hits'].items()}


def _add_organisms(libset, found):
    """Each match's referenced organism, from its structure (InChIKey
    skeleton) in the compound database, as mass matches show theirs."""
    for match in found:
        match.update(kingdom='', genus='', origin_species='', organisms=0)
    db = compounds.open_or_none() if found else None
    if db is None:
        return
    hashes = libset.structures([match['index'] for match in found])
    known = db.organisms_for_structures(hashes)
    for match, value in zip(found, hashes):
        if int(value) not in known:
            continue
        (kingdom, genus, species), count = known[int(value)]
        match.update(kingdom=kingdom, genus=genus, organisms=count,
                     origin_species=species[len(genus):].strip()
                     if genus and species.startswith(genus) else species)


def matches(results, compound, precursor):
    record = stored(results)
    if record is None:
        return {'searched': False, 'matches': []}
    libset = library_set(results)
    taken_as = feature_ions(results.params())
    found = record['hits'].get(str(compound), [])
    rows = libset.rows(index for index, _, _ in found)
    out = []
    for index, value, matched in found:
        row = rows.get(index, {})
        peak_mz, weight = libset.peaks(index)
        relative = weight.astype(float) ** 2
        library_precursor = libset.precursor_at(index)
        if precursor is None:
            ion, delta = None, None
        elif record['match_precursor']:
            ion, delta = relation(libset, index, float(precursor), taken_as)
        else:
            ion, delta = None, float(precursor) - library_precursor
        relative = 100 * relative / relative.max() if relative.size else relative
        out.append({
            'index': int(index),
            'peak_mz': [round(float(v), 5) for v in peak_mz],
            'peak_intensity': [round(float(v), 2) for v in relative],
            'name': row.get('name', ''), 'score': value, 'matched': matched,
            'precursor_mz': library_precursor,
            'delta_mz': delta, 'feature_ion': ion,
            'precursortype': row.get('precursortype', ''), 'formula': row.get('formula', ''),
            'ontology': row.get('ontology', ''), 'inchikey': row.get('inchikey', ''),
            'smiles': row.get('smiles', ''), 'collisionenergy': row.get('collisionenergy', ''),
            'source': row.get('source', ''), 'library': row.get('library', ''),
        })
    _add_organisms(libset, out)
    out.sort(key=lambda match: -match['score'])
    return {'searched': True, 'min_score': record['min_score'],
            'match_precursor': record['match_precursor'], 'libraries': record.get('libraries'),
            'has_spectrum': str(compound) in record['hits'], 'matches': out}
