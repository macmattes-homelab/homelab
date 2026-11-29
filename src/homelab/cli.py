# File: homelab/cli.py

import json
from pathlib import Path

import requests
import typer

from homelab import __version__
from homelab.connect.config.manager import load_env
from homelab.connect.minio.client import MinioClient
from homelab.connect.portainer.client import PortainerClient
from homelab.connect.seaweedfs.client import SeaweedFSClient
from homelab.connect.vault.client import VaultClient
from homelab.connect.woodpecker.cli import app as woodpecker_app
from homelab.env import (  # lädt automatisch .env, Vault-Fallbacks etc.
    get_env,
    get_env_bool,
)
from homelab.llmwiki.cli import app as llmwiki_app
from homelab.pipelines.cli import app as pipelines_app

app = typer.Typer(help="Homelab CLI – zentraler Zugriff auf alle Module")
app.add_typer(pipelines_app, name="pipelines")
app.add_typer(woodpecker_app, name="woodpecker")
app.add_typer(llmwiki_app, name="llmwiki")


@app.callback()
def _preload_vault() -> None:
    """Vault-Secrets beim CLI-Start in die Umgebung laden."""
    load_env(vault=True)


def get_vault_client() -> VaultClient:
    """
    Erzeugt und gibt einen VaultClient basierend auf ENV-Variablen zurück.

    ENV:
      - HOMELAB_VAULT_ENDPOINT: Vault-URL (Default: https://vault.example.com)
      - HOMELAB_VAULT_TOKEN: Vault-Token (required, ohne dieses wird eine Exception geworfen)

    Returns:
        VaultClient: Instanz für Vault-Interaktionen.

    Raises:
        EnvironmentError: Wenn HOMELAB_VAULT_TOKEN nicht gesetzt ist.

    Example:
        >>> client = get_vault_client()
        >>> client.list_keys("secret/data/myapp")
    """
    vault_addr: str = get_env("HOMELAB_VAULT_ENDPOINT", default="https://vault.example.com")
    vault_token: str = get_env("HOMELAB_VAULT_TOKEN", required=True)
    return VaultClient(vault_addr, vault_token)


def get_secret_from_vault(path: str, key: str) -> str:
    """
    Liest einen einzelnen Secret-Wert aus Vault.

    Args:
        path (str): Pfad im Vault (z.B. "secret/data/minio").
        key (str): Name des Schlüssels im Secret.

    Returns:
        str: Entschlüsselter Secret-Wert.

    Raises:
        Exception: Wenn das Auslesen über VaultClient fehlschlägt.

    Example:
        >>> pwd = get_secret_from_vault("secret/data/db", "password")
    """
    vault = get_vault_client()
    return vault.get_secret(path, key)


@app.command()
def version():
    typer.echo(f"homelab v{__version__}")


@app.command()
def minio_upload(
    file: Path = typer.Argument(
        ...,
        exists=True,
        readable=True,
        help="Pfad zur hochzuladenden Datei"
    ),
    bucket: str = typer.Option(
        ...,
        "--bucket", "-b",
        help="Name des Buckets in MinIO"
    ),
    key: str = typer.Option(
        ...,
        "--key", "-k",
        help="Zielpfad (inkl. Dateiname) im Bucket"
    ),
    endpoint: str | None = typer.Option(
        None,
        "--endpoint", "-e",
        help="MinIO-Endpoint (wird aus ENV HOMELAB_MINIO_ENDPOINT oder Vault-Fallback geladen)"
    ),
    access_key: str | None = typer.Option(
        None,
        "--access-key", "-a",
        help="MinIO-Access-Key (wird aus ENV HOMELAB_MINIO_ACCESS_KEY oder Vault-Fallback geladen)"
    ),
    secret_key: str | None = typer.Option(
        None,
        "--secret-key", "-s",
        help="MinIO-Secret-Key (wird aus ENV HOMELAB_MINIO_SECRET_KEY oder Vault-Fallback geladen)"
    ),
) -> None:
    """
    Lädt eine Datei in MinIO hoch (Zugangsdaten aus CLI/ENV/Vault).

    Reihenfolge der Credentials-Auflösung:
      1. CLI-Optionen --endpoint, --access-key, --secret-key
      2. ENV-Variablen HOMELAB_MINIO_ENDPOINT, HOMELAB_MINIO_ACCESS_KEY, HOMELAB_MINIO_SECRET_KEY
      3. Vault (Pfad: secret/data/minio, Keys: endpoint, access_key, secret_key)

    Args:
        file (Path): Lokaler Pfad zur Datei, die hochgeladen werden soll.
        bucket (str): Name des MinIO-Buckets.
        key (str): Zielpfad im Bucket (inkl. Dateiname).
        endpoint (Optional[str]): MinIO-Endpoint-URL.
        access_key (Optional[str]): MinIO-Zugangsschlüssel.
        secret_key (Optional[str]): MinIO-Geheimschlüssel.

    Example:
        $ homelab minio-upload ./data.csv --bucket my-bucket --key raw/data.csv
    """
    # 1) CLI oder ENV/Vault für Endpoint
    endpoint = endpoint or get_env(
        "HOMELAB_MINIO_ENDPOINT"
    )
    # 2) CLI oder ENV/Vault für Access Key
    access_key = access_key or get_env(
        "HOMELAB_MINIO_ACCESS_KEY"
    )
    # 3) CLI oder ENV/Vault für Secret Key
    secret_key = secret_key or get_env(
        "HOMELAB_MINIO_SECRET_KEY"
    )

    # MinioClient initialisieren und Datei hochladen
    client = MinioClient(endpoint, access_key, secret_key)
    client.ensure_bucket(bucket)
    client.upload_file(bucket, key, str(file))
    typer.echo(f"✅ Datei {file} erfolgreich nach {bucket}/{key} hochgeladen")


