"""MS/MS search: peak cleaning, cosine scoring, the compiled libraries, and
searches over tiny ones built from MSP text: by ion mode, and by who may use
the internal libraries."""

import json
import sys
import types
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config, ions, msmslib  # noqa: E402
from app.plotdata import msms  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_clean_peaks_normalises_and_drops_noise():
    mz, weight = msms.clean_peaks([[100.0, 1000.0], [150.0, 5.0], [200.0, 250.0], [90, 0]])
    assert list(mz) == [100.0, 200.0]           # 5 is under 1% of the base peak
    assert np.isclose(np.linalg.norm(weight), 1.0)
    assert weight[0] == pytest.approx(2 * weight[1])   # sqrt(1000) vs sqrt(250)


def test_identical_spectra_score_one():
    mz, weight = msms.clean_peaks([[100.0, 10.0], [150.0, 20.0], [200.0, 5.0]])
    value, matched = msms.score(mz, weight, mz + 0.005, weight)
    assert value == pytest.approx(1.0) and matched == 3


def test_peaks_outside_the_tolerance_do_not_match():
    mz, weight = msms.clean_peaks([[100.0, 10.0], [150.0, 20.0]])
    assert msms.score(mz, weight, mz + 0.05, weight) == (0.0, 0)


def test_modified_cosine_matches_shifted_fragments():
    query = msms.clean_peaks([[100.0, 10.0], [214.0, 20.0], [300.0, 10.0]])
    library = msms.clean_peaks([[100.0, 10.0], [200.0, 20.0], [286.0, 10.0]])
    plain, _ = msms.score(*query, *library)
    shifted, matched = msms.score(*query, *library, shift=14.0)
    assert shifted == pytest.approx(1.0) and matched == 3
    assert plain < 0.5


def test_each_peak_is_used_once():
    query = (np.array([100.0, 100.01]), np.array([0.6, 0.8]))
    library = (np.array([100.005]), np.array([1.0]))
    value, matched = msms.score(*query, *library)
    assert matched == 1 and value == pytest.approx(0.8)


# --- precursor types --------------------------------------------------------

def added(label):
    return msmslib.precursor_ion(label)[2]


@pytest.mark.parametrize('label,expected', [
    ('[M+H]+', (1, 1, 1.007276)), ('[M-H]-', (1, 1, -1.007276)),
    ('[M+Na]+', (1, 1, 22.989218)), ('[M+2H]2+', (1, 2, 2.014552)),
    ('[2M+H]+', (2, 1, 1.007276)), ('[3M-H]-', (3, 1, -1.007276)),
    ('[M]+', (1, 1, -0.000549)), ('[M-2H]2-', (1, 2, -2.014552)),
])
def test_precursor_types_are_read_from_their_labels(label, expected):
    molecules, charge, mass = msmslib.precursor_ion(label)
    assert (molecules, charge) == expected[:2]
    assert mass == pytest.approx(expected[2], abs=1e-5)


def test_spellings_of_one_ion_have_one_mass():
    assert added('[M+HCOO]-') == pytest.approx(added('[M+FA-H]-'))
    assert added('[M+CHO2]-') == pytest.approx(added('[M+FA-H]-'))
    assert added('[M+HCOOH-H]-') == pytest.approx(added('[M+FA-H]-'))
    assert added('[M+CH3COO]-') == pytest.approx(added('[M+Hac-H]-'))
    assert added('[M+CH3COOH-H]-') == pytest.approx(added('[M+Hac-H]-'))
    assert added('[M-H-H2O]-') == pytest.approx(added('[M-H2O-H]-'))
    assert added('[M+H-2H2O]+') == pytest.approx(added('[M-2H2O+H]+'))
    assert added('[M+NH3+H]+') == pytest.approx(added('[M+NH4]+'))
    # The ion table the database search uses agrees.
    for label in ('[M+H]+', '[M+Na]+', '[M-H]-', '[M+Cl]-', '[M+FA-H]-', '[M-H2O-H]-'):
        assert added(label) == pytest.approx(ions.added(label), abs=1e-6)


