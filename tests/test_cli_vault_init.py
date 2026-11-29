import os

from typer.testing import CliRunner

from homelab.cli import app

runner = CliRunner()


def test_vault_init_dry_run_no_env(monkeypatch):
    # Hermetisch machen: Vault deaktivieren und ALLE HOMELAB_*-ENV-Variablen
    # entfernen. In CI werden die Vault-Secrets als ENV injiziert (secrets.env),
    # wodurch die frühere feste Delenv-Liste unvollständig war und der Test
    # fehlschlug, obwohl lokal/ohne Secrets alles korrekt ist.
    monkeypatch.setenv("HOMELAB_VAULT_ENABLED", "false")
    for key in [k for k in os.environ if k.startswith("HOMELAB_")]:
        if key != "HOMELAB_VAULT_ENABLED":
            monkeypatch.delenv(key, raising=False)

    result = runner.invoke(app, ["vault-init", "--dry-run"])
    assert result.exit_code == 0
    assert "Keine ENV-Werte zum Schreiben gefunden" in result.stdout


def test_vault_init_dry_run_mocked_env(monkeypatch):
    monkeypatch.setenv("HOMELAB_VAULT_ENABLED", "false")
    monkeypatch.setenv("HOMELAB_MINIO_ENDPOINT", "https://minio.example.com")
    monkeypatch.setenv("HOMELAB_MINIO_ACCESS_KEY", "access123")
    monkeypatch.setenv("HOMELAB_MINIO_SECRET_KEY", "secret456")
    monkeypatch.setenv("HOMELAB_MINIO_BUCKET", "homelab-test")

    result = runner.invoke(app, ["vault-init", "--dry-run"])
    assert result.exit_code == 0
    assert "HOMELAB_MINIO_ENDPOINT" in result.stdout
    assert "HOMELAB_MINIO_ACCESS_KEY" in result.stdout
    assert "HOMELAB_MINIO_SECRET_KEY" in result.stdout
    assert "HOMELAB_MINIO_BUCKET" in result.stdout
    assert "Dry-Run" in result.stdout
    assert "secret/data/homelab/dev" in result.stdout


def test_vault_init_custom_path_dry_run(monkeypatch):
    monkeypatch.setenv("HOMELAB_VAULT_ENABLED", "false")
    monkeypatch.setenv("HOMELAB_MINIO_ENDPOINT", "https://minio.example.com")
    monkeypatch.setenv("HOMELAB_DEBUG", "true")

    result = runner.invoke(app, ["vault-init", "secret/data/custom", "--dry-run"])
    assert result.exit_code == 0
    assert "secret/data/custom" in result.stdout
    assert "HOMELAB_MINIO_ENDPOINT" in result.stdout
    assert "HOMELAB_DEBUG" in result.stdout
