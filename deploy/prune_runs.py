#!/usr/bin/env python3
"""Delete the oldest analysis runs until the data disk has enough free space.

Runs on the host (not in the container) from a nightly systemd timer; see
deploy/systemd/. The rule itself is server/app/prune.py, shared with the
Admin page's Free space button; this file only finds the data volume and
prints what happened.

    prune_runs.py [--data DIR] [--min-free-gb 10] [--dry-run]
"""

import argparse
import importlib.util
import subprocess
import sys
from pathlib import Path

PRUNE = Path(__file__).resolve().parents[1] / 'server' / 'app' / 'prune.py'


def load_prune():
    spec = importlib.util.spec_from_file_location('mpact_prune', PRUNE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def volume_path(name):
    out = subprocess.run(['docker', 'volume', 'inspect', '-f', '{{.Mountpoint}}', name],
                         check=True, capture_output=True, text=True)
    return Path(out.stdout.strip())


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--data', type=Path,
                        help='MPACT data directory (default: the deploy_mpact-data volume)')
    parser.add_argument('--min-free-gb', type=float, default=10.0)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()

    prune = load_prune()
    data = args.data or volume_path('deploy_mpact-data')
    prune.prune(data, args.min_free_gb, dry_run=args.dry_run, log=print)
    return 0


if __name__ == '__main__':
    sys.exit(main())