def test_losses_isotopes_and_unreadable_types():
    assert added('[M+H-C6H10O5]+') == pytest.approx(1.007276 - 162.052824, abs=1e-5)
    assert added('[M+H+2i]+') == pytest.approx(1.007276 + 2 * msmslib.ISOTOPE, abs=1e-6)
    assert added('[M+CH3COO]-/[M-CH3]-') == pytest.approx(added('[M+Hac-H]-'))
    assert added('[M]+.') == added('[M]+*') == added('[M]+')
    assert added('[M+Li]+') == pytest.approx(7.01600455 - 0.000549, abs=1e-6)
    assert msmslib.precursor_ion('[M+Ca]2+')[1] == 2
    for label in ('NA', '[Unknown]+', '[Cat]+', '[M+Xx]+', '', None, 'M+H', '[M-H]'):
        assert msmslib.precursor_ion(label) is None
    # Within a library of known mode, a missing bracket or sign is supplied.
    assert msmslib.precursor_ion('M+H', 'pos') == msmslib.precursor_ion('[M+H]+')
    assert msmslib.precursor_ion('[M-H]', 'neg') == msmslib.precursor_ion('[M-H]-')
    assert msmslib.precursor_ion('NA', 'pos') is None


# --- tiny libraries ----------------------------------------------------------

def msp(spectra, mode='Positive'):
    """MSP text for ``(precursor, peaks, name, inchikey, smiles, precursor
    type)`` entries."""
    out = []
    for precursor, peaks, name, key, smiles, kind in spectra:
        out.append(f'NAME: {name}\nPRECURSORMZ: {precursor}\nPRECURSORTYPE: {kind}\n'
                   f'IONMODE: {mode}\nFORMULA: \nSMILES: {smiles}\nINCHIKEY: {key}\n'
                   f'Comment: source=test.msp; library=TestLib; id={name}\n'
                   f'Num Peaks: {len(peaks)}\n'
                   + ''.join(f'{mz}\t{intensity}\n' for mz, intensity in peaks))
    return '\n'.join(out)


@pytest.fixture
def libraries(tmp_path, monkeypatch):
    """``add(name, spectra, access='public', mode='Positive')`` builds a
    library into a fresh libraries directory."""
    from app import compounds
    from app.plotdata import hits
    root = tmp_path / 'msms'
    monkeypatch.setattr(config, 'MSMS_DIR', root)
    # No compound database unless a test builds one.
    monkeypatch.setattr(config, 'COMPOUNDS_DIR', tmp_path / 'no-compounds')
    compounds.forget()
    msmslib.forget()
    hits._LIBRARY_ANNOTATIONS.clear()

    def add(name, spectra, access='public', mode='Positive', label=None):
        source = tmp_path / f'{name}.msp'
        source.write_text(msp(spectra, mode))
        return msmslib.build(source, root, name, label=label or name, access=access,
                             log=lambda *_: None)
    yield add
    msmslib.forget()
    hits._LIBRARY_ANNOTATIONS.clear()


ALPHA = [[100, 50], [150, 100], [200, 30], [250, 10]]
BETA = [[100, 50], [150, 100], [214, 30], [264, 10], [120, 40], [130, 20]]
PUBLIC_POS = [
    (300.1, ALPHA, 'Alpha', 'AAAAAAAAAAAAAA-X-N', 'CC1OC1CCO', '[M+H]+'),
    (300.1, [[100, 50], [150, 100], [200, 31], [250, 10]], 'Alpha CE20', 'AAAAAAAAAAAAAA-X-N',
     'CC1OC1CCO', '[M+H]+'),
    (314.1, BETA, 'Beta', 'BBBBBBBBBBBBBB-X-N', 'Oc1ccccc1CCN', '[M+H]+'),
    (500.0, [[60, 10], [70, 10], [80, 10]], 'Gamma', 'CCCCCCCCCCCCCC-X-N', 'CCCC', '[M+H]+'),
]


@pytest.fixture
def tiny_library(libraries):
    libraries('public_pos', PUBLIC_POS)


class FakeResults:
    def __init__(self, root, features, params=None, access='public'):
        self.outputdir = root
        self._iondict = pd.DataFrame({'Compound': list(features),
                                      'm/z': [mz for mz, _ in features.values()]})
        self._params = params or {'ppmthresh': 10}
        self.msms_access = access

    def params(self):
        return dict(self._params)

    def iondict(self):
        return self._iondict.copy()

    def filtered(self, **_):
        return pd.DataFrame(index=self._iondict['Compound'])


def fragdb(features):
    found = {name: types.SimpleNamespace(pattern=np.array(peaks, dtype=float))
             for name, (_, peaks) in features.items()}
    return types.SimpleNamespace(ions=found)


