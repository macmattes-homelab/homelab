## Storage Layer Architektur

1. **S3-Layer (`BlobStorage`)**
   - Definiert die gemeinsamen Basis‑Methoden (`upload_bytes`, `download_object`, `list_objects`, `object_exists`, `delete`).
   - Implementiert über den MinIO‑Client (S3 API) und ist für jede Kompatible API einsetzbar.
   - Wird direkt von `Dataset` genutzt, wenn `HOMELAB_STORAGE_BACKEND` auf `minio`/`s3` gesetzt ist.

2. **Adapter je Dienst**
   - `SeaweedFSObjectStorage` (neuer Adapter) nutzt weiterhin die gleiche `ObjectStorage`-Schnittstelle, führt aber zusätzliche Vorgänge (Bucket prüfen, S3‑Pagination, spezielle Fehlerbehandlung) durch.
   - Weitere Adapter (Seafile, andere S3 Anbieter) können analog hinzugefügt werden; sie melden sich über `HOMELAB_STORAGE_BACKEND=<name>` und liefern alle Basisfunktionen plus diensttypische Erweiterungen.

2b. **PostgreSQL als Tabellen-Storage** (`HOMELAB_STORAGE_BACKEND=postgres`)
   - `PostgresStorage` ist ein **vollwertiges Storage-Backend neben** `minio`, `seaweedfs`, `seafile` und `local`: Das Dataset liegt **ausschließlich** in der Postgres (kein S3), tabellarisch unter dem Präfix `hm_store_` (`HOMELAB_SQL_STORAGE_PREFIX`), Katalogtabelle `hm_store_metadata`.
   - Nur für tabellarische Formate (`fmt="sql"`); `binary` wird nicht unterstützt.
   - Genutzt wird die **bestehende homelab-Postgres** (`HOMELAB_POSTGRES_*`).
   - Additiv dazu existiert der **SQL-Mirror**: ein Delta-Dataset im S3 wird zusätzlich als Tabelle gespiegelt (Präfix `hm_mirror_`, gesteuert über `HOMELAB_SQL_MIRROR_ENABLED` bzw. `Dataset.write(..., mirror_sql=True)`). Details siehe `docs/HOM-postgres-table-mirror.md`.

3. **Registry/Metadaten**
   - Die Registry (`path_to_uuid.json` oder Postgres) arbeitet unabhängig von dem darunterliegenden Storage; sie nutzt denselben Schlüssel (`virtual_path`) und bleibt für alle Adapter gleich.
   - Bei Bedarf kann ein Adapter zusätzliche Metadaten (z. B. `bucket`, `provider`) in `metadata` speichern, die dann von `Dataset` oder Monitoring weiterverwendet werden.

4. **Environment**
   - `HOMELAB_STORAGE_BACKEND`: `minio`, `seaweedfs`, `seafile`, `postgres` (direkter SQL-Storage), …
   - `HOMELAB_MINIO_*` oder `HOMELAB_SEAWEEDFS_*`/`HOMELAB_SEAFILE_*`: Credentials + Bucket
   - `HOMELAB_POSTGRES_*`: Verbindung zur homelab-Postgres (SQL-Storage + SQL-Mirror)
   - `HOMELAB_SQL_STORAGE_PREFIX` (`hm_store_`) / `HOMELAB_SQL_MIRROR_PREFIX` (`hm_mirror_`): getrennte Objekt-Präfixe
   - `HOMELAB_SQL_MIRROR_ENABLED`: globaler Default für den additiven Mirror (Default `false`)
   - `HOMELAB_DATASET_REGISTRY_*`: Registry-Backend (`json`/`postgres`) + optionaler Key

5. **Empfehlung**
   - Nutze `BlobStorage` für alle S3-kompatiblen Backends, bei denen keine Spezialitäten nötig sind.
   - Ergänze dann Dienst-spezifische Adapter, die gültige Basisoperationen anbieten und bei Bedarf zusätzliche Features nach oben durchreichen.

Diese Datei kannst du als Referenz weitergeben, damit neue Integrationen den gleichen Layer‑Ansatz verwenden.
