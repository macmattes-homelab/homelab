import re

from influxdb import DataFrameClient as _RawDataFrameClient
from influxdb import InfluxDBClient

from homelab.connect.config.manager import get_env

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _escape_identifier(name: str) -> str:
    """Validiert einen InfluxQL-Identifier (Measurement, Tag-/Field-Key)."""
    if not _IDENTIFIER_RE.match(name):
        raise ValueError(f"Ungültiger InfluxDB-Identifier: {name!r}")
    return name


def _escape_value(value: object) -> str:
    """Escaped einen String-Wert für InfluxQL-Single-Quotes."""
    return str(value).replace("\\", "\\\\").replace("'", "\\'")


class InfluxClient:
    def __init__(self):
        host = get_env("HOMELAB_INFLUXDB_HOST")
        port_raw = get_env("HOMELAB_INFLUXDB_PORT")
        database = get_env("HOMELAB_INFLUXDB_DATABASE")
        username = get_env("HOMELAB_INFLUXDB_USERNAME")
        password = get_env("HOMELAB_INFLUXDB_PASSWORD")

        missing = [
            name
            for name, value in (
                ("HOMELAB_INFLUXDB_HOST", host),
                ("HOMELAB_INFLUXDB_PORT", port_raw),
                ("HOMELAB_INFLUXDB_DATABASE", database),
            )
            if not value
        ]
        if missing:
            raise OSError(
                "InfluxDB Konfiguration fehlt: "
                + ", ".join(missing)
                + ". Setze die ENV-Variablen oder hinterlege sie im Vault."
            )

        try:
            port = int(port_raw)
        except (TypeError, ValueError) as exc:
            raise OSError(
                f"HOMELAB_INFLUXDB_PORT muss eine Zahl sein, erhalten: {port_raw!r}"
            ) from exc

        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.database = database

        # Direktes Paket‑Client für Patchbarkeit in Tests
        self.client = InfluxDBClient(
            host=self.host,
            port=self.port,
            username=self.username,
            password=self.password,
            database=self.database,
        )

    def query(self, query: str) -> list[dict]:
        """
        Führt eine InfluxQL-Abfrage aus und gibt eine Liste von Punkt-Dicts zurück.
        """
        result = self.client.query(query)
        return list(result.get_points())

    def write_points(self, points: list) -> None:
        """
        Schreibt eine Liste von Datenpunkten in die Datenbank.
        """
        self.client.write_points(points)

    def query_raw(self, query: str):
        """
        Führt eine InfluxQL-Abfrage aus und gibt das rohe ResultSet zurück.
        """
        return self.client.query(query)

    def get_points(
        self,
        measurement: str,
        tags: dict | None = None,
        fields: list | None = None,
        start: str | None = None,
        end: str | None = None,
        limit: int | None = None,
    ) -> list[dict]:
        """
        Komfort-Methode: SELECT ... FROM ... mit Tag-, Zeit- und Limit-Filtern.
        """
        clauses = []
        if tags:
            for k, v in tags.items():
                clauses.append(f'"{_escape_identifier(k)}" = \'{_escape_value(v)}\'')
        if start:
            clauses.append(f"time >= '{_escape_value(start)}'")
        if end:
            clauses.append(f"time <= '{_escape_value(end)}'")
        where = " AND ".join(clauses)

        fields_clause = ", ".join(f'"{_escape_identifier(f)}"' for f in fields) if fields else "*"
        q = f'SELECT {fields_clause} FROM "{_escape_identifier(measurement)}"'  # Identifier via _escape_identifier validiert, Werte via _escape_value escaped
        if where:
            q += f" WHERE {where}"
        if limit:
            q += f" LIMIT {limit}"

        return self.query(q)

    def get_last_point(
        self,
        measurement: str,
        tags: dict | None = None,
        field: str | None = None,
    ) -> dict:
        """
        Holt den letzten Datenpunkt einer Messreihe.
        """
        fields_clause = f'"{_escape_identifier(field)}"' if field else "*"
        clauses = []
        if tags:
            for k, v in tags.items():
                clauses.append(f'"{_escape_identifier(k)}" = \'{_escape_value(v)}\'')
        where = " AND ".join(clauses)

        q = f'SELECT {fields_clause} FROM "{_escape_identifier(measurement)}"'  # Identifier via _escape_identifier validiert, Werte via _escape_value escaped
        if where:
            q += f" WHERE {where}"
        q += " ORDER BY time DESC LIMIT 1"

        pts = self.query(q)
        return pts[0] if pts else {}

    def list_measurements(self) -> list[str]:
        """
        Listet alle verfügbaren Messreihen in der Datenbank auf.
        """
        measurements = self.client.get_list_measurements()
        return [m["name"] for m in measurements]

    def drop_measurement(self, measurement: str) -> None:
        """
        Löscht eine gesamte Messreihe aus der Datenbank.
        """
        self.client.drop_measurement(measurement)

    def create_database(self, name: str) -> None:
        """
        Legt eine neue Datenbank an.
        """
        self.client.create_database(name)

    def drop_database(self, name: str) -> None:
        """
        Löscht eine Datenbank.
        """
        self.client.drop_database(name)

    def get_list_database(self) -> list[str]:
        """
        Listet alle Datenbanken auf.
        """
        dbs = self.client.get_list_database()
        return [db["name"] for db in dbs]

    def switch_database(self, database: str) -> None:
        """
        Wechselt das Datenbank-Kontext.
        """
        self.client.switch_database(database)
        self.database = database

    def create_retention_policy(
        self,
        name: str,
        duration: str,
        replication: int,
        database: str | None = None,
        default: bool = False,
        shard_duration: str = "0s",
    ) -> None:
        """
        Legt eine neue Retention Policy an.
        """
        self.client.create_retention_policy(
            name,
            duration,
            replication,
            database=database or self.database,
            default=default,
            shard_duration=shard_duration,
        )

    def alter_retention_policy(
        self,
        name: str,
        database: str | None = None,
        duration: str | None = None,
        replication: int | None = None,
        default: bool | None = None,
        shard_duration: str | None = None,
    ) -> None:
        """
        Ändert eine bestehende Retention Policy.
        """
        self.client.alter_retention_policy(
            name,
            database=database or self.database,
            duration=duration,
            replication=replication,
            default=default,
            shard_duration=shard_duration,
        )

    def drop_retention_policy(self, name: str, database: str | None = None) -> None:
        """
        Löscht eine Retention Policy.
        """
        self.client.drop_retention_policy(name, database or self.database)

    def get_list_retention_policies(self, database: str | None = None) -> list[dict]:
        """
        Listet alle Retention Policies auf.
        """
        return self.client.get_list_retention_policies(database or self.database)

    def create_continuous_query(
        self,
        name: str,
        select: str,
        database: str | None = None,
        resample_opts: dict | None = None,
    ) -> None:
        """
        Legt eine neue Continuous Query an.
        """
        self.client.create_continuous_query(
            name,
            select,
            database=database or self.database,
            resample_opts=resample_opts,
        )

    def drop_continuous_query(self, name: str, database: str | None = None) -> None:
        """
        Löscht eine Continuous Query.
        """
        self.client.drop_continuous_query(name, database or self.database)

    def get_list_continuous_queries(self) -> list[dict]:
        """
        Listet alle Continuous Queries auf.
        """
        return self.client.get_list_continuous_queries()

    def create_user(self, username: str, password: str, admin: bool = False) -> None:
        """
        Legt einen neuen Benutzer an.
        """
        self.client.create_user(username, password, admin=admin)

    def drop_user(self, username: str) -> None:
        """
        Löscht einen Benutzer.
        """
        self.client.drop_user(username)

    def get_list_users(self) -> list[dict]:
        """
        Listet alle Benutzer auf.
        """
        return self.client.get_list_users()

    def get_list_privileges(self, username: str) -> list[dict]:
        """
        Listet die Privilegien eines Benutzers.
        """
        return self.client.get_list_privileges(username)

    def grant_privilege(self, privilege: str, database: str, username: str) -> None:
        """
        Vergibt Lese/Schreibrechte auf eine Datenbank.
        """
        self.client.grant_privilege(privilege, database, username)

    def grant_admin_privileges(self, username: str) -> None:
        """
        Vergibt Admin-Rechte.
        """
        self.client.grant_admin_privileges(username)

    def delete_series(
        self,
        database: str | None = None,
        measurement: str | None = None,
        tags: dict | None = None,
    ) -> None:
        """
        Löscht Serien (Messreihen) aus der Datenbank.
        """
        self.client.delete_series(
            database=database or self.database,
            measurement=measurement,
            tags=tags,
        )

    def get_list_series(
        self,
        database: str | None = None,
        measurement: str | None = None,
        tags: dict | None = None,
    ) -> list[dict]:
        """
        Listet Serien (Messreihen) auf.
        """
        return self.client.get_list_series(
            database=database or self.database,
            measurement=measurement,
            tags=tags,
        )

    def ping(self) -> str:
        """
        Prüft die Verbindung und gibt die InfluxDB-Version zurück.
        """
        return self.client.ping()

    def switch_user(self, username: str, password: str) -> None:
        """
        Wechselt die Credentials zur Laufzeit.
        """
        self.client.switch_user(username, password)

    @staticmethod
    def from_dsn(dsn: str, **kwargs):
        """
        Erstellt einen InfluxClient direkt aus einem DSN-String.
        """
        raw = InfluxDBClient.from_dsn(dsn, **kwargs)
        obj = InfluxClient.__new__(InfluxClient)
        obj.client = raw
        return obj

    def close(self) -> None:
        """
        Schliesst die Verbindung zum InfluxDB-Client.
        """
        self.client.close()


class DataFrameClient(InfluxClient):
    def __init__(self):
        super().__init__()
        # Ersetze den Client durch den DataFrameClient
        self.client = _RawDataFrameClient(
            host=self.host,
            port=self.port,
            username=self.username,
            password=self.password,
            database=self.database,
        )

    def query(self, query: str):
        """
        Führt eine InfluxQL-Abfrage aus und gibt die Ergebnisse als Pandas DataFrame zurück.
        """
        return self.client.query(query)

    def write_points(self, points, protocol='json'):
        """
        Schreibt Datenpunkte in die Datenbank. Akzeptiert Pandas DataFrames oder Listen.
        """
        self.client.write_points(points, protocol=protocol)

    # Alle geerbten Methoden verhalten sich wie bei InfluxClient, nur dass query/write mit DataFrameClient arbeiten.