def names(results, record):
    libset = msms.library_set(results)
    rows = libset.rows(hit[0] for found in record['hits'].values() for hit in found)
    return {compound: [rows[hit[0]]['name'] for hit in found]
            for compound, found in record['hits'].items()}


FEATURES = {
    'f_alpha': (300.1012, [[100, 48], [150, 100], [200, 30], [250, 11]]),
    'f_beta_analogue': (328.1, [[100, 50], [150, 100], [228, 30], [278, 10], [120, 40], [130, 20]]),
    'f_noise': (420.0, [[61, 10], [75, 10], [93, 10]]),
}


def test_precursor_search_finds_the_exact_match_once(tiny_library, tmp_path):
    results = FakeResults(tmp_path, FEATURES)
    record = msms.search(results, fragdb(FEATURES), 0.7, match_precursor=True)
    found = names(results, record)
    assert found['f_alpha'] in (['Alpha'], ['Alpha CE20'])     # de-duplicated by structure
    assert found['f_beta_analogue'] == [] and found['f_noise'] == []
    assert json.loads((tmp_path / msms.RESULTS_FILE).read_text())['searched'] == 3
    assert msms.counts(results) == {'f_alpha': 1, 'f_beta_analogue': 0, 'f_noise': 0}
    assert record['libraries'] == ['public_pos']


def test_precursor_window_is_never_tighter_than_ten_millidaltons(tiny_library, tmp_path):
    # 23 ppm from Alpha's recorded precursor: outside the run's 10 ppm, inside
    # 10 mDa. Library precursors and features are both measured, and both drift.
    drifted = {'f_drift': (300.1 + 0.007, FEATURES['f_alpha'][1]),
               'f_far': (300.1 + 0.02, FEATURES['f_alpha'][1])}
    results = FakeResults(tmp_path, drifted)
    record = msms.search(results, fragdb(drifted), 0.7, match_precursor=True)
    assert record['hits']['f_drift'] and record['hits']['f_far'] == []
    # What the search had to work with, for the summary after it.
    assert (record['features'], record['searched'], record['with_candidates']) == (2, 2, 1)


def test_analogue_search_finds_a_shifted_relative(tiny_library, tmp_path):
    results = FakeResults(tmp_path, FEATURES)
    record = msms.search(results, fragdb(FEATURES), 0.7, match_precursor=False)
    assert 'Beta' in names(results, record)['f_beta_analogue']
    payload = msms.matches(results, 'f_beta_analogue', 328.1)
    beta = next(m for m in payload['matches'] if m['name'] == 'Beta')
    assert beta['delta_mz'] == pytest.approx(14.0, abs=1e-6)
    assert len(beta['peak_mz']) == len(beta['peak_intensity']) == 6
    assert max(beta['peak_intensity']) == pytest.approx(100.0)
    assert beta['source'] == 'TestLib' and beta['library'] == 'public_pos'
    assert payload['searched'] and payload['match_precursor'] is False


def test_a_search_for_other_libraries_is_ignored(tiny_library, tmp_path):
    results = FakeResults(tmp_path, FEATURES)
    msms.search(results, fragdb(FEATURES), 0.7)
    path = tmp_path / msms.RESULTS_FILE
    record = json.loads(path.read_text())
    record['library'] = 'something else'
    path.write_text(json.dumps(record))
    assert msms.stored(results) is None and msms.counts(results) is None


def test_a_rebuilt_library_needs_a_new_search(libraries, tmp_path):
    import gc
    libraries('public_pos', PUBLIC_POS)
    results = FakeResults(tmp_path, FEATURES)
    msms.search(results, fragdb(FEATURES), 0.7)
    assert msms.stored(results) is not None
    # Windows will not replace files that are memory-mapped: let go of them.
    msmslib.forget()
    gc.collect()
    libraries('public_pos', PUBLIC_POS)
    assert msms.stored(results) is None


def test_matches_are_ranked_by_cosine(tiny_library, tmp_path):
    results = FakeResults(tmp_path, FEATURES)
    msms.search(results, fragdb(FEATURES), 0.3, match_precursor=False)
    for compound in FEATURES:
        scores = [m['score'] for m in msms.matches(results, compound, None)['matches']]
        assert scores == sorted(scores, reverse=True)


