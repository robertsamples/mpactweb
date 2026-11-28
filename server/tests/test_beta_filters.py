"""The beta filters (mass defect, isotope, adduct) and the ion mode.

Three things are pinned here: that the form's switches become the pipeline
parameters they claim to (each of the isotope and adduct filters takes over a
step of the published pipeline while it is on, and gives it back when it is
off); that one table of ion forms feeds the adduct filter, the database
search and the fragment formulae consistently in both modes; and that a real
run with the filters on reaches every results view.
"""

import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import inspect as inspection                 # noqa: E402
from app import ions, mpctsession                     # noqa: E402
from app import params as params_builder              # noqa: E402
from app.core import dbsearch                         # noqa: E402
from app.plotdata import feature as featuredata       # noqa: E402
from app.plotdata import formula                      # noqa: E402
from app.schemas import AnalysisSettings              # noqa: E402

GROUPS = ['Blanks', 'Control', 'Treated']


class FakeRun:
    def __init__(self, tmp_path):
        self.output_root = tmp_path / 'output'
        self.output_root.mkdir(parents=True, exist_ok=True)
        self.root = tmp_path


def build(tmp_path, **overrides):
    raw = tmp_path / 'rawdata'
    raw.mkdir(exist_ok=True)
    inputs = {}
    for kind, name in (('peaktable', 'peaks.csv'), ('samplelist', 'samples.csv'),
                       ('metadata', 'metadata.csv')):
        (raw / name).write_text('placeholder')
        inputs[kind] = raw / name
    settings = AnalysisSettings(blnkgrp='Blanks', expgrp='Treated', ctrgrp='Control', **overrides)
    params, _ = params_builder.build_params(FakeRun(tmp_path), settings, GROUPS, inputs)
    return params


# --- the form's defaults ---------------------------------------------------

def test_only_the_mass_defect_filter_starts_on():
    settings = AnalysisSettings()
    assert (settings.mdfil, settings.relfil_beta, settings.adductgrp) == (True, False, False)
    assert settings.ionmode == 'pos'


def test_default_parameters_leave_the_published_steps_alone(tmp_path):
    params = build(tmp_path)
    assert params.mdfil is True
    assert params.relfil is True and params.relfil_mode == 'legacy'
    assert params.decon is True and params.adductgrp is False
    assert params.graphfilters == ['cv', 'rel', 'insource']
    # Nothing of a filter that is off is handed to the pipeline.
    assert not hasattr(params, 'adduct_list') and not hasattr(params, 'iso_ppm')


# --- each beta filter takes over one step ----------------------------------

def test_the_isotope_filter_runs_in_place_of_peak_correction(tmp_path):
    # Peak correction itself is unticked: the beta switch alone turns the step on.
    params = build(tmp_path, relfil=False, relfil_beta=True, iso_ppm=8, ring_ppm=500)
    assert params.relfil is True and params.relfil_mode == 'beta'
    assert 'rel' in params.graphfilters
    assert (params.iso_ppm, params.ring_ppm, params.iso_max_n) == (8.0, 500.0, 3)
    assert params.corr_cut == 0.75


def test_peak_correction_settings_survive_the_isotope_filter(tmp_path):
    params = build(tmp_path, relfil_beta=True, ringingwin=0.4, isopeakwin=0.02)
    assert (params.ringingwin, params.isopeakwin) == (0.4, 0.02)


def test_the_adduct_filter_runs_in_place_of_deconvolution(tmp_path):
    params = build(tmp_path, decon=True, adductgrp=True, adduct_ppm=5, adduct_rt_win=0.03)
    assert params.adductgrp is True and params.decon is False
    assert 'insource' not in params.graphfilters
    assert (params.adduct_mode, params.adduct_ppm, params.adduct_rt_win) == ('pos', 5.0, 0.03)
    names = [name for name, _ in params.adduct_list]
    assert names == ['M+Na', 'M+K', 'M+NH4', 'M-H2O+H', 'M-2H2O+H']


