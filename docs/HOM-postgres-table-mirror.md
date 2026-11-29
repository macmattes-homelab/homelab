# Postgres als Tabellen-Storage für Datasets

Status: Entwurf / Planung
Betrifft: `homelab` (Core) + `homelab-frontend`

## 1. Zielbild: zwei getrennte Konzepte

Es gibt **zwei orthogonale** Varianten, Postgres für Tabellendaten zu nutzen.
Beide nutzen dieselbe homelab-Postgres, aber **unterschiedliche Präfixe**.

### A) SQL-Mirror (additiv)
Ein Dataset bleibt primär Delta im S3-Object-Storage (MinIO/SeaweedFS/Seafile)
und wird **zusätzlich** als Tabelle in die bestehende homelab-Postgres
gespiegelt. Steuerung über ein globales ENV **plus** ein Flag beim Schreiben
(per-Write übersteuert global in beide Richtungen).

```python
ds = Dataset("sales", fmt="delta")
ds.write(df, mode="append")                    # folgt globalem Default
ds.write(df, mode="append", mirror_sql=True)   # explizit an
ds.write(df, mode="overwrite", mirror_sql=False)  # explizit aus
```

### B) Direkter SQL-Storage (primär)
Ein **neues Storage-Backend**, bei dem das Dataset **ausschließlich** in der
Postgres liegt — **kein S3**. Es reiht sich gleichberechtigt neben die
bestehenden Storages `minio`, `seaweedfs`, `seafile`, `local` ein.

```python
# HOMELAB_STORAGE_BACKEND=postgres
ds = Dataset("sales", fmt="sql")   # Daten liegen nur in der Postgres
ds.write(df, mode="overwrite")
```

### Präfix-Übersicht (zwingend getrennt)
| Konzept | Backend / Auswahl | Objekt-Präfix | Katalog-/Metadaten-Tabelle |
|---|---|---|---|
| SQL-Mirror (additiv) | S3/delta + Flag | `hm_mirror_` | `hm_mirror_metadata` |
| Direkter SQL-Storage | `HOMELAB_STORAGE_BACKEND=postgres` | `hm_store_` | `hm_store_metadata` |

**Scope:** In der Postgres landen **ausschließlich tabellarische Daten**.
Nicht-tabellarische Datasets (Format `binary`) unterstützen weder Mirror noch
direkten SQL-Storage.

## 2. Gemeinsame Grundlagen

### 2.1 Eine Tabelle pro (Dataset, Branch)
Delta hält Daten unter `<dataset_uuid>/<branch>/`. Der Mirror (und analog der
direkte SQL-Storage) spiegelt das 1:1: pro (Dataset-UUID, Branch) existiert
genau eine PG-Tabelle.

- `overwrite` betrifft nur diesen Branch (→ `TRUNCATE` + `INSERT`).
- Branch-Löschen droppt genau diese Tabelle.
- Verschiedene Branches dürfen unterschiedliche Schemata haben.

Optional später: eine Convenience-`VIEW` pro Dataset über alle Branches.

### 2.2 Tabellenname: aus UUID ableiten, nie aus Freitext
Dataset-Pfade enthalten `/` und sind nicht als Identifier nutzbar (Injection).
Daher:

- Datentabelle = `<prefix><uuid>__<branch_sanitized>`
  (Mirror z. B. `hm_mirror_a1b2…__main`, Storage z. B. `hm_store_a1b2…__main`).
- Präfix kommt aus dem jeweiligen ENV (`HOMELAB_SQL_MIRROR_PREFIX` bzw.
  `HOMELAB_SQL_STORAGE_PREFIX`).
- Sanitisierung wie in [`PostgresRegistryBackend._normalize_ident_part()`](homelab/src/homelab/registry/postgres.py:31).
- Bei > 63 Zeichen: kürzen + `sha1(branch)[:8]` als Suffix.
- Der **tatsächliche** Name wird im Katalog + in den Dataset-Metadaten
  gespeichert (Quelle der Wahrheit für Delete/Anzeige).