def test_hit_filters_reach_msms_hits(tiny_library, tmp_path, monkeypatch):
    pytest.importorskip('rdkit')
    from app.plotdata import feature, hits
    monkeypatch.setattr(feature, 'atlas_available', lambda: False)
    # Four fragments for an analogue, so the four-peak Alpha counts as one.
    results = FakeResults(tmp_path, FEATURES, {'ppmthresh': 10, 'msms_min_fragments_analogue': 4})
    passing = lambda spec: hits.passing_features(results, hits.normalise(spec))
    msms.search(results, fragdb(FEATURES), 0.7, match_precursor=False)
    # f_alpha's 200/250 fragments line up with Beta's 214/264 after the 14 Da
    # shift, so it is Beta's analogue too.
    assert passing({'substructure': 'c1ccccc1O'}) == {'f_beta_analogue', 'f_alpha'}
    assert passing({'name': 'beta'}) == {'f_beta_analogue', 'f_alpha'}
    assert 'f_noise' not in passing({'name': 'a'})

    msms.search(results, fragdb(FEATURES), 0.7, match_precursor=True)
    assert passing({'name': 'alpha'}) == {'f_alpha'}
    assert passing({'substructure': 'C1OC1'}) == {'f_alpha'}
    assert passing({'activity': ['electrophile']}) == {'f_alpha'}
    assert passing({'name': 'alpha', 'substructure': 'c1ccccc1O'}) == set()
    assert passing({'taxon': {'level': 'genus', 'value': 'Streptomyces'}}) == set()
    best = hits.top_library_matches(results, list(FEATURES), hits.normalise({'name': 'alpha'}))
    assert best['f_alpha'][0].startswith('Alpha') and 'f_noise' not in best

    payload = msms.matches(results, 'f_alpha', 300.1)
    hits.annotate_library_matches(results, payload['matches'],
                                  hits.normalise({'substructure': 'C1OC1'}))
    assert all(match['passes'] for match in payload['matches'])
    assert 'Epoxide' in payload['matches'][0]['warheads']


def test_the_hit_filter_scope_chooses_ms1_or_ms2_hits(tiny_library, tmp_path, monkeypatch):
    from app.plotdata import feature, hits
    results = FakeResults(tmp_path, FEATURES)
    passing = lambda spec: hits.passing_features(results, hits.normalise(spec))
    monkeypatch.setattr(feature, 'atlas_available', lambda: False)
    # No MS/MS search yet: an MS2 scope has nothing to test.
    with pytest.raises(ValueError):
        passing({'name': 'alpha', 'scope': 'ms2'})
    msms.search(results, fragdb(FEATURES), 0.7, match_precursor=True)

    # With a compound database too, an MS2 scope never looks at it...
    def no_ms1(params):
        raise AssertionError('MS1 hits consulted for an MS2-only filter')
    monkeypatch.setattr(feature, 'atlas_available', lambda: True)
    monkeypatch.setattr(hits, 'reference', no_ms1)
    assert passing({'name': 'alpha', 'scope': 'ms2'}) == {'f_alpha'}
    assert passing({'name': 'beta', 'scope': 'ms2'}) == set()
    # ...and an MS1 scope never looks at the library matches.
    monkeypatch.setattr(feature, 'atlas_available', lambda: False)
    with pytest.raises(FileNotFoundError):
        passing({'name': 'alpha', 'scope': 'ms1'})
    # Under an MS1 scope, library matches carry no verdict.
    payload = msms.matches(results, 'f_alpha', 300.1)
    hits.annotate_library_matches(results, payload['matches'],
                                  hits.for_source(hits.normalise({'name': 'zzz', 'scope': 'ms1'}),
                                                  'ms2'))
    assert all('passes' not in match for match in payload['matches'])