def test_the_adduct_list_follows_the_ion_mode(tmp_path):
    params = build(tmp_path, adductgrp=True, ionmode='neg')
    assert params.adduct_mode == 'neg'
    deltas = dict(params.adduct_list)
    assert set(deltas) == {'M+Cl', 'M+FA-H', 'M+Hac-H', 'M-H2O-H', 'M-CO2-H'}
    assert deltas['M+Cl'] == pytest.approx(35.97668, abs=1e-4)
    assert deltas['M-CO2-H'] == pytest.approx(-43.98983, abs=1e-4)


def test_the_mass_defect_filter_can_be_turned_off(tmp_path):
    assert build(tmp_path, mdfil=False).mdfil is False


def test_unknown_ion_forms_are_refused():
    with pytest.raises(ValueError, match='unknown ion form'):
        AnalysisSettings(adducts=['[M+Na]+', '[M+Unobtainium]+'])


# --- the ion table ---------------------------------------------------------

def test_ion_masses_are_those_of_the_ions():
    # Differences between forms of one molecule, as measured between peaks.
    assert ions.added('[M+Na]+') - ions.added('[M+H]+') == pytest.approx(21.98194, abs=1e-5)
    assert ions.added('[M+K]+') - ions.added('[M+H]+') == pytest.approx(37.95588, abs=1e-5)
    assert ions.added('[M+NH4]+') - ions.added('[M+H]+') == pytest.approx(17.02655, abs=1e-5)
    assert ions.added('[M-H]-') == pytest.approx(-1.007276, abs=1e-6)
    assert ions.added('[M+Cl]-') == pytest.approx(34.969402, abs=1e-5)
    assert ions.added('[M+FA-H]-') == pytest.approx(44.998203, abs=1e-5)


def test_one_selection_holds_both_modes():
    chosen = AnalysisSettings().search_adducts
    assert ions.search_ions('pos', chosen) == ['[M+H]+', '[M+Na]+']
    assert ions.search_ions('neg', chosen) == ['[M-H]-', '[M+Cl]-']
    # Nothing of the mode ticked: its defaults, not an empty search.
    assert ions.search_ions('neg', ['[M+H]+']) == ['[M-H]-', '[M+Cl]-']


def test_a_run_from_before_ion_forms_searches_the_built_in_pair():
    assert ions.run_ions({}) == ['[M+H]+', '[M+Na]+']
    assert ions.run_ions({'ionmode': 'neg', 'search_adducts': ['[M-H]-', '[M+H]+']}) == ['[M-H]-']


# --- fragment formulae for anions ------------------------------------------

def test_anion_masses():
    glucose = 'C6H12O6'
    assert formula.ion_mz(formula.ion(glucose, '[M-H]-'), -1) == pytest.approx(179.05611, abs=1e-4)
    assert formula.ion_mz(formula.ion(glucose, '[M+Cl]-'), -1) == pytest.approx(215.03279, abs=1e-4)
    assert formula.ion_mz(formula.ion(glucose, '[M+H]+'), 1) == pytest.approx(181.07066, abs=1e-4)


def test_a_formula_is_only_its_own_ion_in_its_own_polarity():
    assert formula.ion('C5H4NO2-', '[M-H]-') == {'C': 5, 'H': 4, 'N': 1, 'O': 2}
    assert formula.ion('C5H4NO2-', '[M+H]+') is None
    assert formula.ion('C12H17N4OS+', '[M-H]-') is None


