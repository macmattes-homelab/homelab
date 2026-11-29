# Seafile Storage Provider

Der `SeafileStorage` Provider ermöglicht die Nutzung einer Seafile-Instanz (via WebDAV) als Speicherbackend für Homelab. Er unterstützt sowohl strukturierte Datasets (Parquet) als auch direkten Dateizugriff.

## Konfiguration

Die Konfiguration erfolgt bevorzugt über Umgebungsvariablen:

| Variable | Beschreibung | Beispiel |
|----------|--------------|----------|
| `HOMELAB_SEAFILE_HOST` | WebDAV URL deiner Seafile Instanz | `https://cloud.example.com/seafdav` |
| `HOMELAB_SEAFILE_USERNAME` | Seafile Benutzername (E-Mail) | `user@example.com` |
| `HOMELAB_SEAFILE_TOKEN` | WebDAV Passwort oder Token | `secret123` |
| `HOMELAB_SEAFILE_ROOT_PATH` | (Optional) Basis-Ordner für Datasets | `homelab-data` |

## Nutzung

### Initialisierung

```python
from homelab.storage_backends.seafile import SeafileStorage

storage = SeafileStorage()
# Oder manuell:
# storage = SeafileStorage(host="...", username="...", token="...", root_path="data")
```

### Als Dataset Storage

Wenn `root_path` gesetzt ist (z.B. `homelab-data`), werden Datasets relativ dazu gespeichert.

```python
# Liest: homelab-data/my-dataset/main/data.parquet
df = storage.read_parquet("my-dataset", "main")

# Schreibt: homelab-data/my-dataset/dev/data.parquet
storage.write_parquet(df, "my-dataset", "dev")
```

### Direkter Dateizugriff

Ermöglicht Zugriff auf beliebige Pfade im Seafile (unabhängig vom Dataset-Layer).

```python
storage.write_file("backups/config.json", '{"key": "value"}')
content = storage.read_file("backups/config.json")
```