def test_library_matches_take_their_compounds_organisms(tiny_library, tmp_path, monkeypatch):
    from app import compounds
    from app.plotdata import feature, hits
    # Alpha in the compound database, drawn with its stereochemistry: the same
    # skeleton as the library's Alpha, which has none.
    pd.DataFrame([{
        'npaid': 'NPA000001', 'compound_id': 1, 'compound_name': 'Alpha',
        'compound_molecular_formula': 'C1', 'compound_accurate_mass': 299.0927,
        'compound_inchikey': 'AAAAAAAAAAAAAA-QQQQQQQQQQ-N', 'compound_smiles': 'CC1OC1CCO',
        'origin_type': 'Bacterium', 'genus': 'Streptomyces', 'origin_species': 'griseus',
    }]).to_csv(tmp_path / 'npatlas.tsv', sep='\t', index=False)
    compounds.build(tmp_path / 'compounds', npatlas=tmp_path / 'npatlas.tsv', workers=1,
                    log=lambda *_: None)
    monkeypatch.setattr(config, 'COMPOUNDS_DIR', tmp_path / 'compounds')
    monkeypatch.setattr(feature, 'atlas_available', lambda: False)
    compounds.forget()
    try:
        results = FakeResults(tmp_path, FEATURES)
        msms.search(results, fragdb(FEATURES), 0.7, match_precursor=True)
        passing = lambda level, value: hits.passing_features(results, hits.normalise(
            {'taxon': {'level': level, 'value': value}, 'scope': 'ms2'}))
        assert passing('genus', 'Streptomyces') == {'f_alpha'}
        assert passing('kingdom', 'Bacteria') == {'f_alpha'}
        assert passing('species', 'Streptomyces griseus') == {'f_alpha'}
        assert passing('genus', 'Aspergillus') == set()
        match = msms.matches(results, 'f_alpha', 300.1)['matches'][0]
        assert (match['kingdom'], match['genus'], match['origin_species'], match['organisms']) \
            == ('Bacteria', 'Streptomyces', 'griseus', 1)
        payload = msms.matches(results, 'f_alpha', 300.1)
        hits.annotate_library_matches(results, payload['matches'], hits.normalise(
            {'taxon': {'level': 'genus', 'value': 'Streptomyces'}}))
        assert all(match['passes'] for match in payload['matches'])
    finally:
        compounds.forget()


def test_without_a_compound_database_library_matches_have_no_organism(tiny_library, tmp_path,
                                                                     monkeypatch):
    from app import compounds
    from app.plotdata import feature, hits
    monkeypatch.setattr(config, 'COMPOUNDS_DIR', tmp_path / 'none')
    monkeypatch.setattr(feature, 'atlas_available', lambda: False)
    compounds.forget()
    results = FakeResults(tmp_path, FEATURES)
    msms.search(results, fragdb(FEATURES), 0.7, match_precursor=True)
    assert hits.passing_features(results, hits.normalise(
        {'taxon': {'level': 'genus', 'value': 'Streptomyces'}, 'scope': 'ms2'})) == set()
    assert msms.matches(results, 'f_alpha', 300.1)['matches'][0]['organisms'] == 0


ISO = [[450.2, 1000], [451.2, 300], [120, 30]]      # its precursor, isotope, one fragment


def test_a_precursor_and_its_isotope_are_not_fragments(libraries, tmp_path):
    libraries('public_pos', [*PUBLIC_POS,
                             (450.2, ISO, 'Iso', 'IIIIIIIIIIIIII-X-N', 'CCO', '[M+H]+')])
    features = {
        # The same precursor and isotope, and a fragment the library lacks.
        'f_iso': (450.2, [[450.2, 1000], [451.2, 280], [200, 20]]),
        # ...and with the library's one fragment too.
        'f_one': (450.2, [[450.2, 1000], [451.2, 280], [120, 30]]),
    }
    # Two matched peaks, and a cosine that would pass, from the precursor alone.
    query, library = msms.clean_peaks(features['f_iso'][1]), msms.clean_peaks(ISO)
    value, matched = msms.score(*query, *library)
    assert matched == 2 and value > 0.9

    record = msms.search(FakeResults(tmp_path, features), fragdb(features), 0.7)
    assert record['hits'] == {'f_iso': [], 'f_one': []} and record['min_fragments'] == 4
    one = FakeResults(tmp_path, features, {'ppmthresh': 10, 'msms_min_fragments': 1})
    record = msms.search(one, fragdb(features), 0.7)
    assert names(one, record) == {'f_iso': [], 'f_one': ['Iso']}
    assert record['hits']['f_one'][0][2] == 3         # matched peaks, precursor included


def test_the_analogue_minimum_comes_from_the_run(tiny_library, tmp_path):
    results = FakeResults(tmp_path, FEATURES)
    found = names(results, msms.search(results, fragdb(FEATURES), 0.7, match_precursor=False))
    assert 'Beta' in found['f_beta_analogue']
    strict = FakeResults(tmp_path, FEATURES, {'ppmthresh': 10, 'msms_min_fragments_analogue': 7})
    record = msms.search(strict, fragdb(FEATURES), 0.7, match_precursor=False)
    assert record['min_fragments'] == 7 and not any(record['hits'].values())
    assert msms.min_fragments({}, True) == 4 and msms.min_fragments({}, False) == 6
    assert msms.min_fragments({'msms_min_fragments': 'x'}, True) == 4