def test_fragments_of_an_anion_are_annotated():
    # Deprotonated benzoic acid losing CO2: C7H5O2- (121.0295) -> C6H5- (77.0397).
    parent = formula.ion('C7H6O2', '[M-H]-')
    pattern = [(77.0397, 100.0), (121.0295, 40.0)]
    report = formula.report(pattern, 121.0295, 10, [('C7H6O2', '[M-H]-')])
    entry = report['C7H6O2|[M-H]-']
    assert entry['ion'] == formula.text(parent) == 'C7H5O2'
    fragment = next(peak for peak in entry['peaks'] if peak['index'] == 0)
    assert (fragment['formula'], fragment['loss']) == ('C6H5', 'CO2')
    # The same spectrum read as a cation's does not fit at all.
    assert formula.report(pattern, 121.0295, 10, [('C7H6O2', '[M+H]+')]) == {}


# --- database search by ion form -------------------------------------------

def _atlas():
    neutral = np.array([180.06339, 300.10000, 420.20000, 264.07500])
    return pd.DataFrame({
        'compound_name': ['a', 'b', 'c', 'd'],
        'compound_molecular_formula': ['C6H12O6', '', '', ''],
        'compound_accurate_mass': neutral,
        'compound_m_plus_h': neutral + 1.007276,
        'compound_m_plus_na': neutral + 22.989218,
    }, index=pd.Index([1, 2, 3, 4], name='compound_id'))


def _outputs(tmp_path, masses):
    ids = [f'f{i}' for i in range(len(masses))]
    pd.DataFrame({'Compound': ids, 'm/z': masses, 'Retention time (min)': 1.0}).to_csv(
        tmp_path / 'iondict.csv', index=False)
    rows = [['', '', '', 'G'], ['', '', '', 'S'], ['Compound', 'm/z', 'Retention time (min)', 'inj']]
    rows += [[i, m, 1.0, 10] for i, m in zip(ids[:-1], masses[:-1])]     # the last one was filtered out
    pd.DataFrame(rows).to_csv(tmp_path / 'x_filtered.csv', index=False, header=False)
    return ids


@pytest.fixture
def atlas_db(tmp_path, monkeypatch):
    """``_atlas()`` compiled as the compound database, installed."""
    from app import compounds, config
    from app.plotdata import hits
    atlas = _atlas().reset_index()
    atlas['compound_inchikey'] = [f'{c * 14}-AAAAAAAAAA-N' for c in 'ABCD']
    atlas.to_csv(tmp_path / 'npatlas.tsv', sep='\t', index=False)
    compounds.build(tmp_path / 'compounds', npatlas=tmp_path / 'npatlas.tsv', workers=1,
                    log=lambda *_: None)
    monkeypatch.setattr(config, 'COMPOUNDS_DIR', tmp_path / 'compounds')
    compounds.forget()
    hits._REFERENCES.clear()
    yield
    compounds.forget()
    hits._REFERENCES.clear()


NEGATIVE = {'ionmode': 'neg', 'search_adducts': ['[M-H]-', '[M+Cl]-']}


def test_negative_mode_matches_by_the_negative_ions(atlas_db):
    as_anion = featuredata.matches_for_mass(NEGATIVE, 180.06339 - 1.007276, 10)
    assert [(m['compound_name'], m['adduct']) for m in as_anion] == [('a', '[M-H]-')]
    chloride = featuredata.matches_for_mass(NEGATIVE, 300.1 + 34.969402, 10)
    assert [(m['compound_name'], m['adduct']) for m in chloride] == [('b', '[M+Cl]-')]
    # The same mass means nothing as a positive ion.
    assert featuredata.matches_for_mass({}, 180.06339 - 1.007276, 10) == []


def test_the_general_search_counts_what_the_vendored_one_counts(tmp_path, atlas_db):
    from app.plotdata import hits
    masses = [181.070666, 323.089218, 500.0, 265.082276, 421.207276]
    _outputs(tmp_path, masses)
    dbsearch.search_npatlas(tmp_path, 'x', _atlas(), 10)
    vendored = pd.read_csv(tmp_path / 'iondict.csv', index_col=0)['hits']

    _outputs(tmp_path, masses)
    from app.core import csvcache
    csvcache.invalidate()
    searched, matched = featuredata.search_atlas(tmp_path, 'x', hits.reference({}), 10)
    general = pd.read_csv(tmp_path / 'iondict.csv', index_col=0)['hits']

    pd.testing.assert_series_equal(vendored, general)
    assert (searched, matched) == (4, 3)
    assert np.isnan(general['f4'])          # not searched: it did not pass filtering


