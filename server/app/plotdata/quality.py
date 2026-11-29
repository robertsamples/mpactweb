"""Data Review tab: CV rarefaction curve, quality scores, and the filter
treemap / feature-set UpSet views.

Web halves of ``plotting.prev_cv``, ``plotting.plot_treemap`` and
``plotting.plot_upset``. The CV metrics come straight from the vendored
``qualityscore.compute_cv_quality``; the treemap and UpSet set-membership
counts are re-derived here the same way the desktop derives them, then laid
out client-side (``squarify``/``upsetplot`` are matplotlib renderers, and
their layout maths is small enough to do in the browser -- see
``web/src/plots/treemap.js``).
"""

import numpy as np
import pandas as pd

from ..core import qualityscore
from ..results import derived, file_key


def _missing_injections(results, params):
    """``qualityscore.missing_injections`` for a run whose CV filter did not
    yet record it, from the run's formatted table; None without one."""
    path = results.formatted_path
    if not path.exists():
        return None
    gate = float(params.get('cvgate_frac', 0.01)) if params.get('cvgate') else None

    def build():
        frame = pd.read_csv(path, sep=',', header=[0, 1, 2], index_col=[0, 1, 2])
        return qualityscore.missing_injections(frame, gate)
    return derived(('cv-missing', gate) + file_key(path), build)


def cvplot(results, options=None):
    """CV rarefaction curves plus the Reproducibility / Skewness /
    Multimodality / Overall scores shown beside the Data Review tab, and the
    median CV distribution split by missing injections."""
    params = results.params()
    if not params.get('CVfil'):
        raise ValueError('the CV plot needs CV filtering enabled in Filtering Settings')

    iondict = results.load_iondict_indexed()
    header = results.raw_header()
    # Average injections per sample: the count-statistics noise model that
    # sets the CV axis scale.
    average_n = header['Injection'].nunique() / max(1, header['Sample'].nunique())

    column = qualityscore.MISSING_COLUMN
    if column not in iondict.columns:
        share = _missing_injections(results, params)
        if share is not None:
            iondict = iondict.copy()
            iondict[column] = share[~share.index.duplicated()].reindex(iondict.index).to_numpy()

    result = qualityscore.compute_cv_quality(iondict, average_n)
    mean_curve, med_curve = result.iondictmean, result.iondictmed

    cvparam = params.get('cvparam', 'median CV')
    cvthresh = float(params.get('cvthresh', 0.2))
    # Percentage of features at the CV threshold: the horizontal guide line
    # the desktop draws, found by nearest CV value in the active ordering.
    threshold_percent = None
    if cvparam in med_curve.columns:
        nearest = (med_curve[cvparam] - cvthresh).abs().argsort()[:1]
        if len(nearest):
            threshold_percent = float(med_curve.iloc[nearest, 0].iloc[0])

    return {
        'plot': 'cvplot',
        'x_label': 'CV',
        'y_label': 'Percentage of Features',
        'x_range': [0, float(result.modelstdev)],
        'y_range': [0, 100],
        'series': [
            {'name': 'Median CV', 'colour': '#0000ff',
             'x': [float(v) for v in med_curve['median CV']],
             'y': [float(v) for v in med_curve.iloc[:, 0]]},
            {'name': 'Mean CV', 'colour': '#ff0000',
             'x': [float(v) for v in mean_curve['average CV']],
             # The desktop pairs the mean-CV x values with the *median* curve's
             # cumulative percentages; both orderings produce the same 0-100
             # ramp of identical length, so the curve is the same either way.
             'y': [float(v) for v in med_curve.iloc[:, 0]]},
        ],
        'threshold': {'cv': cvthresh, 'percent': threshold_percent, 'param': cvparam},
        'scores': {
            'reproducibility': float(100 * result.rep),
            'skewness': float(100 * result.sumskew),
            'multimodality': None if result.missing is None else float(100 * result.missing),
            'overall': float(result.qualscore),
        },
        'model_stdev': float(result.modelstdev),
        'missing_peaks': _missing_peaks(header),
        'histogram': _median_histogram(iondict, float(result.modelstdev)),
    }


def _missing_peaks(header):
    """Where missing injections put a sample's CV, for the usual number of
    injections per sample: one line per number missing."""
    counts = header.groupby('Sample')['Injection'].nunique()
    if counts.empty:
        return []
    n = int(counts.mode().iloc[0])
    return [{'missing': k, 'cv': round(qualityscore.missing_cv(n, k), 4)} for k in range(1, n)]