@app.command()
def seaweedfs_upload(
    file: Path = typer.Argument(
        ...,
        exists=True,
        readable=True,
        help="Pfad zur hochzuladenden Datei"
    ),
    bucket: str = typer.Option(
        ...,
        "--bucket", "-b",
        help="Name des Buckets in SeaweedFS"
    ),
    key: str = typer.Option(
        ...,
        "--key", "-k",
        help="Zielpfad (inkl. Dateiname) im Bucket"
    ),
    endpoint: str | None = typer.Option(
        None,
        "--endpoint", "-e",
        help="SeaweedFS-Endpoint (Default: http://localhost:8333)"
    ),
    access_key: str | None = typer.Option(
        None,
        "--access-key", "-a",
        help="SeaweedFS-Access-Key"
    ),
    secret_key: str | None = typer.Option(
        None,
        "--secret-key", "-s",
        help="SeaweedFS-Secret-Key"
    ),
) -> None:
    """
    Lädt eine Datei in SeaweedFS hoch (S3-kompatibel).
    """
    endpoint = endpoint or get_env("HOMELAB_SEAWEEDFS_ENDPOINT", default="http://localhost:8333")
    access_key = access_key or get_env("HOMELAB_SEAWEEDFS_ACCESS_KEY", default="")
    secret_key = secret_key or get_env("HOMELAB_SEAWEEDFS_SECRET_KEY", default="")

    client = SeaweedFSClient(endpoint, access_key, secret_key)
    client.ensure_bucket(bucket)
    client.upload_file(bucket, key, str(file))
    typer.echo(f"✅ Datei {file} erfolgreich nach {bucket}/{key} hochgeladen (SeaweedFS)")


@app.command()
def vault_get(
    path: str = typer.Argument(
        ...,
        help="Vault Secret-Pfad (z. B. secret/data/minio)"
    ),
    key: str = typer.Argument(
        ...,
        help="Name des Keys im Secret"
    ),
    json_out: bool = typer.Option(
        False,
        "--json", "-j",
        help="Wenn gesetzt, Ausgabe als JSON-Objekt"
    ),
) -> None:
    """
    Liest einen Secret-Wert direkt aus Vault und gibt ihn aus.

    Args:
        path (str): Pfad im Vault, z. B. "secret/data/app".
        key (str): Schlüsselname im Secret, z. B. "config".
        json_out (bool): Wenn True, wird ein JSON mit path/key/value ausgegeben.

    Example:
        $ homelab vault-get secret/data/app config --json
    """
    try:
        value = get_secret_from_vault(path, key)
        if json_out:
            typer.echo(json.dumps({"path": path, "key": key, "value": value}))
        else:
            typer.echo(f"🔑 {path}:{key} = {value}")
    except Exception as e:
        typer.echo(f"❌ Fehler beim Lesen von Vault: {e}", err=True)
        raise typer.Exit(code=1) from e