# --- sessions ---------------------------------------------------------------

def _saved(**attrs):
    base = dict(graphfilters=['cv', 'rel', 'insource'], statstgrps=['A', 'B'], queries=[])
    base.update(attrs)
    return SimpleNamespace(**base)


def test_a_session_from_before_the_beta_filters_gets_the_defaults():
    settings = mpctsession.settings_from(_saved(), [])
    assert (settings['mdfil'], settings['relfil_beta'], settings['adductgrp']) == (True, False, False)
    assert settings['ionmode'] == 'pos'
    assert settings['adducts'] == AnalysisSettings().adducts
    AnalysisSettings(**settings)            # and it is a form the server accepts


def test_a_session_keeps_the_beta_settings_it_was_saved_with():
    warnings = []
    settings = mpctsession.settings_from(_saved(
        mdfil=False, md_halogen=True, relfil_mode='beta', iso_ppm=6.0, adductgrp=True,
        adduct_mode='neg', adduct_ppm=4.0, adducts=['[M+Cl]-', '[M+Gone]-'],
        search_adducts=['[M-H]-'], corr_cut=0.8, ring_ratio_max=7.0), warnings)
    assert (settings['mdfil'], settings['md_halogen']) == (False, True)
    assert settings['relfil_beta'] is True and settings['iso_ppm'] == 6.0
    assert settings['adductgrp'] is True and settings['ionmode'] == 'neg'
    assert settings['adducts'] == ['[M+Cl]-']           # a form this version lacks is dropped
    assert settings['search_adducts'] == ['[M-H]-']
    assert settings['corr_cut'] == 0.8
    assert settings['ring_ratio_max'] == 0.01 and any('ring_ratio_max' in w for w in warnings)
    AnalysisSettings(**settings)


def test_parameters_round_trip_through_a_session(tmp_path):
    params = build(tmp_path, mdfil=False, relfil_beta=True, adductgrp=True, ionmode='neg',
                   adducts=['[M+Cl]-'], search_adducts=['[M-H]-', '[M+FA-H]-'], iso_ppm=7)
    settings = mpctsession.settings_from(params, [])
    assert (settings['mdfil'], settings['relfil_beta'], settings['adductgrp']) == (False, True, True)
    assert (settings['ionmode'], settings['iso_ppm']) == ('neg', 7.0)
    assert settings['adducts'] == ['[M+Cl]-']
    assert settings['search_adducts'] == ['[M-H]-', '[M+FA-H]-']


def test_cv_cutoff_starts_on_and_normalization_off(tmp_path):
    params = build(tmp_path)
    assert params.cvgate is True and params.cvgate_frac == 0.01
    assert params.samplenorm == 'none'


def test_cv_cutoff_and_normalization_reach_the_pipeline(tmp_path):
    params = build(tmp_path, cvgate=True, cvgate_frac=0.03, samplenorm='pqn')
    assert (params.cvgate, params.cvgate_frac, params.samplenorm) == (True, 0.03, 'pqn')
    # The cutoff is part of the CV filter; with that off it does nothing.
    assert build(tmp_path, cvgate=True, CVfil=False).cvgate is False


def test_normalization_leaves_out_only_known_groups(tmp_path):
    params = build(tmp_path, samplenorm='pqn',
                   samplenorm_skip=['Control', 'not a group', 'Control'])
    assert params.samplenorm_skip == ['Control']
    settings = mpctsession.settings_from(params, [])
    assert settings['samplenorm_skip'] == ['Control']
    assert mpctsession.settings_from(_saved(), [])['samplenorm_skip'] == []
    assert build(tmp_path).samplenorm_skip == []