def test_precursor_match_accepts_the_feature_as_m_plus_na(tiny_library, tmp_path):
    # Alpha is an [M+H]+ entry at 300.1 (neutral 299.0927); its sodiated ion
    # is at 322.0819.
    sodiated = {'f_na': (299.092724 + msms.SODIUM, FEATURES['f_alpha'][1])}
    results = FakeResults(tmp_path, sodiated)
    record = msms.search(results, fragdb(sodiated), 0.5, match_precursor=True)
    assert record['hits']['f_na'], 'the sodiated feature found no match'
    match = msms.matches(results, 'f_na', sodiated['f_na'][0])['matches'][0]
    assert match['name'].startswith('Alpha') and match['feature_ion'] == '[M+Na]+'
    assert abs(match['delta_mz']) < 1e-3


# --- negative mode ----------------------------------------------------------

# Neutral masses of the negative-mode entries.
DELTA = 300.0928
EPSILON = 400.0
NEG_PEAKS = {'delta': [[80, 40], [120, 100], [161, 30], [205, 15]],
             'epsilon': [[96, 60], [140, 100], [190, 25], [250, 20], [301, 10]]}
NEGATIVE = {'ppmthresh': 10, 'ionmode': 'neg', 'search_adducts': ['[M-H]-', '[M+Cl]-']}


@pytest.fixture
def negative_library(libraries):
    libraries('public_pos', PUBLIC_POS)
    libraries('public_neg', [
        (DELTA + added('[M-H]-'), NEG_PEAKS['delta'], 'Delta', 'DDDDDDDDDDDDDD-X-N',
         'OC(=O)CCc1ccccc1', '[M-H]-'),
        # Formate adduct, written the way MS-DIAL writes it.
        (EPSILON + added('[M+HCOO]-'), NEG_PEAKS['epsilon'], 'Epsilon', 'EEEEEEEEEEEEEE-X-N',
         'OCC(O)CO', '[M+HCOO]-'),
    ], mode='Negative')


def test_a_negative_mode_run_is_searched_against_the_negative_library(negative_library,
                                                                      tmp_path):
    features = {
        'f_delta': (DELTA + added('[M-H]-') + 0.0005, NEG_PEAKS['delta']),
        # Alpha's ion and spectrum, which only the positive library holds.
        'f_alpha': FEATURES['f_alpha'],
    }
    results = FakeResults(tmp_path, features, NEGATIVE)
    record = msms.search(results, fragdb(features), 0.7, match_precursor=True)
    assert record['mode'] == 'neg' and record['libraries'] == ['public_neg']
    assert names(results, record) == {'f_delta': ['Delta'], 'f_alpha': []}
    assert msms.counts(results) == {'f_delta': 1, 'f_alpha': 0}
    payload = msms.matches(results, 'f_delta', features['f_delta'][0])
    assert payload['matches'][0]['precursortype'] == '[M-H]-'
    # The same output read as a positive-mode run has no search.
    assert msms.stored(FakeResults(tmp_path, features)) is None


def test_negative_precursor_types_and_feature_ions(negative_library, tmp_path):
    features = {
        # Epsilon is in the library as its formate adduct; this is its [M-H]-.
        'f_epsilon': (EPSILON + added('[M-H]-'), NEG_PEAKS['epsilon']),
        # Delta is in the library as [M-H]-; this is its chloride adduct.
        'f_delta_cl': (DELTA + ions.added('[M+Cl]-'), NEG_PEAKS['delta']),
    }
    results = FakeResults(tmp_path, features, NEGATIVE)
    record = msms.search(results, fragdb(features), 0.7, match_precursor=True)
    assert all(record['hits'].values()), record['hits']
    epsilon = msms.matches(results, 'f_epsilon', features['f_epsilon'][0])['matches'][0]
    assert epsilon['name'] == 'Epsilon' and epsilon['feature_ion'] == '[M-H]-'
    assert abs(epsilon['delta_mz']) < 1e-3
    delta = msms.matches(results, 'f_delta_cl', features['f_delta_cl'][0])['matches'][0]
    assert delta['name'] == 'Delta' and delta['feature_ion'] == '[M+Cl]-'
    assert abs(delta['delta_mz']) < 1e-3