@app.command()
def vault_put(
    path: str = typer.Argument(
        ...,
        help="Vault Secret-Pfad (z. B. secret/data/minio)"
    ),
    key: str = typer.Argument(
        ...,
        help="Name des Keys im Secret"
    ),
    value: str = typer.Argument(
        ...,
        help="Wert, der im Secret gesetzt werden soll"
    ),
) -> None:
    """
    Speichert oder aktualisiert einen Key-Wert in Vault.

    Args:
        path (str): Pfad im Vault, z. B. "secret/data/app".
        key (str): Schlüsselname im Secret, z. B. "config".
        value (str): Neuer Wert, z. B. '{"debug":true}'.

    Example:
        $ homelab vault-put secret/data/app config '{"debug":true}'
    """
    try:
        vault = get_vault_client()
        vault.set_secret(path, key, value)
        typer.echo(f"✅ {path}:{key} erfolgreich gesetzt")
    except Exception as e:
        typer.echo(f"❌ Fehler beim Schreiben nach Vault: {e}", err=True)
        raise typer.Exit(code=1) from e


@app.command()
def vault_list(
    path: str = typer.Argument(
        ...,
        help="Vault Secret-Pfad (z. B. secret/data/minio)"
    ),
) -> None:
    """
    Listet alle Keys eines Vault-Secrets auf.

    Args:
        path (str): Pfad im Vault, z. B. "secret/data/minio".

    Example:
        $ homelab vault-list secret/data/minio
    """
    try:
        vault = get_vault_client()
        keys = vault.list_keys(path)
        if not keys:
            typer.echo("ℹ️  Keine Keys gefunden.")
            raise typer.Exit(0)
        typer.echo("🔑 Verfügbare Keys:")
        for k in keys:
            typer.echo(f"- {k}")
    except OSError as env_err:
        typer.echo(f"❌ Vault-Konfiguration fehlt: {env_err}", err=True)
        raise typer.Exit(code=2) from env_err
    except Exception as e:
        typer.echo(f"❌ Fehler beim Listen von Vault: {e}", err=True)
        raise typer.Exit(code=1) from e