def test_cv_cutoff_must_be_a_fraction():
    with pytest.raises(ValueError):
        AnalysisSettings(cvgate_frac=0)
    with pytest.raises(ValueError):
        AnalysisSettings(samplenorm='median')


def test_cv_cutoff_and_normalization_round_trip_through_a_session(tmp_path):
    params = build(tmp_path, cvgate=True, cvgate_frac=0.02, samplenorm='sum')
    settings = mpctsession.settings_from(params, [])
    assert (settings['cvgate'], settings['cvgate_frac'], settings['samplenorm']) == (True, 0.02, 'sum')
    old = mpctsession.settings_from(_saved(), [])
    # A session from before the cutoff gets the form's default; one saved
    # with it off keeps it off.
    assert (old['cvgate'], old['samplenorm']) == (True, 'none')
    off = mpctsession.settings_from(build(tmp_path, cvgate=False), [])
    assert off['cvgate'] is False


# --- what an uploaded file says about its polarity --------------------------

@pytest.mark.parametrize('text,expected', [
    ('NAME: x\nPRECURSORTYPE: [M-H]-\nIONMODE: Negative\nNum Peaks: 0\n', 'neg'),
    ('Name: Unknown\nCharge: 1+\nPrecursorMZ: 102.15\n', 'pos'),
    ('BEGIN IONS\nPEPMASS=301.1\nCHARGE=1-\nEND IONS\n', 'neg'),
    ('Alignment ID\tAverage Mz\tAdduct type\n0\t150.02\t[M+H]+\n1\t151.03\t[M+H]+\n', 'pos'),
    ('Compound,m/z,Retention time (min),a,b\n1,150.02,1.0,5,6\n', None),
])
def test_ionmode_hint(tmp_path, text, expected):
    path = tmp_path / 'file.txt'
    path.write_text(text)
    assert inspection.ionmode_hint(path) == expected


# --- a real run with every beta filter on -----------------------------------

@pytest.fixture(scope='module')
def client(tmp_path_factory):
    root = tmp_path_factory.mktemp('mpact-beta')
    os.environ['MPACT_DATA_ROOT'] = str(root)
    os.environ['MPACT_DEV'] = '1'
    os.environ['MPACT_PVCLUST_NBOOT'] = '50'
    from fastapi.testclient import TestClient

    from app import config
    from app.main import app
    config.reload()
    with TestClient(app) as test_client:
        yield test_client


def _run(client, **overrides):
    info = client.get('/api/files/demo').json()
    if not any(d['id'] == 'pty087i2' and d['available'] for d in info['datasets']):
        pytest.skip('the PTY087I2 demo dataset is not installed')
    records = client.post('/api/files/demo', json={'id': 'pty087i2'}).json()
    inputs = {record['kind']: record['id'] for record in records}
    groups = client.post('/api/files/groups', json={
        kind: inputs[kind] for kind in ('peaktable', 'samplelist', 'metadata')}).json()
    settings = client.get('/api/runs/defaults').json()['settings']
    settings.update(blnkgrp=groups['suggested']['blank'], expgrp=groups['suggested']['experimental'],
                    ctrgrp=groups['suggested']['control'], **overrides)
    started = client.post('/api/runs', json={'inputs': inputs, 'settings': settings})
    assert started.status_code == 200, started.text
    run_id = started.json()['run_id']
    deadline = time.time() + 900
    while time.time() < deadline:
        status = client.get(f'/api/runs/{run_id}/status').json()
        if status['state'] in ('complete', 'failed', 'cancelled'):
            break
        time.sleep(0.5)
    assert status['state'] == 'complete', status
    return run_id


@pytest.fixture(scope='module')
def beta_run(client):
    return _run(client, mdfil=True, relfil_beta=True, adductgrp=True)


def _plot(client, run_id, name):
    response = client.post(f'/api/runs/{run_id}/plots/{name}', json={})
    assert response.status_code == 200, response.text
    return response.json()