def test_a_mode_without_a_library_is_not_searched(tiny_library, tmp_path):
    results = FakeResults(tmp_path, FEATURES, NEGATIVE)
    assert msms.available('pos') and not msms.available('neg')
    assert msms.available() and msms.installed_modes() == ['pos']
    with pytest.raises(FileNotFoundError, match='negative-mode'):
        msms.search(results, fragdb(FEATURES), 0.7)
    assert msms.stored(results) is None
    assert msms.matches(results, 'f_alpha', 300.1) == {'searched': False, 'matches': []}


# --- the internal libraries ---------------------------------------------------

ZETA = [[90, 30], [140, 100], [175, 45], [260, 20]]


@pytest.fixture
def with_internal(libraries):
    libraries('public_pos', PUBLIC_POS, label='Public')
    # An internal spectrum of a compound the public library lacks, and one
    # more of Alpha: the same structure, so it is counted once.
    libraries('internal_pos', [
        (420.2, ZETA, 'Zeta', 'ZZZZZZZZZZZZZZ-X-N', 'CCOC(=O)C', '[M+H]+'),
        (300.1, ALPHA, 'Alpha NIST', 'AAAAAAAAAAAAAA-Y-N', 'CC1OC1CCO', '[M+H]+'),
    ], access='cms', label='Internal')


def test_the_internal_libraries_are_searched_only_for_cms_members(with_internal, tmp_path):
    features = {'f_alpha': FEATURES['f_alpha'], 'f_zeta': (420.2005, ZETA)}
    public = FakeResults(tmp_path, features)
    member = FakeResults(tmp_path, features, access='cms')
    assert msms.library_set(public).labels == ['Public']
    assert msms.library_set(member).labels == ['Public', 'Internal']
    assert msms.installed_modes() == ['pos'] and msms.installed_modes('cms') == ['pos']

    record = msms.search(public, fragdb(features), 0.7)
    assert record['libraries'] == ['Public']
    assert names(public, record)['f_zeta'] == []

    record = msms.search(member, fragdb(features), 0.7)
    assert record['libraries'] == ['Public', 'Internal']
    found = names(member, record)
    assert found['f_zeta'] == ['Zeta']
    assert len(found['f_alpha']) == 1           # one structure, two libraries
    match = msms.matches(member, 'f_zeta', 420.2005)['matches'][0]
    assert match['library'] == 'Internal' and match['source'] == 'TestLib'

    # A member's search is not shown to anyone else, even for this run.
    assert msms.stored(public) is None and msms.counts(public) is None
    assert msms.matches(public, 'f_zeta', 420.2005) == {'searched': False, 'matches': []}
    assert msms.signature(public) != msms.signature(member)


def test_internal_hits_never_reach_a_non_member_through_the_hit_filters(with_internal, tmp_path,
                                                                        monkeypatch):
    from app.plotdata import feature, hits
    monkeypatch.setattr(feature, 'atlas_available', lambda: False)
    features = {'f_zeta': (420.2005, ZETA)}
    member = FakeResults(tmp_path, features, access='cms')
    msms.search(member, fragdb(features), 0.7)
    spec = hits.normalise({'name': 'zeta'})
    assert hits.passing_features(member, spec) == {'f_zeta'}
    public = FakeResults(tmp_path, features)
    with pytest.raises(FileNotFoundError):
        hits.passing_features(public, spec)     # nothing searched, for this viewer
    assert hits.top_library_matches(public, ['f_zeta']) == {}


def test_a_cms_only_mode_has_no_search_for_others(libraries, tmp_path):
    libraries('internal_neg', [
        (DELTA + added('[M-H]-'), NEG_PEAKS['delta'], 'Delta', 'DDDDDDDDDDDDDD-X-N', '',
         '[M-H]-')], access='cms', mode='Negative')
    assert not msms.available('neg') and msms.available('neg', 'cms')
    results = FakeResults(tmp_path, FEATURES, NEGATIVE)
    with pytest.raises(FileNotFoundError):
        msms.search(results, fragdb(FEATURES), 0.7)


# --- building -----------------------------------------------------------------

