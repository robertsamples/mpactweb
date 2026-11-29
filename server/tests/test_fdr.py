"""Dynamic FDR: Benjamini-Hochberg over fewer tests, the family it is
calculated over, and q-values for features with no p-value."""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import results as resultstore  # noqa: E402
from app.plotdata import fdr  # noqa: E402


def test_benjamini_hochberg():
    q = fdr.bh([0.01, 0.04, 0.03, 0.005])
    np.testing.assert_allclose(q, [0.02, 0.04, 0.04, 0.02])
    # Tied p-values share a q-value, the smaller one.
    np.testing.assert_allclose(fdr.bh([0.01, 0.01, 0.5]), [0.015, 0.015, 0.5])
    assert (fdr.bh([0.9, 0.95]) <= 1).all()
    assert len(fdr.bh([])) == 0


def test_benjamini_hochberg_matches_statsmodels():
    multitest = pytest.importorskip('statsmodels.stats.multitest')
    p = np.random.default_rng(1).uniform(size=500) ** 3
    expected = multitest.multipletests(p, method='fdr_bh')[1]
    np.testing.assert_allclose(fdr.bh(p), expected, rtol=1e-12)


def test_fewer_tests_give_smaller_q_values_for_the_same_p():
    p = np.array([0.001, 0.002, 0.2, 0.5, 0.8, 0.9])
    full = fdr.bh(p)
    kept = fdr.bh(p[:3])
    assert (kept <= full[:3]).all() and kept[0] < full[0]


def test_a_feature_without_a_p_value_shows_no_q_value():
    # Runs analysed before the core fix stored the family's smallest q-value.
    frame = pd.DataFrame({'Compound': ['a', 'b'], '-logp': [2.0, np.nan], '-logq': [1.5, 3.4]})
    fixed = resultstore._untested_have_no_q(frame)
    assert fixed.loc[0, '-logq'] == 1.5 and np.isnan(fixed.loc[1, '-logq'])


def test_the_family_ignores_filters_that_test_the_comparison():
    results = SimpleNamespace(params=lambda: {'statstgrps': ['Palo Rumbo', 'Tunel']})
    options = {
        'filters': {
            'fc': {'min': 2}, 'p': {'max': 0.05}, 'q': {'max': 0.05},
            'm/z': {'min': 100, 'max': 500},
            'groups': {'required': ['Palo Rumbo', 'media'], 'excluded': ['Tunel', 'Blank']},
        },
        'hit_filter': {'name': 'mycin'}, 'sort': 'fc', 'descending': True,
        'include_filtered': True, 'dynamic_fdr': True,
    }
    chosen = fdr.family_options(results, options)
    assert set(chosen['filters']) == {'m/z', 'groups'}
    assert chosen['filters']['groups'] == {'required': ['media'], 'excluded': ['Blank']}
    assert chosen['hit_filter'] == {'name': 'mycin'}
    assert (chosen['sort'], chosen['include_filtered'], chosen['dynamic_fdr']) == \
        (None, False, False)
    # The caller's options are left as they were.
    assert set(options['filters']) == {'fc', 'p', 'q', 'm/z', 'groups'}