def test_every_beta_filter_reports_its_yield(client, beta_run):
    summary = _plot(client, beta_run, 'summary')
    counts = {row['label']: row['count'] for row in summary['filters']}
    assert counts['Failing mass defect filtering (beta)'] > 0
    assert counts['Removed by adduct filtering (beta)'] > 0
    assert 'Failing isotope filtering (beta)' in counts
    # The steps the beta filters stood in for did not run.
    assert 'Failing peak correction filtering' not in counts
    assert 'Failing in-source/deconvolution filtering' not in counts


def test_removed_features_are_classed_and_not_plotted(client, beta_run):
    summary = _plot(client, beta_run, 'summary')
    passing = summary['counts']['features_passing']
    quality = {series['name']: series['count'] for series in _plot(client, beta_run, 'quality')['series']}
    assert quality['Mass defect (beta)'] > 0 and quality['Adducts (beta)'] > 0
    assert quality['High Quality'] == passing
    assert sum(quality.values()) == summary['counts']['features_total']
    treemap = {item['label'] for item in _plot(client, beta_run, 'treemap')['items']}
    assert {'Mass defect', 'Adducts', 'High Quality'} <= treemap
    plotted = sum(series['count'] for series in _plot(client, beta_run, 'mzrt')['series'])
    assert plotted == passing


def test_the_attribution_table_can_be_downloaded(client, beta_run):
    keys = [item['key'] for item in client.get(f'/api/runs/{beta_run}/downloads').json()]
    assert 'adduct_attribution' in keys
    body = client.get(f'/api/runs/{beta_run}/downloads/adduct_attribution').text
    assert body.startswith('Compound,m/z,Retention time (min),adduct_form,is_main')


def test_a_negative_mode_run_searches_as_anions_and_uses_the_negative_msms_library(
        client, tmp_path, monkeypatch):
    from app import config, msmslib
    run_id = _run(client, ionmode='neg')
    searched = client.post(f'/api/runs/{run_id}/dbsearch', json={})
    assert searched.status_code == 200, searched.text
    assert searched.json()['ions'] == ['[M-H]-', '[M+Cl]-']

    def library(name, access, records):
        source = tmp_path / f'{name}.msp'
        source.write_text('\n'.join(
            f'NAME: {title}\nPRECURSORMZ: {precursor}\nPRECURSORTYPE: {kind}\n'
            f'IONMODE: Negative\nINCHIKEY: {title.upper() * 3}-X-N\nNum Peaks: 3\n'
            '80\t40\n120\t100\n161\t30\n' for title, precursor, kind in records))
        msmslib.build(source, tmp_path / 'msms', name, label=name, access=access,
                      log=lambda *_: None)

    # Without a negative-mode library there is no MS/MS search for the run,
    # whatever positive-mode libraries the server has.
    monkeypatch.setattr(config, 'MSMS_DIR', tmp_path / 'msms')
    msmslib.forget()
    table = client.post(f'/api/runs/{run_id}/features', json={'limit': 1}).json()
    assert table['msms_available'] is False
    missing = client.post(f'/api/runs/{run_id}/msmssearch', json={})
    assert missing.status_code == 503 and 'negative-mode' in missing.json()['detail']

    # An internal library alone is still none, except for a CMS member.
    library('internal_neg', 'cms', [('Delta', 299.0855, '[M-H]-')])
    assert client.post(f'/api/runs/{run_id}/features',
                       json={'limit': 1}).json()['msms_available'] is False
    monkeypatch.setattr(config, 'ROLE_WITHOUT_ACCOUNTS', 'cms')
    table = client.post(f'/api/runs/{run_id}/features', json={'limit': 1}).json()
    assert table['msms_available'] is True and table['msms_libraries'] == ['internal_neg']
    monkeypatch.setattr(config, 'ROLE_WITHOUT_ACCOUNTS', 'internal')

    # With a public one, the run is searched against it.
    library('public_neg', 'public', [('Delta', 299.0855, '[M-H]-'),
                                     ('Epsilon', 445.0, '[M+HCOO]-')])
    table = client.post(f'/api/runs/{run_id}/features', json={'limit': 1}).json()
    assert table['msms_available'] is True and table['msms_libraries'] == ['public_neg']
    found = client.post(f'/api/runs/{run_id}/msmssearch', json={'match_precursor': False})
    assert found.status_code == 200, found.text
    assert found.json()['searched'] > 0 and found.json()['libraries'] == ['public_neg']
    health = client.get('/api/health').json()
    assert 'neg' in health['msms_modes'] and health['msms'] is True
    msmslib.forget()


