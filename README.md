# homelab

Library und CLI fuer Homelab-Analysen mit Dataset-Abstraktion, Storage-Backends und Vault-Integration.

## Schnellstart (lokal)

Voraussetzungen:
- Python 3.11+
- git, curl

Setup:
```sh
bash setup/linux/setup_analysis.sh
```
```sh
bash setup/linux/setup_analysis_package.sh
```
```cmd
cd setup\windows
start-setup.cmd
```
```ps1
cd setup\windows
.\setup_analysis_package.ps1
```

Wann welches Script:
- `setup/linux/setup_analysis.sh` fuer Repo-Setup (homelab-Core oder Analysis-Projekt im Repo).
- `setup/linux/setup_analysis_package.sh` fuer reine Paket-Installation in einem leeren Ordner (ohne Repo/pyproject).
- `setup/windows/start-setup.cmd` startet das Windows-Paket-Setup (ruft `setup_analysis_package.ps1` auf).

Die Setup-Skripte erledigen:
- Git installieren, konfigurieren
- SSH generieren, Gitea konfigurieren
- Poetry finden/optional installieren, venv im Projekt anlegen
- Vault CLI installieren (wenn nihct `HOMELAB_INSTALL_VAULT_CLI=false`)
- `.env` aus `.env.template` erzeugen (wird nie ueberschrieben)
- Dependencies installieren (inkl. pyarrow)
- VSCode settings schreiben und optional auto-venv in `~/.bashrc` eintragen

## Konfiguration

`setup/linux/setup_analysis.sh` legt eine `.env` an. Passe danach nach Bedarf an.
`setup/linux/setup_analysis_package.sh` legt `.env` und `.env.template` an, falls sie fehlen.
`setup/linux/setup_analysis_package.sh` schreibt optional eine pip-Config in die venv (`.venv/pip.conf`), damit Updates mit `python -m pip install --upgrade homelab` ohne weitere Flags funktionieren.
Wichtige Variablen (thematisch gruppiert, siehe `.env.template`):
- Dataset & Storage: `HOMELAB_STORAGE_MODE` (`local-only` | `external-only` | `local-hybrid`), `HOMELAB_STORAGE_BACKEND` (`minio` | `seafile` | `webdav`, Default `minio`), `HOMELAB_DATASET_BACKEND` (`delta` | `binary`, Default `delta`), `HOMELAB_DATASET_MODE` (delta: `overwrite` | `append`, Default `overwrite`; binary: `snapshot`), `HOMELAB_DATASET_CACHE_PATH` (Cache-Root ueberschreiben), `HOMELAB_PROJECT_ROOT` (explizites Projekt-Root fuer `.env`).
- Branch & CI: `HOMELAB_GIT_BRANCH` (manueller Branch-Name), `HOMELAB_CI_SOURCE_BRANCH`/`HOMELAB_CI_BRANCH` (CI-Branch), `HOMELAB_MINIO_BRANCH` (MinIO-Branch-Override fuer Connect-Helper).
- MinIO/S3: `HOMELAB_MINIO_ENDPOINT`, `HOMELAB_MINIO_ACCESS_KEY`, `HOMELAB_MINIO_SECRET_KEY`, `HOMELAB_MINIO_BUCKET`, `HOMELAB_MINIO_SECRET_PATH` (Vault-Secret-Pfad fuer MinIO-Creds).
- Vault: `HOMELAB_VAULT_ENDPOINT`, `HOMELAB_VAULT_TOKEN`, `HOMELAB_VAULT_SECRET_PATH`, `HOMELAB_VAULT_ENABLED`, `HOMELAB_VAULT_ADDR` (CLI-Override), `HOMELAB_VAULT_OIDC_ROLE`, `HOMELAB_VAULT_OIDC_AUTH_MOUNT`, `HOMELAB_VAULT_CLI_CMD`, `HOMELAB_VAULT_CLI_PATH`, `HOMELAB_VAULT_TOKEN_KEEP` (Token behalten).
- InfluxDB: `HOMELAB_INFLUXDB_HOST`, `HOMELAB_INFLUXDB_PORT`, `HOMELAB_INFLUXDB_DATABASE`, `HOMELAB_INFLUXDB_USERNAME`, `HOMELAB_INFLUXDB_PASSWORD`.
- Tests: `HOMELAB_TEST_KEEP_EXTERNAL` (MinIO-Testobjekte behalten), `HOMELAB_TEST_RUN_OIDC` (OIDC-Test aktivieren), `HOMELAB_TEST_VAULT_SECRET_PATH` (Test-Secret-Pfad), `HOMELAB_TEST_VAULT_SECRET_KEY` (Key fuer den einfachen Vault-Test).
- Debug: `HOMELAB_DEBUG` (Debug-Ausgaben aktivieren).

