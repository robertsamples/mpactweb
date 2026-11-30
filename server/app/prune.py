"""Free disk space by deleting the oldest analysis runs.

Used by the Admin page's Free space button and by the nightly host timer
(deploy/prune_runs.py, which loads this file directly). Standard library
only, so the host can run it without the app's dependencies.

Runs go oldest first, whole directories, the same way the Runs dialog
deletes them, until free space reaches the target. Uploaded files and
accounts are never touched. Queued or running jobs are skipped unless their
status has not changed for longer than any job can run.
"""

import json
import os
import shutil
import time
from pathlib import Path

GB = 1024 ** 3
# A queued/running status untouched for this long belongs to a job that died
# with an earlier server (jobs time out after an hour).
STALE_SECONDS = 3 * 3600


def started_at(run_dir):
    """When the run was started: status.json's started_at, else the oldest
    of the run's own files."""
    try:
        status = json.loads((run_dir / 'status.json').read_text())
        if status.get('started_at'):
            return float(status['started_at'])
    except (OSError, ValueError):
        pass
    for name in ('request.json', 'status.json'):
        try:
            return (run_dir / name).stat().st_mtime
        except OSError:
            continue
    return run_dir.stat().st_mtime


def is_live(run_dir, now=None):
    now = time.time() if now is None else now
    try:
        status = json.loads((run_dir / 'status.json').read_text())
        mtime = (run_dir / 'status.json').stat().st_mtime
    except (OSError, ValueError):
        return False
    return status.get('state') in ('queued', 'running') and now - mtime < STALE_SECONDS


def dir_size(path):
    total = 0
    for root, _, names in os.walk(path):
        for name in names:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                continue
    return total


def _label(run_dir):
    try:
        request = json.loads((run_dir / 'request.json').read_text())
    except (OSError, ValueError):
        return None
    return request.get('label') or (request.get('inputs') or {}).get('peaktable_name')


def prune(data, min_free_gb, dry_run=False, live=None, log=None):
    """Delete (or, with ``dry_run``, list) the oldest runs under ``data``
    until it has ``min_free_gb`` free.

    ``live(run_dir)`` adds to the built-in test for runs that must be kept.
    Returns ``{free, target, total, runs, skipped}``: free space afterwards
    (estimated for a dry run) and one entry per run deleted.
    """
    data = Path(data)
    target = min_free_gb * GB
    disk = shutil.disk_usage(data)
    free = disk.free
    result = {'free_before': free, 'free': free, 'target': target, 'total': disk.total,
              'runs': [], 'skipped': []}
    if log:
        log(f'free space {free / GB:.1f} GB, target {min_free_gb:g} GB')
    if free >= target:
        return result

    now = time.time()
    runs = sorted((p for p in (data / 'sessions').glob('s_*/runs/r_*') if p.is_dir()),
                  key=started_at)
    for run in runs:
        if free >= target:
            break
        name = f'{run.parent.parent.name}/{run.name}'
        if is_live(run, now) or (live and live(run)):
            result['skipped'].append(name)
            if log:
                log(f'skip {name}: still queued or running')
            continue
        size = dir_size(run)
        entry = {'workspace': run.parent.parent.name, 'run_id': run.name,
                 'label': _label(run), 'started_at': started_at(run), 'bytes': size}
        if log:
            when = time.strftime('%Y-%m-%d %H:%M', time.gmtime(entry['started_at']))
            log(f'{"would delete" if dry_run else "delete"} {name} '
                f'(started {when} UTC, {size / GB:.2f} GB)')
        if dry_run:
            free += size
        else:
            shutil.rmtree(run, ignore_errors=True)
            free = shutil.disk_usage(data).free
        result['runs'].append(entry)

    result['free'] = free
    if log:
        log(f'{len(result["runs"])} run(s) {"would be " if dry_run else ""}deleted; '
            f'free space {free / GB:.1f} GB')
        if free < target:
            log('warning: still below target after removing every run that could be removed')
    return result