def test_a_run_without_beta_filters_shows_none_of_their_classes(client):
    run_id = _run(client, mdfil=False)
    quality = [series['name'] for series in _plot(client, run_id, 'quality')['series']]
    assert quality == ['Mispicked', 'Blank features', 'Nonreproducable', 'In-source ions',
                       'High Quality']
    labels = [row['label'] for row in _plot(client, run_id, 'summary')['filters']]
    assert not any('beta' in label for label in labels)
    keys = [item['key'] for item in client.get(f'/api/runs/{run_id}/downloads').json()]
    assert 'adduct_attribution' not in keys


def test_the_bootstrap_dendrogram_has_support_for_every_branch(client, beta_run):
    for view in ('Technical Replicates', 'Biological Replicates'):
        response = client.post(f'/api/runs/{beta_run}/plots/dendrogram',
                               json={'bootstrap': True, 'view': view})
        assert response.status_code == 200, response.text
        payload = response.json()
        values = payload['bootstrap_values']
        assert len(values) == len(payload['leaves']) - 1 == len(payload['icoord'])
        assert all(0 <= v['au'] <= 1 and 0 <= v['bp'] <= 1 for v in values)


def test_a_run_with_the_cv_cutoff_and_normalization(client):
    run_id = _run(client, cvgate=True, cvgate_frac=0.01, samplenorm='pqn')
    keys = [item['key'] for item in client.get(f'/api/runs/{run_id}/downloads').json()]
    assert {'normfactors', 'filtered_raw'} <= set(keys)
    factors = client.get(f'/api/runs/{run_id}/downloads/normfactors').text
    assert factors.startswith('Group,Sample,injections,relative signal,factor')
    info = client.get(f'/api/runs/{run_id}/downloads/analysisinfo').text
    assert 'CV sample cutoff (beta): 0.01' in info
    assert 'Sample normalization (beta): probabilistic quotient' in info
    for name in ('summary', 'cvplot', 'volcano', 'ordination', 'heatmap'):
        _plot(client, run_id, name)


def test_normalization_leaves_a_group_out_and_warns_about_extremes(client):
    groups = client.post('/api/files/groups', json={
        kind: record['id'] for record in client.post('/api/files/demo', json={'id': 'pty087i2'}).json()
        if (kind := record['kind']) in ('peaktable', 'samplelist', 'metadata')}).json()
    blank = groups['suggested']['blank']
    left_out = next(g for g in groups['groups'] if g != blank)
    run_id = _run(client, samplenorm='sum', samplenorm_skip=[left_out])
    factors = client.get(f'/api/runs/{run_id}/downloads/normfactors').text.splitlines()
    rows = [line.split(',') for line in factors[1:]]
    assert all(row[4] == '1.0' and row[3] == '' for row in rows if row[0] == left_out)
    info = client.get(f'/api/runs/{run_id}/downloads/analysisinfo').text
    assert f'Left out of normalization: {left_out}' in info
    status = client.get(f'/api/runs/{run_id}/status').json()
    extreme = [w for w in status['warnings'] if w.startswith('Sample normalization')]
    log = client.get(f'/api/runs/{run_id}/log').json()['log']
    # The status warning and the log line come from the same 5x rule.
    assert bool(extreme) == ('more than 5x from the median sample' in log)