def _median_histogram(iondict, upper):
    """Median CV counts in bins, split into features whose median comes from
    samples with missing injections and the rest."""
    frame = iondict[iondict['average CV'].notna() & iondict['median CV'].notna()]
    column = qualityscore.MISSING_COLUMN
    if column in frame.columns:
        # As in the score: only the features measured.
        frame = frame[frame[column].notna()]
    median = frame['median CV'].to_numpy(dtype=float)
    top = max(upper, float(median.max()) if len(median) else upper)
    edges = np.linspace(0, top * 1.0001, int(np.ceil(top / 0.025)) + 1)
    if column in frame.columns:
        flagged = (frame[column] > 0.5).to_numpy()
    else:
        flagged = np.zeros(len(frame), dtype=bool)
    complete, _ = np.histogram(median[~flagged], bins=edges)
    missing, _ = np.histogram(median[flagged], bins=edges)
    return {'edges': [round(float(v), 4) for v in edges],
            'complete': complete.tolist(), 'missing': missing.tolist(),
            'measured': column in frame.columns}


# Filter classes in the desktop's treemap order, with its colours. The order
# matters: each entry's count is "features lost at this step", computed
# against the running total left by the previous steps.
# The two beta filters' classes, here and in the feature-quality scatter.
# Chosen to stay apart from the desktop's five under colour-blind vision
# (worst pair, OKLab dE x100: magenta/blue 8.1, brown/red 11.4).
MASS_DEFECT_COLOUR = '#c800c8'
ADDUCT_COLOUR = '#6e3b00'

TREEMAP_STEPS = (
    ('relfil', 'Mispicked', '#0000ff'),
    ('blnkfltr', 'Blank', '#00aaaa'),
    ('CVfil', 'Nonreproducible', '#ff0000'),
    ('decon', 'Insource', '#00aa00'),
)


def treemap(results, options=None):
    """How many features each enabled filter removed."""
    params = results.params()
    meta = results.meta()
    iondict = results.iondict(copy=False)

    counts, colours = {}, []
    current = len(iondict.index)
    filter_counts = meta.get('filter_counts', {})

    # The mass defect filter runs first and drops what it removes before any
    # other filter sees it, so its count is its own and needs no running total.
    if params.get('mdfil'):
        counts['Mass defect'] = int(filter_counts.get('massdefect', 0))
        colours.append(MASS_DEFECT_COLOUR)
    if params.get('relfil') and 'pass_relfil' in iondict:
        remaining = int(iondict['pass_relfil'].fillna(False).astype(bool).sum())
        counts['Mispicked'] = current - remaining
        current = remaining
        colours.append('#0000ff')
    if params.get('blnkfltr') and 'pass_blnkfil' in iondict:
        remaining = int(iondict['pass_blnkfil'].fillna(False).astype(bool).sum())
        counts['Blank'] = current - remaining
        current = remaining
        colours.append('#00aaaa')
    if params.get('CVfil'):
        counts['Nonreproducible'] = int(meta.get('filter_counts', {}).get('cv', 0))
        current -= counts['Nonreproducible']
        colours.append('#ff0000')
    if params.get('decon'):
        counts['Insource'] = int(meta.get('filter_counts', {}).get('insource', 0))
        colours.append('#00aa00')
    if params.get('adductgrp'):
        counts['Adducts'] = int(filter_counts.get('adduct', 0))
        colours.append(ADDUCT_COLOUR)

    # One row of the filtered table per surviving feature; counted off the
    # cached id list rather than by parsing the table under yet another
    # header shape.
    counts['High Quality'] = len(results.filtered_ids())
    colours.append('#000000')

    total = sum(counts.values()) or 1
    return {
        'plot': 'treemap',
        'items': [
            {'label': label, 'value': int(value), 'colour': colour,
             'percent': round(100 * value / total, 1)}
            for (label, value), colour in zip(counts.items(), colours)
        ],
        'total': int(total),
    }


