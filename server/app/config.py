"""Server configuration, all overridable by environment variable.

Every setting is a module-level name that the rest of the app reads at call
time (``config.DATA_ROOT``, never ``from config import DATA_ROOT``). That
indirection is what makes :func:`reload` able to change the running
configuration -- see its docstring for why that is needed.
"""

import os
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = SERVER_ROOT.parent

# Session cookie name -- not environment-derived, so it lives outside reload().
SESSION_COOKIE = 'mpact_session'


def _path(env, default):
    return Path(os.environ.get(env, default)).expanduser().resolve()


def _int(env, default):
    try:
        return int(os.environ.get(env, default))
    except (TypeError, ValueError):
        return default


def _bool(env, default=False):
    raw = os.environ.get(env)
    if raw is None:
        return default
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


def _resolve():
    """Read every setting from the current environment."""
    # Where sessions, uploads and run outputs live. One directory per session,
    # so a deployment can wipe a session by removing a single subtree.
    data_root = _path('MPACT_DATA_ROOT', SERVER_ROOT / 'var')
    reference_dir = _path('MPACT_REFERENCE_DIR', SERVER_ROOT / 'data')

    return {
        'DATA_ROOT': data_root,
        'SESSIONS_DIR': data_root / 'sessions',

        # The static front end.
        'WEB_ROOT': _path('MPACT_WEB_ROOT', REPO_ROOT / 'web'),

        # Reference data: the inputs of the compound database below.
        # npatlas.tsv is ~33MB and is fetched by
        # scripts/fetch_reference_data.py rather than committed.
        'REFERENCE_DIR': reference_dir,
        'NPATLAS_PATH': Path(os.environ.get('MPACT_NPATLAS_PATH',
                                            reference_dir / 'npatlas.tsv')),
        # Compounds NPAtlas lacks (SIDERITE siderophores, the lab's own
        # compound list), in NPAtlas's columns. Ships with the code.
        'NPATLAS_SUPPLEMENTAL_PATH': _path('MPACT_NPATLAS_SUPPLEMENTAL_PATH',
                                           SERVER_ROOT / 'data' / 'npatlas_supplemental.tsv'),
        # Built by scripts/build_hit_annotations.py.
        'TAXONOMY_PATH': _path('MPACT_TAXONOMY_PATH',
                               SERVER_ROOT / 'data' / 'npatlas_taxonomy.tsv'),
        'SIDERITE_KEYS_PATH': _path('MPACT_SIDERITE_KEYS_PATH',
                                    SERVER_ROOT / 'data' / 'siderite_inchikeys.txt'),
        # Where each compound class falls on the mass defect plot, per ion
        # mode (scripts/build_massdefect_reference.py). Ships with the code.
        'MASSDEFECT_REFERENCE_PATH': _path('MPACT_MASSDEFECT_REFERENCE_PATH',
                                           SERVER_ROOT / 'data' / 'massdefect_reference.json'),
        # The MS1 compound database: NPAtlas, the supplemental table and
        # COCONUT merged, with referenced organisms and the hit filters'
        # chemistry (scripts/build_compound_db.py; see compounds.py). The
        # search reads only this.
        'COMPOUNDS_DIR': _path('MPACT_COMPOUNDS_DIR', reference_dir / 'compounds'),
        # Compiled MS/MS reference libraries (scripts/build_msms_library.py),
        # one directory each. A run is searched against the libraries of its
        # ion mode that the viewer may use; see msmslib.py.
        'MSMS_DIR': _path('MPACT_MSMS_DIR', reference_dir / 'msms'),
        # Parse the atlas's structures at startup so substructure search is warm.
        'PREWARM': _bool('MPACT_PREWARM', True),

        # The demo dataset ships *inside* the deployment, so it is resolved
        # separately from REFERENCE_DIR -- which in Docker is a mounted
        # volume that the image's own files are not part of.
        'DEMO_DIR': _path('MPACT_DEMO_DIR', SERVER_ROOT / 'data' / 'demo'),

        # Upload limits. A peak table with thousands of features across
        # hundreds of injections is genuinely large, so the default ceiling is
        # generous; lower it for a shared deployment.
        'MAX_UPLOAD_BYTES': _int('MPACT_MAX_UPLOAD_BYTES', 512 * 1024 * 1024),
        'UPLOAD_CHUNK_BYTES': 1024 * 1024,

        # Analysis jobs run in their own OS process (see jobs.py). This caps
        # how many run at once across all sessions.
        'MAX_CONCURRENT_JOBS': _int('MPACT_MAX_CONCURRENT_JOBS', 2),
        'JOB_TIMEOUT_SECONDS': _int('MPACT_JOB_TIMEOUT_SECONDS', 3600),

        # Plot payload guards: scatter plots stream every surviving feature to
        # the browser, which is fine for tens of thousands of points but not
        # millions.
        'MAX_SCATTER_POINTS': _int('MPACT_MAX_SCATTER_POINTS', 200_000),
        'MAX_HEATMAP_CELLS': _int('MPACT_MAX_HEATMAP_CELLS', 2_000_000),
        # Rows drawn in the heatmap; beyond it neighbouring features (in the
        # clustered order) are averaged for display. See plotdata/heatmap.py.
        'MAX_HEATMAP_ROWS': _int('MPACT_MAX_HEATMAP_ROWS', 1500),

        # In-memory caches (results.py, routers/results.py). The table
        # cache holds parsed output CSVs; the plot cache holds finished plot
        # payloads as JSON, so reopening a tab or reloading the page does not
        # redo the clustering or the ordination behind it.
        'CSV_CACHE_BYTES': _int('MPACT_CSV_CACHE_MB', 256) * 1024 * 1024,
        'PLOT_CACHE_BYTES': _int('MPACT_PLOT_CACHE_MB', 64) * 1024 * 1024,
        # Parsed fragment databases kept in memory, one per recently viewed run.
        'FRAGDB_CACHE_ENTRIES': _int('MPACT_FRAGDB_CACHE_ENTRIES', 6),

        # SECURE should be on behind HTTPS.
        'SESSION_COOKIE_SECURE': _bool('MPACT_SESSION_COOKIE_SECURE', False),
        'SESSION_MAX_AGE_SECONDS': _int('MPACT_SESSION_MAX_AGE_SECONDS',
                                        60 * 60 * 24 * 30),

        # Bootstrap (PvClust) dendrograms are expensive; nboot matches the
        # desktop's hardcoded 1000. parallel=False because the server already
        # isolates each request -- see plotdata/dendrogram.py.
        'PVCLUST_NBOOT': _int('MPACT_PVCLUST_NBOOT', 1000),

        # --- authentication (see auth.py) --------------------------------
        # 'none' is right for localhost and for the tests; anything with a
        # public address wants 'code' (one shared access code) or 'users'
        # (named accounts, each with their own workspace).
        'AUTH_MODE': os.environ.get('MPACT_AUTH', 'none').strip().lower(),
        'ACCESS_CODE': os.environ.get('MPACT_ACCESS_CODE', ''),
        'USERS_FILE': _path('MPACT_USERS_FILE', data_root / 'users.txt'),
        'AUTH_MAX_AGE_SECONDS': _int('MPACT_AUTH_MAX_AGE_SECONDS',
                                     60 * 60 * 24 * 14),
        # Set this only when a reverse proxy you control (Caddy, nginx) is the
        # single way in. It makes the sign-in throttle read X-Forwarded-For,
        # which is a client-supplied header and a lie whenever the app is
        # reachable directly.
        'TRUST_PROXY': _bool('MPACT_TRUST_PROXY', False),
        # Without email accounts there are no roles, and everyone is
        # 'internal'. 'cms' gives everyone the CMS members' internal MS/MS
        # libraries instead: only for a private machine of the group's own.
        'ROLE_WITHOUT_ACCOUNTS': os.environ.get('MPACT_ROLE_WITHOUT_ACCOUNTS',
                                                'internal').strip().lower(),

        # --- email accounts (MPACT_AUTH=email; see accounts.py) ----------
        # Addresses at these domains (and their subdomains) are internal.
        'INTERNAL_DOMAINS': os.environ.get('MPACT_INTERNAL_DOMAINS', 'smith.edu'),
        # Who sees the Admin page. Comma-separated addresses.
        'ADMIN_EMAILS': os.environ.get('MPACT_ADMIN_EMAILS', ''),
        # 'open': anyone may sign up. 'approval': an outside address waits
        # until an administrator approves it.
        'SIGNUP': os.environ.get('MPACT_SIGNUP', 'open').strip().lower(),
        # Quotas. 0 means none. Internal accounts have none by default.
        'EXTERNAL_MAX_RUNS': _int('MPACT_EXTERNAL_MAX_RUNS', 10),
        'EXTERNAL_MAX_STORAGE_MB': _int('MPACT_EXTERNAL_MAX_STORAGE_MB', 1024),
        'INTERNAL_MAX_RUNS': _int('MPACT_INTERNAL_MAX_RUNS', 0),
        'INTERNAL_MAX_STORAGE_MB': _int('MPACT_INTERNAL_MAX_STORAGE_MB', 0),
        # The site's address, for links in emails (e.g. https://mpactms.org).
        'SITE_URL': os.environ.get('MPACT_SITE_URL', '').rstrip('/'),

        # Outgoing mail (mailer.py): any account that allows SMTP sign-in.
        'SMTP_HOST': os.environ.get('MPACT_SMTP_HOST', ''),
        'SMTP_PORT': _int('MPACT_SMTP_PORT', 587),
        'SMTP_SECURITY': os.environ.get('MPACT_SMTP_SECURITY', 'starttls'),
        'SMTP_USER': os.environ.get('MPACT_SMTP_USER', ''),
        'SMTP_PASSWORD': os.environ.get('MPACT_SMTP_PASSWORD', ''),
        'MAIL_FROM': os.environ.get('MPACT_MAIL_FROM', ''),
        'MAIL_REPLY_TO': os.environ.get('MPACT_MAIL_REPLY_TO', ''),
        # Development only: with no SMTP server, write mail to this file.
        'MAIL_OUTBOX': os.environ.get('MPACT_MAIL_OUTBOX', ''),

        'DEV_MODE': _bool('MPACT_DEV', False),
    }


def reload():
    """Re-resolve every environment-derived setting.

    A spawned analysis process imports this module while it still holds the
    *inherited* environment, and only afterwards applies the settings the
    parent handed it. Without a re-resolve at that point, parent and child
    could disagree about where the data root is, and the child would look for
    the run in the wrong place -- which is precisely how a run fails with
    "run request missing".

    Tests use it for the same reason: to point a fresh data root at an
    already-imported app, so module import order can't leak configuration
    from one test module into another.
    """
    globals().update(_resolve())


reload()
