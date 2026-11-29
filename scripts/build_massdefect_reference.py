#!/usr/bin/env python3
"""Build the mass defect plot's reference regions: where natural products of
each class fall in m/z and mass defect.

    python scripts/build_massdefect_reference.py --coconut coconut_csv-11-2026.csv

Compounds are those of the compiled compound database (scripts/
build_compound_db.py), classed by COCONUT's NPClassifier pathway, with
nucleosides and nucleotides (NPClassifier's purine and pyrimidine classes and
ClassyFire's nucleoside superclass) as a class of their own. For each class
and ion mode, the [M+H]+ or [M-H]- m/z and mass defect of its compounds are
smoothed into a density, and the smallest regions holding 50, 80 and 95% of
the class are written as polygons to server/data/massdefect_reference.json,
which ships with the code.
"""

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / 'server'))

PROTON = 1.007276
MODES = {'pos': ('[M+H]+', PROTON), 'neg': ('[M-H]-', -PROTON)}
LEVELS = (0.5, 0.8, 0.95)

# m/z 0-2000 in 2 Da steps, mass defect in 0.005 steps, smoothed over about
# 16 Da and 0.015.
MZ_MAX, MZ_STEP, MD_STEP = 2000.0, 2.0, 0.005
SIGMA = (8.0, 3.0)

CLASSES = (
    ('Fatty acids', '#e08a00'),
    ('Polyketides', '#7d4fb3'),
    ('Shikimates and Phenylpropanoids', '#1f9e57'),
    ('Terpenoids', '#d9452b'),
    ('Alkaloids', '#2f6fd0'),
    ('Amino acids and Peptides', '#7a4a1e'),
    ('Carbohydrates', '#d14fa6'),
    ('Nucleosides', '#8f9a00'),
)
NUCLEIC_NPC = ('Purine nucleos(t)ides', 'Pyrimidine nucleos(t)ides')
NUCLEIC_CLASSYFIRE = 'Nucleosides, nucleotides, and analogues'

# Polygons are simplified to about this many units of the plot's span
# (2000 m/z, 1 mass defect), and rings smaller than this area are dropped.
TOLERANCE = 0.0012
MIN_AREA = 4e-5


def classify(compounds_dir, coconut_csv):
    """Each compound's mass and class (or None), in database order."""
    mass = np.load(Path(compounds_dir) / 'mass.npy', mmap_mode='r')
    with sqlite3.connect(Path(compounds_dir) / 'meta.sqlite') as connection:
        meta = pd.read_sql('select id, coconut_id, inchikey from compounds order by id', connection)
    offset = int(meta['id'].min())
    meta['mass'] = np.asarray(mass)[meta['id'].to_numpy() - offset]
    meta['cid'] = (meta['coconut_id'].fillna('').str.split(r'[|;, ]').str[0]
                   .str.split('.').str[0])
    meta['ik14'] = meta['inchikey'].fillna('').str.split('-').str[0]

    fields = ['np_classifier_pathway', 'np_classifier_class', 'chemical_super_class']
    coconut = pd.read_csv(coconut_csv, dtype=str,
                          usecols=['identifier', 'standard_inchi_key'] + fields)
    coconut['cid'] = coconut['identifier'].str.split('.').str[0]
    coconut['ik14'] = coconut['standard_inchi_key'].str.split('-').str[0]

    # By COCONUT id, then by structure for compounds without one.
    joined = meta.join(coconut.drop_duplicates('cid').set_index('cid')[fields], on='cid')
    missing = joined['np_classifier_pathway'].isna()
    by_structure = (coconut.dropna(subset=['np_classifier_pathway'])
                    .drop_duplicates('ik14').set_index('ik14')[fields])
    fill = joined.loc[missing, ['ik14']].join(by_structure, on='ik14')
    for field in fields:
        joined.loc[missing, field] = fill[field]

    nucleic = (joined['np_classifier_class'].isin(NUCLEIC_NPC)
               | (joined['chemical_super_class'] == NUCLEIC_CLASSYFIRE))
    joined['class'] = joined['np_classifier_pathway'].where(~nucleic, 'Nucleosides')
    return joined[['mass', 'class']]