### 2.3 Katalog-/Metadaten-Tabelle (pro Konzept)
Jedes Konzept hat seine eigene Systemtabelle, benannt nach dem Präfix
(`<prefix>metadata` → `hm_mirror_metadata` bzw. `hm_store_metadata`):

```sql
CREATE TABLE IF NOT EXISTS <prefix>metadata (
    dataset_uuid TEXT NOT NULL,
    branch       TEXT NOT NULL,
    schema_name  TEXT NOT NULL DEFAULT 'public',
    table_name   TEXT NOT NULL,
    columns      JSONB NOT NULL DEFAULT '{}'::jsonb,
    row_count    BIGINT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_error   TEXT,
    PRIMARY KEY (dataset_uuid, branch)
);
```
Die Tabelle ist die **autoritative Liste** aller Tabellen des jeweiligen
Konzepts (für „alle Tabellen zu UUID X droppen"), unabhängig davon, ob
Metadaten-JSON gerade lesbar ist.

### 2.4 Gemeinsamer Tabellen-Kern
Mirror und direkter SQL-Storage teilen sich eine Implementierung:
`PostgresTableStore(prefix, client)` mit
`ensure_table()`, `write(mode, merge_schema, overwrite_schema, replace_where)`,
`drop_dataset(uuid)`, `drop_branch(uuid, branch)`.
Nur Präfix + Katalogname unterscheiden sich.

## 3. SQL-Mirror (additiv) — Aktivierung

Der Mirror ist eine **Format-Capability**, keine generische Storage-Funktion.
Auf [`DatasetFormat`](homelab/src/homelab/dataset_formats/base.py:6) kommt
`supports_sql_mirror: bool = False`; nur [`DeltaFormat`](homelab/src/homelab/dataset_formats/delta.py:42)
setzt ihn auf `True`.

Auflösung, ob ein konkreter Write gespiegelt wird (höchste Priorität zuerst):

1. **Per-Write-Flag** `mirror_sql=True|False` — übersteuert alles in **beide**
   Richtungen (an *und* aus).
2. **Globales ENV** `HOMELAB_SQL_MIRROR_ENABLED` (`true`/`false`) — globaler
   Default, wenn kein per-Write-Flag gesetzt ist (späteres zentrales
   Einschalten ohne Code-Änderung).
3. **Fallback** `false` (Default: Mirror aus).

Capability-Guard: `mirror_sql=True` bei einem Format ohne `supports_sql_mirror`
→ `ValueError`. Ein globales `HOMELAB_SQL_MIRROR_ENABLED=true` erzwingt die
Capability **nicht**.

**Verfügbarkeits-Gate (Fail-safe):** Ist die DB nicht konfiguriert/erreichbar,
bleibt der Mirror **aus** — auch bei `mirror_sql=True` (siehe 3.1).

Helper (eine Quelle der Wahrheit):
`_resolve_mirror_sql(mirror_sql, format_backend) -> bool`.

| `mirror_sql` | `HOMELAB_SQL_MIRROR_ENABLED` | Ergebnis |
|---|---|---|
| `None` | `false` (Default) | kein Mirror |
| `None` | `true` | Mirror (global an) |
| `True` | `false` | Mirror (per-Write an) |
| `False` | `true` | **kein** Mirror (per-Write aus, übersteuert global) |

### 3.1 Fail-safe: ohne gepflegte DB bleibt der Mirror aus
Der Mirror ist optional und darf den primären Write **niemals** gefährden. Ist
die homelab-Postgres **nicht konfiguriert** (keine `HOMELAB_POSTGRES_*` und
keine PG-`HOMELAB_DATABASE_URL`) oder **nicht erreichbar**, bleibt der Mirror
**einfach aus**:

- `sql_mirror_available() -> bool` prüft Konfiguration und optional per Ping
  (`SELECT 1`) die Erreichbarkeit.
- `_resolve_mirror_sql(...)` liefert dann **immer `False`** — unabhängig von
  ENV oder `mirror_sql=True`.
- **Kein Fehler**; einmalig pro Prozess eine Warnung („SQL-Mirror übersprungen:
  keine Postgres konfiguriert/erreichbar").
- Der primäre Delta/S3-Write läuft normal weiter.
- Der Capability-Fall (`binary` + `mirror_sql=True`) wirft dagegen weiterhin
  `ValueError` (Programmierfehler).
- Status: CLI `homelab sql-mirror status` (konfiguriert / erreichbar / aktiviert).

### 3.2 Metadaten im Dataset
Zusätzlich transparent in `_metadata.json` (Branch-Ebene) und `_dataset.json`:

```jsonc
{
  "dataset": {
    "uuid": "…",
    "format": "delta",
    "owner": "alice",                 // NEU: Owner auch auf Dataset-Ebene
    "sql_mirror": {
      "enabled": true,
      "schema": "public",
      "table": "hm_mirror_<uuid>__main",
      "last_synced": "2026-…",
      "last_error": null
    }
  }
}
```
Lesepfade (Frontend, Dritte) erkennen so ohne DB-Zugriff, ob/welche Tabelle
existiert.

## 4. Modus-Semantik (Delta → SQL)

Gilt für Mirror **und** direkten SQL-Storage:

| Modus | Verhalten |
|---|---|
| `overwrite` | `TRUNCATE TABLE` + `INSERT` (Schema wird geprüft) |
| `overwrite_schema=True` | `DROP TABLE` + `CREATE TABLE` (neues Schema) + `INSERT` |
| `append` | `INSERT`; unbekannte Spalten → Fehler, außer `merge_schema` |
| `merge_schema=True` | fehlende Spalten per `ALTER TABLE ADD COLUMN` ergänzen, dann `INSERT` |
| `replace_where="<predicate>"` | `DELETE FROM t WHERE <predicate>` + `INSERT` |
| `incremental` (Read-Konzept) | Mirror schreibt immer den vollen Übergebewert; kein Sonderfall |

Alles in **einer Transaktion** pro `write()`: Auto-Create/ALTER + Daten.

## 5. Auto-Tabellenerstellung & Typmapping

Tabelle wird bei Bedarf aus dem Arrow-/Pandas-Schema erzeugt:

| Arrow/Pandas | Postgres |
|---|---|
| `int8/16/32/64` | `smallint/int/integer/bigint` |
| `float32/float64` | `real/double precision` |
| `bool` | `boolean` |
| `string/object` | `text` |
| `timestamp[ns/tz]` | `timestamptz` |
| `date32` | `date` |
| `decimal128` | `numeric(p,s)` |
| `list/struct` | `jsonb` |
| `binary` | `bytea` |

Schreiben performant via `COPY … FROM STDIN WITH (FORMAT csv)` (pandas
`to_csv` in `StringIO`) oder `psycopg2.extras.execute_values` als Fallback.
`NaN`/`NaT` → `NULL`.

## 6. Fehler-/Konsistenzmodell

Bei Mirror und direktem SQL-Storage gilt: S3-Delta (sofern vorhanden) ist die
**Quelle der Wahrheit**, SQL ist ein Spiegel. Ein Mirror-Fehler darf den
primären Write nicht kaputt machen:

0. **Verfügbarkeits-Check**: Ohne gepflegte/erreichbare DB wird der Mirror gar
   nicht erst versucht (siehe 3.1) — Write läuft normal durch.
1. Delta/S3-Write zuerst (muss gelingen).
2. Mirror-Write danach; Fehler werden in Katalog + `sql_mirror.last_error`
   festgehalten (Write gilt trotzdem als erfolgreich).
3. Recovery: `Dataset.sync_sql()` bzw. CLI `homelab dataset sync-sql <name>`
   baut den Mirror aus dem Delta-Stand neu auf (idempotent, `overwrite`).

Beim **direkten SQL-Storage** ist die DB die einzige Quelle; dort ist ein
Fehler ein harter Fehler (kein Fallback).

## 7. Blobs/Files in PostgreSQL — bewusst nicht

Kann PostgreSQL Blobs? **Ja, technisch schon** (`bytea` bis ~1 GB pro Wert via
TOAST; `pg_largeobject`/`lo_import`/`lo_export` als Streaming-Variante bis
~4 TB), aber genau das **wollen wir nicht**:

- Blobs in der DB sprengen Dump-/Backup-Größen, WAL-Volumen und Vakuum-Last.
- Der Tabellen-Spiegel soll sauber und query-bar sein — kein zweiter,
  schlechterer Object-Store.
- Große Dateien gehören weiterhin in S3/MinIO.

**Entscheidung:** In der Postgres landen ausschließlich tabellarische Daten.
`binary`-Datasets werden **nicht** unterstützt (Capability `False`) — weder über
Mirror noch über den direkten SQL-Storage.

## 8. Direkter SQL-Storage (Postgres als primärer Storage)

### 8.1 Backend
Neues Storage-Backend `postgres` (Alias `sql`), ausgewählt über
`HOMELAB_STORAGE_BACKEND=postgres`. Es reiht sich in die Factory ein:
[`_resolve_backend()`](homelab/src/homelab/storage/factory.py:15) und
[`get_storage()`](homelab/src/homelab/storage/factory.py:70) bekommen einen
`postgres`-Zweig, der `PostgresStorage` liefert. Kein S3, kein lokaler
Object-Cache — die Daten liegen ausschließlich in der DB.

- Neue Klasse `PostgresStorage` in
  `homelab/src/homelab/storage_backends/postgres.py`.
- `object_storage_available("postgres")` prüft, ob die homelab-PG konfiguriert
  ist (analog zu [`object_storage_available()`](homelab/src/homelab/storage/factory.py:41)).
- `HOMELAB_STORAGE_MODE` (local/hybrid/external) ist hier **irrelevant**;
  der SQL-Storage ist DB-only.

### 8.2 Format
Neues tabellarisches Dataset-Format `sql`:
- Neue Klasse `SqlFormat` in `homelab/src/homelab/dataset_formats/sql.py`,
  registriert in [`FORMAT_REGISTRY`](homelab/src/homelab/dataset_formats/__init__.py:10).
- `supports_sql_mirror = False` (ein natives SQL-Dataset braucht keinen Mirror).
- `read()`/`write()` delegieren an den gemeinsamen `PostgresTableStore` mit dem
  Storage-Präfix `hm_store_`.

### 8.3 Präfix & Abgrenzung zum Mirror
- Storage-Präfix `HOMELAB_SQL_STORAGE_PREFIX` (Default `hm_store_`),
  Datentabelle `hm_store_<uuid>__<branch>`, Katalog `hm_store_metadata`.
- **Zwingend verschieden** vom Mirror-Präfix `hm_mirror_`, damit sich beide
  Konzepte technisch nie überschreiben.

### 8.4 Verhalten
- Modus-Semantik und Typmapping identisch zu Kapitel 4/5 (gemeinsamer Kern).
- `Dataset.delete()` → `DROP TABLE` (Storage-Katalog).
- Fail-safe: Ist die DB nicht konfiguriert/erreichbar, ist der SQL-Storage
  nicht nutzbar → `object_storage_available("postgres") == False`; Dataset-Init
  fällt auf `local-only` zurück bzw. meldet klar, dass das Backend fehlt.

### 8.5 Frontend
- `PROVIDERS` in [`services/datasets.py`](homelab-frontend/src/homelab_frontend/services/datasets.py:31)
  um `"postgres"` erweitern, damit Datasets gelistet/durchsucht werden können.
- Neuer Provider-Pfad für Listing/Browsing über den `hm_store_`-Katalog.
- Löschen über den `postgres`-Provider droppt die `hm_store_`-Tabellen.

## 9. Frontend: Datasets löschen (Owner & Admins) inkl. Tabellen

Aktuell haben [`storage_bucket_delete`](homelab-frontend/src/homelab_frontend/app.py:1122)
und [`storage_dataset_branches_delete`](homelab-frontend/src/homelab_frontend/app.py:1202)
**keine** Berechtigungsprüfung. Notwendig:

1. **Berechtigung**: Löschen erlaubt, wenn `is_admin(user)` **oder**
   `user.name == dataset_owner`. Owner auf Dataset-Ebene in `_dataset.json`
   pflegen (siehe 3.2).
   - Neue Helper `_can_delete_dataset(request, dataset_id) -> bool` und
     `_can_delete_branch(request, dataset_id, branch) -> bool`.
   - Bei Ablehnung `HTTPException(403)`.
2. **Tabellen mitlöschen**:
   - Neuer Frontend-Service `services/sql_tables.py` (nutzt
     [`PostgresClient`](homelab/src/homelab/connect/postgres/client.py:11),
     wie bereits in [`services/homelab_api.py`](homelab-frontend/src/homelab_frontend/services/homelab_api.py:285)).
   - `drop_dataset_tables(dataset_uuid, prefix)` → liest `<prefix>metadata` und
     `DROP TABLE IF EXISTS <schema>.<table> CASCADE`.
   - Präfix-Auswahl: für S3-Provider (`minio`/`seaweedfs`/`seafile`) `hm_mirror_`,
     für den `postgres`-Provider `hm_store_`.
   - `drop_branch_table(dataset_uuid, branch, prefix)` analog.
   - In [`delete_bucket_datasets()`](homelab-frontend/src/homelab_frontend/services/datasets.py:1331)
     und [`delete_dataset_branches()`](homelab-frontend/src/homelab_frontend/services/datasets.py:1362)
     nach erfolgreichem Delete aufrufen; Fehler wie gehabt sammeln.
   - Prüft die Verfügbarkeit; ohne DB wird der Tabellen-Drop **übersprungen**
     (kein Fehler) — der eigentliche Delete läuft trotzdem durch.
   - Katalogzeilen mit entfernen; Cache-Refresh bleibt bestehen.
3. **UI**: Auf [`storage_dataset.html`](homelab-frontend/src/homelab_frontend/templates/storage_dataset.html:1)
   ein Badge „SQL-Tabelle: <name> / <schema> / <prefix>" (nur wenn vorhanden).
   Lösch-Buttons nur rendern, wenn der User Owner/Admin ist.

## 10. Konfiguration (ENV)

| Variable | Default | Zweck |
|---|---|---|
| `HOMELAB_STORAGE_BACKEND` | `minio` | u. a. `postgres` (=`sql`) für **direkten SQL-Storage** |
| `HOMELAB_SQL_STORAGE_PREFIX` | `hm_store_` | Präfix für direkte SQL-Storage-Tabellen + `<prefix>metadata` |
| `HOMELAB_SQL_MIRROR_ENABLED` | `false` | globaler Default (an/aus); per-Write-Flag `mirror_sql` übersteuert in beide Richtungen |
| `HOMELAB_SQL_MIRROR_PREFIX` | `hm_mirror_` | Präfix für **alle** Mirror-Objekte (Datentabellen + `<prefix>metadata`) |
| `HOMELAB_SQL_MIRROR_SCHEMA` | `public` | Ziel-Schema (optional isolierbar) |
| `HOMELAB_POSTGRES_{HOST,PORT,DATABASE,USERNAME,PASSWORD,SSLMODE}` | – | **bestehende** homelab-PG-Verbindung |

**Bestehende homelab-Postgres nutzen** (kein neuer DB-Server, keine neuen
Credentials): Sowohl Mirror als auch direkter SQL-Storage greifen über
[`PostgresClient`](homelab/src/homelab/connect/postgres/client.py:11) auf
**dieselbe** Datenbank zu, die Registry und Pipelines nutzen
(`HOMELAB_POSTGRES_*`, DB `homelab`, Defaults Host `postgres`/DB `homelab`).

- Die eindeutigen Präfixe trennen beide Konzepte voneinander **und** von den
  bestehenden Tabellen (`homelab_dataset_registry_*`, Pipeline-Tabellen).
- Katalog-/Metadaten-Tabellen folgen jeweils dem eigenen Präfix.
- **Fallback**: Ist nur `HOMELAB_DATABASE_URL` gesetzt (z. B. im Frontend),
  parst [`PostgresClient`](homelab/src/homelab/connect/postgres/client.py:11)
  diese (`postgresql+asyncpg://…` → `postgresql://…`) und leitet die diskreten
  `HOMELAB_POSTGRES_*` daraus ab.
- **Fail-safe**: Fehlen die PG-ENV ganz oder ist die DB nicht erreichbar,
  bleiben Mirror **und** direkter SQL-Storage aus (siehe 3.1). Ein gesetztes
  `HOMELAB_SQL_MIRROR_ENABLED=true` aktiviert nichts ohne gepflegte DB.

## 11. Konkreter Implementierungsplan (Phasen)

### Phase 1 — Gemeinsamer Tabellen-Kern
- Neu: `homelab/src/homelab/sql_storage/__init__.py`,
  `homelab/src/homelab/sql_storage/table_store.py`.
  - Klasse `PostgresTableStore(prefix, client)` mit
    `table_name(uuid, branch)`, `ensure_catalog()`, `ensure_table(...)`,
    `write(arrow_table, mode, merge_schema, overwrite_schema, replace_where)`,
    `drop_dataset(uuid)`, `drop_branch(uuid, branch)`, `sync_from_delta(dataset)`.
  - Typmapping-Helper `arrow_type_to_pg(pa.DataType)`.
  - `supports_sql_mirror`-Capability auf
    [`DatasetFormat`](homelab/src/homelab/dataset_formats/base.py:6).
- Erweitern: [`PostgresClient`](homelab/src/homelab/connect/postgres/client.py:11)
  um `transaction()`, `copy_from(...)`, `execute_values(...)`, `quote_ident(...)`
  sowie den `HOMELAB_DATABASE_URL`-Fallback. Der Kern nutzt die **bestehende
  homelab-PG**.

### Phase 2 — SQL-Mirror
- [`DeltaFormat`](homelab/src/homelab/dataset_formats/delta.py:42):
  `supports_sql_mirror = True`.
- [`Dataset.write()`](homelab/src/homelab/dataset.py:374): Parameter
  `mirror_sql: bool | None = None`; nach erfolgreichem Backend-Write Mirror
  anstoßen (aus dem übergebenen `df`, unabhängig vom `storage_mode`).
  Aktivierung über `_resolve_mirror_sql(mirror_sql, format_backend)`
  (per-Write-Flag > ENV > Default off). Bei `mirror_sql=True` ohne Capability
  → `ValueError`. **Verfügbarkeits-Gate** (siehe 3.1).
- [`Dataset.delete()`](homelab/src/homelab/dataset.py:392): zusätzlich
  `drop_dataset(uuid)` (Mirror-Katalog).
- Metadaten in [`_sync_meta()`](homelab/src/homelab/dataset.py:224):
  `sql_mirror`-Block + `owner` auf Dataset-Ebene; `_persist_dataset_metadata()`
  mitziehen.
- Neue Methoden: `Dataset.sql_table_name`, `Dataset.sync_sql()`,
  `Dataset.drop_sql_table(branch=None)`.
- CLI: `homelab dataset sync-sql <name>`, `homelab sql-mirror status` in
  [`cli.py`](homelab/src/homelab/cli.py:1).

### Phase 3 — Direkter SQL-Storage
- Neu: `homelab/src/homelab/storage_backends/postgres.py` (`PostgresStorage`).
- [`storage/factory.py`](homelab/src/homelab/storage/factory.py:15): `postgres`
  in `_resolve_backend`/`get_storage`/`object_storage_available`.
- Neu: `homelab/src/homelab/dataset_formats/sql.py` (`SqlFormat`,
  `supports_sql_mirror=False`), registriert in
  [`FORMAT_REGISTRY`](homelab/src/homelab/dataset_formats/__init__.py:10).
- `Dataset`-Konstruktor: `fmt="sql"` + `HOMELAB_STORAGE_BACKEND=postgres`
  verdrahten; `delete()`/`exists()` über den Storage-Katalog (`hm_store_`).

### Phase 4 — Frontend
- `services/sql_tables.py`: `drop_dataset_tables()`, `drop_branch_table()`
  (präfix-parametrisiert, Verfügbarkeits-Check).
- `services/datasets.py`: `PROVIDERS` um `postgres` erweitern; Delete-Aufrufe
  ergänzen (Präfix je Provider).
- `app.py`: Berechtigungs-Helper + 403-Prüfung in beiden Delete-Endpunkten.
- `storage_dataset.html`: SQL-Badge + bedingte Lösch-Buttons.

### Phase 5 — Tests & Doku
- Unit-Tests: Typmapping, Modus-Semantik (append/overwrite/replace_where/merge),
  Tabellennamen-Kürzung, `drop_dataset`, Präfix-Trennung mirror vs. storage.
- Negativtest: `mirror_sql=True` bei Format `binary` → `ValueError`, keine DB-Zugriffe.
- Fail-safe-Test: ohne PG-Konfig/erreichbare DB bleibt der Mirror aus (auch bei
  `mirror_sql=True`/`HOMELAB_SQL_MIRROR_ENABLED=true`), der Write gelingt.
- Integrationstest gegen PG (docker-compose), inkl. direktem SQL-Storage.
- Frontend-Tests: Permission-Gates, Tabellen-Drop-Aufruf gemockt.
- Doku aktualisieren: `homelab/docs/storage-layer.md` (neues Backend
  `postgres` neben minio/seaweedfs/seafile/local), `homelab/docs/API.md`.

## 12. Betroffene Dateien (Übersicht)

- `homelab/src/homelab/sql_storage/table_store.py` (neu)
- `homelab/src/homelab/connect/postgres/client.py`
- `homelab/src/homelab/storage_backends/postgres.py` (neu)
- `homelab/src/homelab/storage/factory.py`
- `homelab/src/homelab/dataset_formats/base.py`
- `homelab/src/homelab/dataset_formats/sql.py` (neu)
- `homelab/src/homelab/dataset_formats/delta.py`
- `homelab/src/homelab/dataset_formats/__init__.py`
- `homelab/src/homelab/dataset.py`
- `homelab/src/homelab/cli.py`
- `homelab/tests/test_sql_storage.py` (neu)
- `homelab-frontend/src/homelab_frontend/services/sql_tables.py` (neu)
- `homelab-frontend/src/homelab_frontend/services/datasets.py`
- `homelab-frontend/src/homelab_frontend/app.py`
- `homelab-frontend/src/homelab_frontend/templates/storage_dataset.html`
- `homelab-frontend/tests/test_sql_tables_delete.py` (neu)

## 13. Offene Entscheidungen / Risiken

1. **Tabelle pro Branch vs. pro Dataset (+ `_branch`-Spalte)** — Empfehlung:
   pro Branch (siehe 2.1).
2. **Externe SQL-Schreibzugriffe**: Tabellen nur lesend freigeben
   (Read-only-Rolle) — sonst Drift. Empfehlung: Read-only (Ausnahme: direkter
   SQL-Storage, dort ist die DB die Quelle).
3. **`parquet-sql-service`**: wird für gespiegelte/native Tabellen obsolet; als
   Fallback für nicht-gemirrorte Datasets behalten oder später ablösen.
4. **Schema-Drift** bei `append` mit `merge_schema=False`: Verhalten wie Delta
   (Fehler) — bewusst streng halten.
5. **Formatwahl beim SQL-Storage**: eigenes Format `sql` vs. Wiederverwendung
   von `delta`-Semantik — Empfehlung: eigenes Format `sql` (klar getrennt).

## 14. Kurzfazit

Zwei getrennte Features teilen sich einen Tabellen-Kern und die bestehende
homelab-Postgres:

- **SQL-Mirror (additiv):** `Dataset.write(mirror_sql=…)` bzw. globales
  `HOMELAB_SQL_MIRROR_ENABLED`, Präfix `hm_mirror_`, Fail-safe aus wenn DB fehlt.
- **Direkter SQL-Storage (primär):** `HOMELAB_STORAGE_BACKEND=postgres` +
  `fmt="sql"`, Präfix `hm_store_`, Daten nur in der DB.

In die Postgres gelangen **ausschließlich tabellarische Daten**; `binary`
unterstützt nichts davon. Löschen im Frontend (Owner/Admin) entfernt die
jeweiligen Tabellen (präfix-abhängig) mit.
