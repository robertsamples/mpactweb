---
description: "Installing MPACT on your own computer or server, with the compound database and MS/MS reference libraries for the database searches."
---

# Installation

MPACT is a Python web server plus a static front end. Run it on your own
computer to keep data local or work offline, or on a shared server for a lab or
a class. Either way it is the same program as [app.mpactms.org](https://app.mpactms.org).

There are two ways to install it: with Docker, or directly with Python.

## With Docker

Docker is the simplest option on any operating system. Install
[Docker Desktop](https://docs.docker.com/get-docker/), then:

```bash
git clone https://github.com/robertsamples/mpactweb.git
cd mpactweb
docker compose up -d --build
```

Open <http://localhost:8000>. Uploads and results are kept in a Docker volume,
so they survive restarts and upgrades.

## With Python

Requires Python 3.12.

```bash
git clone https://github.com/robertsamples/mpactweb.git
cd mpactweb
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r server/requirements.txt
cd server
uvicorn app.main:app
```

Open <http://127.0.0.1:8000>. Data is stored in `server/var/` unless you set
`MPACT_DATA_ROOT`.

## Reference data

The analysis itself needs nothing else. Two optional reference sets enable the
database searches in [Feature Info](../results/feature-info.md#database-searches).
Without them the server still runs and hides the search controls.

**Compound database**, for MS1 matching. Fetch the Natural Products Atlas
(about 33 MB), then compile it, with COCONUT if you have it, into the
database the search reads:

```bash
python scripts/fetch_reference_data.py
python scripts/build_compound_db.py --coconut coconut_csv-11-2026.csv --taxa taxa_clean.pkl
```

COCONUT is the full CSV export from
[coconut.naturalproducts.net](https://coconut.naturalproducts.net/download);
without `--coconut` the database holds NPAtlas and the supplemental table.
`--taxa` adds referenced LOTUS and MIBiG organisms by structure. The database
is written to `server/data/compounds` (`/reference/compounds` in Docker,
`MPACT_COMPOUNDS_DIR` changes it). With COCONUT, building takes a few minutes
and a few GB of memory; build on a workstation and copy the directory across.
The server reads it from disk as needed.

**MS/MS libraries**, for spectral matching. Any MSP file can be compiled into
one, for example the positive- and negative-mode libraries from the
[MS-DIAL website](https://systemsomicslab.github.io/compms/msdial/main.html#MSP):

```bash
python scripts/build_msms_library.py MSMS-Public_experimentspectra-pos-VS19.msp \
    --name public_pos --label "MS-DIAL public"
python scripts/build_msms_library.py MSMS-Public_experimentspectra-neg-VS19.msp \
    --name public_neg --label "MS-DIAL public"
```

Each library is a directory in `server/data/msms` (`/reference/msms` in
Docker; `MPACT_MSMS_DIR` changes it). The ion mode is read from the file, and
building a library again under the same name replaces it. Each run is searched
against every library for its ion mode, taken together; a mode without a
library has no MS/MS search.

A library built with `--access cms` is searched only for
[CMS members](authentication.md#roles). Use it for spectra that may not be
shared outside the group.

The libraries are read from disk as they are needed rather than loaded into
memory, so a server with a few GB of RAM can search over a million spectra.
Compiling them takes more: build on a machine with 2–4 GB to spare and copy
the directories across.

## Working offline

The front end loads Plotly and the JSME structure editor from public CDNs. For
a machine with no internet access, download local copies once:

```bash
python scripts/fetch_web_vendor.py
```

## Upgrading

```bash
git pull
docker compose up -d --build              # Docker
pip install -r server/requirements.txt    # Python, then restart uvicorn
```

## Next steps

- [Configuration](configuration.md) lists every setting.
- Before anyone else can reach your server, set up
  [sign-in](authentication.md). The default is no sign-in at all.
- [Deploying on a server](deployment.md) covers HTTPS and a public hostname.
