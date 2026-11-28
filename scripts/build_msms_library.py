#!/usr/bin/env python3
"""Compile an MSP file into an MS/MS reference library for the search.

    python scripts/build_msms_library.py public_pos_natural.msp --name public_pos \\
        --label "Public natural products"
    python scripts/build_msms_library.py internal_pos_natural.msp --name internal_pos \\
        --label "CMS internal (NIST23)" --access cms

Each library is a directory, ``<MPACT_MSMS_DIR>/<name>`` (default
``server/data/msms/<name>``; ``/reference/msms`` in Docker). Building one with
an existing name replaces it. The ion mode is read from the file's IONMODE
lines (``--mode`` sets it), and only spectra of that mode are kept.

``--access public`` (the default) makes a library searchable by everyone;
``--access cms`` by CMS members only. A run is searched against every library
of its ion mode that the person may use.

Peaks under 1% of the base peak are dropped, the 50 most intense kept, and
spectra left with fewer than 3 peaks skipped. Build on a machine with memory
to spare: a file of 600,000 spectra takes a few GB while it is compiled. The
server then reads the result memory-mapped and needs little.
"""

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / 'server'))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('msp')
    parser.add_argument('--name', help='library directory name (default: the file name)')
    parser.add_argument('--label', help='name shown to users (default: --name)')
    parser.add_argument('--access', choices=('public', 'cms'), default='public',
                        help='who may search it (default: public)')
    parser.add_argument('--mode', choices=('pos', 'neg'),
                        help="ion mode to keep (default: the file's IONMODE)")
    parser.add_argument('--out', help='libraries directory (default: MPACT_MSMS_DIR)')
    args = parser.parse_args(argv)

    from app import config, msmslib
    out = Path(args.out) if args.out else Path(config.MSMS_DIR)
    name = args.name or Path(args.msp).stem
    try:
        msmslib.build(args.msp, out, name, label=args.label, access=args.access,
                      mode=args.mode)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