Vault-Fallback:
- Wenn eine ENV-Variable fehlt und `HOMELAB_VAULT_ENABLED=true`, wird per Vault nachgeladen.
- `HOMELAB_VAULT_SECRET_PATH` zeigt auf ein Secret, das die Keys genau wie die ENV-Namen enthaelt
  (z. B. `HOMELAB_MINIO_ENDPOINT`, `HOMELAB_INFLUXDB_HOST`).

## Aktuelle Funktionen

- Dataset-Abstraktion fuer `delta` und `binary` Formate
- Format-Handler zwischen Dataset und Storage (delta/binary)
- Lokaler Cache unter `.cache/` mit Metadaten `_metadata.json`
- Storage-Backend: lokal oder MinIO/S3 (BlobStorage)
- Transform-Decorator fuer deklarative Input/Output-Definitionen
- Pipeline-Orchestrierung mit DAG-Discovery im `pipelines/`-Ordner
- Vault-Client + OIDC Login (optional)
- InfluxDB-Client
- CLI: Vault lesen/schreiben/listen, MinIO Upload, Version anzeigen

## Nutzung

Python API (Beispiel):
```python
from homelab.dataset import Dataset
import pandas as pd

ds = Dataset("analytics/example", fmt="delta")

df = pd.DataFrame({"a": [1, 2], "b": ["x", "y"]})
ds.write(df)

out = ds.read()
```

Binary Dataset (Dateien):
```python
from homelab.dataset import Dataset

ds = Dataset("files/raw", fmt="binary")

ds.upload_file("./data.csv", "raw/data.csv")
files = ds.list_files()
```

CLI Beispiele:
```sh
# Version
python -m homelab.cli version

# MinIO Upload (Credentials kommen aus ENV/Vault)
python -m homelab.cli minio-upload ./data.csv --bucket my-bucket --key raw/data.csv

# Vault lesen
python -m homelab.cli vault-get secret/data/homelab/dev HOMELAB_MINIO_ENDPOINT

# Pipelines: DAG anzeigen
python -m homelab.cli pipelines run pipelines/ --dag

# Pipelines: einen oder mehrere Steps ausfuehren
python -m homelab.cli pipelines run pipelines/ -s step_name
python -m homelab.cli pipelines run pipelines/ -s step_a,step_b

# Pipelines: alle Steps ausfuehren
python -m homelab.cli pipelines run pipelines/ -r
```

Pipeline-Objekt (mehrere Ordner):
```python
from homelab.pipelines import Pipeline

pipeline = Pipeline()
pipeline.add("pipelines/unterordnerA")
pipeline.add("pipelines/unterordnerB")

pipeline.run(run_all=True)
```


## Tests

```sh
python -m poetry run pytest
python -m poetry run pytest tests/integration
```

## Paket-Setup: SSH vs. PyPI und Upgrade

Das Paket-Setup (`setup/linux/setup_analysis_package.sh`) kann homelab auf zwei Arten installieren:
- Git-Repo (GitHub) funktioniert ohne PyPI-Credentials, aber pip kann beim Installieren von Build-Dependencies trotzdem einen Index brauchen.
- Ein eigener Paketindex braucht Credentials, sonst faellt der Installer auf `pypi.org` zurueck.