def enclosed(mz, md):
    """For each grid cell, the share of the class in cells at least as dense:
    0 at the densest cell, 1 outside everything."""
    from scipy.ndimage import gaussian_filter
    mz_edges = np.arange(0, MZ_MAX + MZ_STEP, MZ_STEP)
    md_edges = np.arange(0, 1 + MD_STEP / 2, MD_STEP)
    counts, _, _ = np.histogram2d(mz, md, bins=[mz_edges, md_edges])
    # Mass defect wraps: 0.99 sits next to 0.00.
    density = gaussian_filter(counts, sigma=SIGMA, mode=('constant', 'wrap')).ravel()
    order = np.argsort(density)[::-1]
    share = np.cumsum(density[order])
    share /= share[-1]
    out = np.empty_like(density)
    out[order] = share
    return out.reshape(counts.shape), mz_edges, md_edges


def simplify(ring, tolerance):
    """Ramer-Douglas-Peucker on a closed ring, in plot-span units."""
    points = ring / np.array([MZ_MAX, 1.0])
    keep = np.zeros(len(points), dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        if last - first < 2:
            continue
        start, end = points[first], points[last]
        segment = end - start
        length = np.hypot(*segment)
        inner = points[first + 1:last] - start
        if length == 0:
            distance = np.hypot(inner[:, 0], inner[:, 1])
        else:
            distance = np.abs(segment[0] * inner[:, 1] - segment[1] * inner[:, 0]) / length
        index = int(np.argmax(distance))
        if distance[index] > tolerance:
            middle = first + 1 + index
            keep[middle] = True
            stack += [(first, middle), (middle, last)]
    return ring[keep]


def area(ring):
    """Absolute area of a ring, in plot-span units."""
    x, y = ring[:, 0] / MZ_MAX, ring[:, 1]
    return abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1))) / 2


def regions(share, mz_edges, md_edges):
    """An SVG path per level: the rings of the region holding that share."""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    mz_mid = (mz_edges[:-1] + mz_edges[1:]) / 2
    md_mid = (md_edges[:-1] + md_edges[1:]) / 2
    figure, axes = plt.subplots()
    paths = []
    for level in LEVELS:
        contours = axes.contourf(mz_mid, md_mid, share.T, levels=[0, level])
        rings = []
        for path in contours.get_paths():
            for ring in path.to_polygons():
                if len(ring) < 4 or area(ring) < MIN_AREA:
                    continue
                ring = simplify(ring, TOLERANCE)
                if len(ring) >= 4:
                    rings.append('M' + 'L'.join(f'{x:.1f},{y:.4f}' for x, y in ring) + 'Z')
        paths.append(''.join(rings))
    plt.close(figure)
    return paths


def build(compounds_dir, coconut_csv, out_path):
    started = time.time()
    data = classify(compounds_dir, coconut_csv)
    print(f'classed {data["class"].notna().sum():,} of {len(data):,} compounds '
          f'({time.time() - started:.0f} s)')
    manifest = json.loads((Path(compounds_dir) / 'compounds.json').read_text())
    classes = []
    for name, colour in CLASSES:
        members = data[data['class'] == name]
        entry = {'name': name, 'colour': colour, 'count': int(len(members)), 'regions': {}}
        for mode, (_, shift) in MODES.items():
            mz = members['mass'].to_numpy(dtype=float) + shift
            mz = mz[(mz > 0) & (mz < MZ_MAX)]
            entry['regions'][mode] = regions(*enclosed(mz, mz - np.floor(mz)))
        classes.append(entry)
        print(f'  {name}: {len(members):,} compounds')
    reference = {
        'format': 1,
        'built': time.strftime('%Y-%m-%d'),
        'compounds': manifest.get('id'),
        'coconut': Path(coconut_csv).name,
        'levels': list(LEVELS),
        'modes': {mode: label for mode, (label, _) in MODES.items()},
        'classes': classes,
    }
    Path(out_path).write_text(json.dumps(reference, separators=(',', ':')))
    print(f'wrote {out_path} ({Path(out_path).stat().st_size / 1024:.0f} KB, '
          f'{time.time() - started:.0f} s)')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--coconut', required=True, help='COCONUT full CSV export')
    parser.add_argument('--compounds', help='compiled compound database (default: MPACT_COMPOUNDS_DIR)')
    parser.add_argument('--out', help='default: server/data/massdefect_reference.json')
    args = parser.parse_args(argv)
    from app import config
    build(args.compounds or config.COMPOUNDS_DIR, args.coconut,
          args.out or config.MASSDEFECT_REFERENCE_PATH)


if __name__ == '__main__':
    main()
