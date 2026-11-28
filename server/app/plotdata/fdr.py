"""Dynamic false discovery rate: q-values recalculated over fewer tests.

A run's q-values are Benjamini-Hochberg over a family fixed when the analysis
ran: the features that passed filtering and are in the plotted feature sets,
and have a p-value. With dynamic FDR the family is the part of it that
Feature Info's filters leave, and the q-values are calculated again over that.

The family must not depend on the results, so filters that test what the
comparison tests are not applied to it: the fold change, p and q columns, and
any Sets clause naming one of the two compared groups. The Sel and Flag
filters are applied in the browser and never reach the server.
"""

import numpy as np

from ..results import Memo, file_key

# Table columns whose filters are left out of the family.
IGNORED_COLUMNS = ('fc', 'p', 'q')

_FAMILIES = Memo(limit=8)


def bh(p):
    """Benjamini-Hochberg q-values for p-values ``p``. The step-up minimum
    gives tied p-values the same q-value."""
    p = np.asarray(p, dtype=float)
    m = len(p)
    if not m:
        return p.copy()
    order = np.argsort(p, kind='stable')
    ranked = p[order] * m / np.arange(1, m + 1)
    ranked = np.minimum.accumulate(ranked[::-1])[::-1]
    q = np.empty(m)
    q[order] = np.minimum(ranked, 1.0)
    return q


def original_family(results):
    """``{compound: p}`` for the run's tests: the features with both a
    p-value and a q-value. None when the run has no q-values."""
    path = results.iondict_path

    def build():
        iondict = results.iondict(copy=False)
        if '-logq' not in iondict.columns or '-logp' not in iondict.columns:
            return None
        tested = (iondict['-logq'].notna() & iondict['-logp'].notna()).to_numpy()
        if not tested.any():
            return None
        compounds = iondict['Compound'].astype(str).to_numpy()[tested]
        p = 10 ** -iondict['-logp'].to_numpy(dtype=float)[tested]
        return dict(zip(compounds, p))
    return _FAMILIES.get(file_key(path), build)


def family_options(results, options):
    """The table options that pick the family: the table's own, less the
    filters that would make it depend on the results."""
    from .feature import VIEW_OPTIONS
    filters = {key: value for key, value in (options.get('filters') or {}).items()
               if key not in IGNORED_COLUMNS}
    if filters.get('groups'):
        compared = {token for name in results.params().get('statstgrps') or []
                    for token in str(name).split()}
        entry = dict(filters['groups'])
        for key in ('required', 'excluded', 'allowed'):
            if entry.get(key):
                entry[key] = [token for token in entry[key] if token not in compared]
        filters['groups'] = entry
    chosen = {key: options.get(key) for key in VIEW_OPTIONS}
    chosen.update(filters=filters, sort=None, descending=False, include_filtered=False,
                  dynamic_fdr=False)
    return chosen


def dynamic(results, options, ms2_ids=None, ms2_stamp=None):
    """``{'q': {compound: q}, 'tests': n, 'of': N}``: q-values over the n of
    the run's N tests that the table's filters leave."""
    from .feature import _view
    family = original_family(results)
    if family is None:
        raise ValueError('this run has no q-values to recalculate')
    view = _view(results, family_options(results, options), ms2_ids, ms2_stamp)
    members = [str(compound) for compound in view['ids'] if str(compound) in family]
    q = bh([family[compound] for compound in members])
    return {'q': dict(zip(members, q.tolist())), 'tests': len(members), 'of': len(family)}