Noetig je nach Variante:
- Git-Install: kein Token noetig (oeffentliches Repo); optional PyPI-Creds fuer einen eigenen Index.
- PyPI-Install: `HOMELAB_PYPI_URL` + `HOMELAB_PYPI_USER`/`HOMELAB_PYPI_TOKEN` fuer einen eigenen Index.

Upgrade im Paket-venv:
```sh
python -m pip install --upgrade homelab
```
Wenn du explizit einen eigenen Paketindex nutzen willst:
```sh
python -m pip install --upgrade \
  --index-url "https://<user>:<token>@github.com/macmattes-homelab/api/packages/Homelab/pypi/simple" \
  --extra-index-url https://pypi.org/simple \
  homelab
```

Hinweis fuer MinIO-Integrationstests:
- `tests/integration/test_storage_modes.py` erzeugt Datasets in MinIO und loescht sie am Ende.
- Setze `HOMELAB_TEST_KEEP_EXTERNAL=true`, um die Objekte im Bucket zu behalten und manuell zu pruefen.

OIDC/Vault Test (nur lokal):
- `tests/test_vault_oidc_local.py` ist interaktiv und wird nur ausgefuehrt, wenn `HOMELAB_TEST_RUN_OIDC=true`.
- Der Login nutzt die Vault-CLI (`vault login -method=oidc`) und liest den Token aus `~/.vault-token`.
- Optional: `HOMELAB_VAULT_OIDC_AUTH_MOUNT` setzt den Auth-Mount (Standard: `oidc`).
- Optional: `HOMELAB_VAULT_OIDC_ROLE` setzt die OIDC-Role fuer die CLI.
- Optional: `HOMELAB_VAULT_TOKEN_KEEP=true` behaelt `~/.vault-token` nach dem Test.
- Optional: `HOMELAB_VAULT_CLI_CMD` oder `HOMELAB_VAULT_CLI_PATH` setzt einen expliziten Vault-CLI-Pfad/Wrapper (z. B. Flatpak: `HOMELAB_VAULT_CLI_CMD="flatpak-spawn --host vault"`).
- Optional: `HOMELAB_TEST_VAULT_SECRET_PATH` setzt den Test-Pfad (Default: `secret/data/homelab/dev`).
- Optional: `HOMELAB_TEST_VAULT_SECRET_KEY` setzt den Key fuer den einfachen Vault-Test.

Vault-CLI Setup (lokal):
- Falls `vault` nicht im PATH ist, setze `HOMELAB_VAULT_CLI_PATH` oder `HOMELAB_VAULT_CLI_CMD`.
- Fuer Flatpak-VSCode:
  - `HOMELAB_VAULT_CLI_CMD="flatpak-spawn --host env VAULT_ADDR=https://vault.example.com vault"`
  - `HOMELAB_VAULT_OIDC_ROLE=default` (Role-Name passend zur Vault-Konfiguration)
- OIDC-Provider (Authelia) muss `http://localhost:8250/oidc/callback` als Redirect-URI erlauben.

## Installation

Wheel/Sdist aus den GitHub-Releases installieren:
```sh
pip install --index-url https://github.com/macmattes-homelab/homelab/releases homelab
```

Direkt aus Git (Dev/Debug):
```sh
pip install "homelab @ git+https://github.com/macmattes-homelab/homelab.git@main"
```

## CI/CD: Paket bauen und veroeffentlichen

Der GitHub-Actions-Workflow `Build` baut bei Tags im Format `vX.Y.Z` ein Wheel/Sdist
und haengt es an das GitHub-Release an.

Dafuer wird kein eigenes Secret benoetigt (GITHUB_TOKEN). Ehemals noetig:
- `GITEA_USERNAME`
- `GITEA_TOKEN`

## Versionierung und Release

Single source of truth ist `pyproject.toml`.

Beispiel-Flow:
```sh
# Version bump
poetry version patch   # oder minor/major

# Commit
git add pyproject.toml poetry.lock
git commit -m \"release: bump version\"

# Tag aus pyproject.toml erstellen
./scripts/release_tag.sh

# Push (inkl. Tag)
git push && git push --tags
```
