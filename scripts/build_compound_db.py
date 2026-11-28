#!/usr/bin/env python3
"""Compile the MS1 compound database: NPAtlas, the supplemental table and
COCONUT, merged by structure, with referenced organisms.

    python scripts/build_compound_db.py --coconut coconut_csv-11-2026.csv \\
        --taxa taxa_clean.pkl

NPAtlas (``npatlas.tsv``, from scripts/fetch_reference_data.py), the
supplemental table, the genus lineages and the siderophore keys are read from
the reference directory unless given. COCONUT is the full CSV export from
https://coconut.naturalproducts.net/download; its own organism lists are not
used. ``--taxa`` is a table of referenced organism records by InChIKey
skeleton (columns ik14, organism, source, keep, group, phylum, class, order,
family, genus; a .pkl or .tsv), of which the kept LOTUS and MIBiG rows are
used. Every input but one compound source is optional.

Writes ``<MPACT_COMPOUNDS_DIR>`` (default ``server/data/compounds``;
``/reference/compounds`` in Docker), replacing a previous build. Working out
the hit filters' chemistry for every structure is most of the time; it uses
all but one CPU. Build where there are a few GB of memory to spare and copy
the directory across: the server reads it memory-mapped.
"""

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / 'server'))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--coconut', help='COCONUT full CSV export')
    parser.add_argument('--taxa', help='referenced organism records by structure (.pkl or .tsv)')
    parser.add_argument('--npatlas', help='npatlas.tsv (default: the reference directory)')
    parser.add_argument('--supplemental', help='default: server/data/npatlas_supplemental.tsv')
    parser.add_argument('--lineage', help='default: server/data/npatlas_taxonomy.tsv')
    parser.add_argument('--siderite', help='default: server/data/siderite_inchikeys.txt')
    parser.add_argument('--no-npatlas', action='store_true', help='leave NPAtlas out')
    parser.add_argument('--workers', type=int, help='processes for the chemistry')
    parser.add_argument('--out', help='output directory (default: MPACT_COMPOUNDS_DIR)')
    args = parser.parse_args(argv)

    from app import compounds, config

    def default(given, path):
        if given:
            return given
        return str(path) if Path(path).exists() else None

    try:
        compounds.build(
            Path(args.out) if args.out else Path(config.COMPOUNDS_DIR),
            npatlas=None if args.no_npatlas else default(args.npatlas, config.NPATLAS_PATH),
            supplemental=default(args.supplemental, config.NPATLAS_SUPPLEMENTAL_PATH),
            coconut=args.coconut, taxa=args.taxa,
            lineage=default(args.lineage, config.TAXONOMY_PATH),
            siderite=default(args.siderite, config.SIDERITE_KEYS_PATH),
            workers=args.workers)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