MIXED = """NAME: Late; a synonym
PRECURSORMZ: 401.1
PRECURSORTYPE: [M+H]+
IONMODE: Positive
INCHIKEY: PPPPPPPPPPPPPP-X-N
SMILES: CCO
Comment: source=a.msp; library=MassBank:AAFC; id=1
Num Peaks: 3
100\t50
150\t100
200\t30

NAME: Early
PRECURSORMZ: 201.1
PRECURSORTYPE: [M+Na]+
IONMODE: Positive
INCHIKEY: QQQQQQQQQQQQQQ-X-N
Comment: DB#=1; origin=MassBank High Quality Mass Spectral Database
Num Peaks: 3
80\t40
120\t100
161\t30

NAME: Too few peaks
PRECURSORMZ: 250.1
PRECURSORTYPE: [M+H]+
IONMODE: Positive
Num Peaks: 2
80\t40
120\t100

NAME: Negative one
PRECURSORMZ: 299.08
PRECURSORTYPE: [M-H]-
IONMODE: Negative
INCHIKEY: NNNNNNNNNNNNNN-X-N
Num Peaks: 3
80\t40
120\t100
161\t30
"""


def test_the_build_keeps_one_mode_in_precursor_order(tmp_path):
    source = tmp_path / 'mixed.msp'
    source.write_text(MIXED)
    info = msmslib.build(source, tmp_path / 'out', 'lib', label='Test', log=lambda *_: None)
    assert (info['mode'], info['access'], info['spectra'], info['skipped']) == ('pos', 'public', 2, 2)
    lib = msmslib.Library(tmp_path / 'out' / 'lib')
    assert list(lib.precursor) == [201.1, 401.1]
    assert lib.neutral[0] == pytest.approx(201.1 - 22.989218, abs=1e-5)
    rows = lib.rows([0, 1])
    assert rows[0]['name'] == 'Early' and rows[1]['name'] == 'Late'
    assert rows[0]['source'] == 'MassBank High Quality Mass Spectral Database'
    assert rows[1]['source'] == 'MassBank:AAFC' and rows[1]['precursortype'] == '[M+H]+'
    assert lib.structure[0] == msmslib.structure_hash('QQQQQQQQQQQQQQ-Y-N') != lib.structure[1]
    assert list(lib.peaks(1)[0]) == [100, 150, 200]

    negative = msmslib.build(source, tmp_path / 'out', 'neg', mode='neg', log=lambda *_: None)
    assert (negative['mode'], negative['spectra']) == ('neg', 1)
    assert msmslib.detect_mode(source) == 'pos'


def test_the_library_is_read_from_disk_not_memory(tmp_path):
    source = tmp_path / 'mixed.msp'
    source.write_text(MIXED)
    msmslib.build(source, tmp_path / 'out', 'lib', log=lambda *_: None)
    lib = msmslib.Library(tmp_path / 'out' / 'lib')
    assert isinstance(lib.mz, np.memmap) and isinstance(lib.precursor, np.memmap)
    # The analogue screen's matrix uses the mapped arrays as they are.
    matrix = lib.matrix
    assert np.shares_memory(matrix.indices, lib._bins[1])
    assert np.shares_memory(matrix.data, lib._bins[2])
    assert matrix.shape == (len(lib._bins[0]) - 1, 2)


def test_a_rebuild_replaces_the_library_and_a_failed_build_leaves_it(tmp_path):
    source = tmp_path / 'mixed.msp'
    source.write_text(MIXED)
    first = msmslib.build(source, tmp_path / 'out', 'lib', log=lambda *_: None)
    second = msmslib.build(source, tmp_path / 'out', 'lib', log=lambda *_: None)
    assert first['id'] != second['id']
    empty = tmp_path / 'empty.msp'
    empty.write_text('NAME: x\nPRECURSORMZ: 100\nNum Peaks: 0\n')
    with pytest.raises(ValueError):
        msmslib.build(empty, tmp_path / 'out', 'lib', log=lambda *_: None)
    assert json.loads((tmp_path / 'out' / 'lib' / 'library.json').read_text())['id'] == second['id']
    assert sorted(p.name for p in (tmp_path / 'out').iterdir()) == ['lib']


def _build_script():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        'build_msms_library', REPO_ROOT / 'scripts' / 'build_msms_library.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_build_script(tmp_path):
    script = _build_script()
    source = tmp_path / 'internal_pos.msp'
    source.write_text(MIXED)
    out = tmp_path / 'libs'
    assert script.main([str(source), '--access', 'cms', '--label', 'Internal',
                        '--out', str(out)]) == 0
    info = json.loads((out / 'internal_pos' / 'library.json').read_text())
    assert (info['access'], info['label'], info['mode']) == ('cms', 'Internal', 'pos')
    empty = tmp_path / 'empty.msp'
    empty.write_text('NAME: x\nPRECURSORMZ: 100\nNum Peaks: 0\n')
    assert script.main([str(empty), '--out', str(out)]) == 1
    assert not (out / 'empty').exists()