@app.command("vault-init")
def vault_init(
    path: str = typer.Argument(
        "secret/data/homelab/dev",
        help="Vault Secret-Pfad, in den die ENV-Werte geschrieben werden",
    ),
    interactive: bool = typer.Option(
        False, "--interactive", "-i",
        is_flag=True, flag_value=True,
        help="Bei fehlenden ENV-Werten interaktiv abfragen",
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", "-n",
        is_flag=True, flag_value=True,
        help="Nur anzeigen, welche Keys geschrieben würden (keine Vault-Connection nötig)",
    ),
    force: bool = typer.Option(
        False, "--force", "-f",
        is_flag=True, flag_value=True,
        help="Vorhandene Vault-Secrets überschreiben",
    ),
) -> None:
    """
    Initialisiert Vault mit den aktuellen ENV-Werten.
    Schreibt alle bekannten Secret-Keys aus dem ENV-Kontext in den angegebenen Vault-Pfad.
    """
    KNOWN_KEYS: list[dict[str, str]] = [
        {"key": "HOMELAB_MINIO_ENDPOINT", "help": "MinIO-Endpoint-URL"},
        {"key": "HOMELAB_MINIO_ACCESS_KEY", "help": "MinIO-Zugangsschlüssel"},
        {"key": "HOMELAB_MINIO_SECRET_KEY", "help": "MinIO-Geheimschlüssel"},
        {"key": "HOMELAB_MINIO_BUCKET", "help": "MinIO-Standard-Bucket"},
        {"key": "HOMELAB_MINIO_REGION", "help": "MinIO-Region"},
        {"key": "HOMELAB_SEAFILE_HOST", "help": "Seafile/WebDAV Host"},
        {"key": "HOMELAB_SEAFILE_USERNAME", "help": "Seafile-Benutzername"},
        {"key": "HOMELAB_SEAFILE_TOKEN", "help": "Seafile-Token/Passwort"},
        {"key": "HOMELAB_SEAFILE_ROOT_PATH", "help": "Seafile-Root-Pfad"},
        {"key": "HOMELAB_INFLUXDB_HOST", "help": "InfluxDB-Host"},
        {"key": "HOMELAB_INFLUXDB_PORT", "help": "InfluxDB-Port"},
        {"key": "HOMELAB_INFLUXDB_DATABASE", "help": "InfluxDB-Datenbankname"},
        {"key": "HOMELAB_INFLUXDB_USERNAME", "help": "InfluxDB-Benutzername"},
        {"key": "HOMELAB_INFLUXDB_PASSWORD", "help": "InfluxDB-Passwort"},
        {"key": "HOMELAB_PORTAINER_URL", "help": "Portainer-URL"},
        {"key": "HOMELAB_PORTAINER_API_KEY", "help": "Portainer-API-Key"},
        {"key": "HOMELAB_SEAWEEDFS_ENDPOINT", "help": "SeaweedFS-Endpoint"},
        {"key": "HOMELAB_SEAWEEDFS_ACCESS_KEY", "help": "SeaweedFS-Access-Key"},
        {"key": "HOMELAB_SEAWEEDFS_SECRET_KEY", "help": "SeaweedFS-Secret-Key"},
        {"key": "HOMELAB_DATABASE_URL", "help": "Datenbank-URL (PostgreSQL)"},
        {"key": "HOMELAB_STORAGE_MODE", "help": "Storage-Modus (local-only, external-only, local-hybrid)"},
        {"key": "HOMELAB_STORAGE_BACKEND", "help": "Storage-Backend (minio, seafile, webdav)"},
        {"key": "HOMELAB_DATASET_BACKEND", "help": "Dataset-Backend (delta, binary)"},
        {"key": "HOMELAB_DATASET_MODE", "help": "Dataset-Schreibmodus (overwrite, append)"},
        {"key": "HOMELAB_DATASET_CACHE_PATH", "help": "Lokaler Cache-Pfad für Datasets"},
        {"key": "HOMELAB_DATASET_VACUUM_RETENTION_HOURS", "help": "VACUUM-Retention in Stunden"},
        {"key": "HOMELAB_DELTA_WRITE_MODE", "help": "Delta-Write-Modus"},
        {"key": "HOMELAB_DEBUG", "help": "Debug-Modus aktivieren"},
        {"key": "HOMELAB_PROJECT_ROOT", "help": "Explizites Projekt-Root"},
    ]

    pending: list[dict[str, str]] = []
    for entry in KNOWN_KEYS:
        key = entry["key"]
        value = get_env(key, default=None)
        if value is None and interactive:
            value = typer.prompt(f"{entry['help']} ({key})", default="", show_default=False)
            if not value:
                continue
        if value is None:
            continue
        pending.append({"key": key, "value": value, "help": entry["help"]})

    if not pending:
        typer.echo("ℹ️  Keine ENV-Werte zum Schreiben gefunden.")
        raise typer.Exit(0)

    typer.echo(f"\n📋 Folgende {len(pending)} Keys sollen nach Vault ({path}) geschrieben werden:\n")
    for p in pending:
        preview = p["value"][:4] + "…" + p["value"][-3:] if len(p["value"]) > 7 else "***"
        typer.echo(f"  • {p['key']}: {preview}  ({p['help']})")

    if dry_run:
        typer.echo("\n✅ Dry-Run – keine Änderungen vorgenommen.")
        raise typer.Exit(0)

    if interactive:
        skip_all = False
        for p in list(pending):
            if skip_all:
                break
            while True:
                choice = typer.prompt(
                    f"  {p['key']} ({p['help']}) schreiben? [y/n/a(alle)]",
                    default="y",
                )
                if choice.lower() in ("a", "alle"):
                    skip_all = True
                    break
                elif choice.lower() in ("n", "no"):
                    pending.remove(p)
                    break
                elif choice.lower() in ("y", "yes", ""):
                    break

    vault = get_vault_client()

    if not force:
        try:
            existing = vault.get_secret(path)
            if isinstance(existing, dict):
                existing_keys = set(existing.keys())
                before = len(pending)
                pending = [p for p in pending if p["key"] not in existing_keys]
                if not pending:
                    typer.echo("ℹ️  Alle Secrets existieren bereits in Vault. Nutze --force zum Überschreiben.")
                    raise typer.Exit(0)
                skipped = before - len(pending)
                if skipped:
                    typer.echo(f"⏭️  {skipped} bereits vorhandene Keys übersprungen (--force zum Überschreiben)")
        except Exception:  # noqa: BLE001, S110  # Preflight-Check ist Best-Effort; Fehler werden beim Schreiben gemeldet
            pass

    written = 0
    for p in pending:
        try:
            vault.set_secret(path, p["key"], p["value"])
            written += 1
        except Exception as e:  # noqa: BLE001  # Fehler wird dem Nutzer pro Key gemeldet
            typer.echo(f"❌ Fehler beim Schreiben von {p['key']}: {e}", err=True)

    typer.echo(f"\n✅ {written} von {len(pending)} Keys erfolgreich nach Vault ({path}) geschrieben.")