def upset(results, options=None):
    """Feature counts per combination of biological groups.

    Reproduces ``plot_upset``'s derivation: apply every enabled filter to
    ``iondict``, then count the features per combination of biological
    groups. A feature's groups are read off its ``groups`` value with the
    run's own names (``RunResults.group_splitter``), so a name with a space
    in it, or one that starts another, is not mistaken for something else.
    Each combination carries its features' ids, for selecting them.
    """
    params = results.params()
    iondict = results.iondict()
    for flag, column in (('relfil', 'pass_relfil'), ('decon', 'pass_insource'),
                         ('blnkfltr', 'pass_blnkfil'), ('CVfil', 'pass_cvfil'),
                         ('mdfil', 'pass_mdfil'), ('adductgrp', 'pass_adduct')):
        if params.get(flag) and column in iondict:
            iondict = iondict[iondict[column].fillna(False).astype(bool)]

    biolgroups = [str(group) for group in results.biolgroups()]
    order = {group: index for index, group in enumerate(biolgroups)}
    split = results.group_splitter()
    members_of = {}
    for compound, value in zip(iondict['Compound'].astype(str).tolist(),
                               iondict['groups'].tolist()):
        members = tuple(sorted({name for name in split(value) if name in order},
                               key=order.get))
        members_of.setdefault(members, []).append(compound)

    rows = [{'groups': list(members), 'size': len(ids), 'ids': ids}
            for members, ids in members_of.items()]

    # Largest intersections first -- the conventional UpSet ordering, and the
    # only sort that stays readable once there are more than a handful.
    rows.sort(key=lambda row: (-row['size'], len(row['groups'])))
    totals = {group: 0 for group in biolgroups}
    for row in rows:
        for group in row['groups']:
            totals[group] += row['size']

    grand_total = sum(row['size'] for row in rows) or 1
    for row in rows:
        row['percent'] = round(100 * row['size'] / grand_total, 1)

    return {
        'plot': 'upset',
        'categories': biolgroups,
        'totals': totals,
        'intersections': rows,
        'total': int(grand_total),
    }


def summary(results, options=None):
    """The Summary tab: run-level counts, filter yields and quality scores."""
    params = results.params()
    meta = results.meta()
    iondict = results.iondict(copy=False)
    header = results.raw_header()

    total_features = int(len(iondict.index))
    surviving = len(results.filtered_ids())
    filter_counts = meta.get('filter_counts', {})

    def yield_row(label, count):
        return {
            'label': label,
            'count': int(count),
            'total': total_features,
            'percent': round(100 * count / total_features, 2) if total_features else 0.0,
        }

    filters = []
    if params.get('mdfil'):
        filters.append(yield_row('Failing mass defect filtering (beta)',
                                 filter_counts.get('massdefect', 0)))
    if params.get('relfil'):
        beta = params.get('relfil_mode') == 'beta'
        filters.append(yield_row('Failing isotope filtering (beta)' if beta
                                 else 'Failing peak correction filtering',
                                 filter_counts.get('relfil', 0)))
    if params.get('blnkfltr'):
        filters.append(yield_row('Failing blank filtering',
                                 len(meta.get('blank_ions', []))))
    if params.get('decon'):
        filters.append(yield_row('Failing in-source/deconvolution filtering',
                                 filter_counts.get('insource', 0)))
    if params.get('adductgrp'):
        filters.append(yield_row('Removed by adduct filtering (beta)',
                                 filter_counts.get('adduct', 0)))
    if params.get('CVfil'):
        filters.append(yield_row('Failing CV filtering', filter_counts.get('cv', 0)))
    filters.append(yield_row('Failing any filter', total_features - surviving))
    filters.append(yield_row('Passing all filters', surviving))

    scores = None
    if params.get('CVfil'):
        try:
            scores = cvplot(results)['scores']
        except Exception:  # noqa: BLE001 - the summary must render regardless
            scores = None

    return {
        'plot': 'summary',
        'counts': {
            'features_total': total_features,
            'features_passing': surviving,
            'injections': int(header['Injection'].nunique()),
            'samples': int(header['Sample'].nunique()),
            'biological_groups': int(header['Biolgroup'].nunique()),
        },
        'filters': filters,
        'scores': scores,
        'groups': results.biolgroups(),
        'blank_group': results.blank_group(),
        'stats_groups': params.get('statstgrps') or [],
        'feature_sets': [
            {'name': entry['name'], 'colour': entry['colour'],
             'count': int(len(rows))}
            for entry, rows in results.feature_sets()
        ],
        'analysisinfo': results.analysisinfo(),
    }


def group_averages(results, options=None):
    """Long-format group averages, for the Summary tab's per-group table."""
    frame = results.groupaverages()
    numeric = frame.select_dtypes(include=[np.number])
    return {
        'plot': 'groupaverages',
        'columns': [str(c) for c in frame.columns],
        'rows': int(len(frame)),
        'describe': {
            str(column): {
                stat: (None if not np.isfinite(value) else float(value))
                for stat, value in pd.Series(numeric[column]).describe().items()
            }
            for column in numeric.columns
        },
    }