@app.command()
def portainer_restart_stack(
    stack_name: str = typer.Argument(
        ...,
        help="Name des Portainer-Stacks (z. B. homelab-frontend)",
    ),
    portainer_url: str | None = typer.Option(
        None,
        "--portainer-url",
        help="Portainer-URL (z. B. https://portainer.example.com)",
    ),
    api_key: str | None = typer.Option(
        None,
        "--api-key",
        help="Portainer API-Key (alternativ HOMELAB_PORTAINER_API_KEY)",
    ),
) -> None:
    """
    Startet einen Portainer-Stack neu (Stack -> Recreate).

    Liest Credentials aus ENV (HOMELAB_PORTAINER_URL, HOMELAB_PORTAINER_API_KEY)
    oder CLI-Optionen.
    """
    try:
        env_url = get_env("HOMELAB_PORTAINER_URL", required=False)
        env_api_key = get_env("HOMELAB_PORTAINER_API_KEY", required=False)

        final_url = portainer_url or env_url
        final_api_key = api_key or env_api_key

        if not final_url:
            typer.echo(
                "❌ Portainer-URL fehlt (--portainer-url oder HOMELAB_PORTAINER_URL)",
                err=True,
            )
            raise typer.Exit(code=1)
        if not final_api_key:
            typer.echo(
                "❌ Portainer API-Key fehlt (--api-key oder HOMELAB_PORTAINER_API_KEY)",
                err=True,
            )
            raise typer.Exit(code=1)

        client = PortainerClient(url=final_url, api_key=final_api_key)

        stacks = client.list_stacks()
        stack_id = None
        for s in stacks:
            if s.get("Name") == stack_name:
                stack_id = s.get("Id")
                break

        if stack_id is None:
            typer.echo(f"❌ Stack '{stack_name}' nicht in Portainer gefunden", err=True)
            raise typer.Exit(code=1)

        client.restart_stack(stack_id)
        typer.echo(f"✅ Stack '{stack_name}' (ID {stack_id}) wird neu gestartet")

    except requests.RequestException as e:
        typer.echo(f"❌ Portainer-API-Fehler: {e}", err=True)
        raise typer.Exit(code=1) from e
    except Exception as e:
        typer.echo(f"❌ Fehler: {e}", err=True)
        raise typer.Exit(code=1) from e


sql_mirror_app = typer.Typer(help="SQL-Mirror-Verwaltung (Postgres-Tabellen-Spiegel)")
app.add_typer(sql_mirror_app, name="sql-mirror")

dataset_app = typer.Typer(help="Dataset-Verwaltung (SQL-Mirror, Storage)")
app.add_typer(dataset_app, name="dataset")


@sql_mirror_app.command("status")
def sql_mirror_status() -> None:
    """Zeigt, ob die homelab-Postgres konfiguriert/erreichbar und der Mirror aktiv ist."""
    from homelab.connect.postgres.client import PostgresClient, postgres_available

    configured = postgres_available()
    enabled = get_env_bool("HOMELAB_SQL_MIRROR_ENABLED", False)
    reachable = False
    if configured:
        try:
            reachable = PostgresClient().ping()
        except Exception as e:  # noqa: BLE001  # Statusanzeige darf nicht abbrechen
            typer.echo(f"⚠️  Verbindungsfehler: {e}", err=True)
            reachable = False
    prefix = get_env("HOMELAB_SQL_MIRROR_PREFIX", "hm_mirror_")
    typer.echo(f"konfiguriert: {'ja' if configured else 'nein'}")
    typer.echo(f"erreichbar:   {'ja' if reachable else 'nein'}")
    typer.echo(f"aktiviert:    {'ja' if (enabled and configured) else 'nein'}")
    typer.echo(f"präfix:       {prefix}")


@dataset_app.command("sync-sql")
def dataset_sync_sql(
    name: str = typer.Argument(..., help="Dataset-Name (virtual_path)"),
    branch: str | None = typer.Option(None, "--branch", help="Branch (Default: aktueller)"),
    fmt: str = typer.Option("delta", "--format", help="Dataset-Format (Default: delta)"),
) -> None:
    """Baut den SQL-Mirror eines Datasets aus dem aktuellen Delta-Stand neu auf."""
    from homelab.dataset import Dataset

    try:
        ds = Dataset(name, branch=branch, fmt=fmt)
        ds.sync_sql()
    except Exception as e:  # CLI meldet Fehler als Exit-Code
        typer.echo(f"❌ SQL-Mirror-Sync fehlgeschlagen: {e}", err=True)
        raise typer.Exit(code=1) from e


if __name__ == "__main__":
    """
    Entry point für CLI-Ausführung.
    """
    app()
