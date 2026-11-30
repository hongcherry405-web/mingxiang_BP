"""Private PostgreSQL archive of validated, site-assigned hourly data."""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4


@dataclass
class ArchivedSource:
    filename: str
    site: str
    headers: list
    rows: dict
    quality: dict


class ArchiveError(RuntimeError):
    pass


class ReplayArchive:
    def __init__(self, dsn, code):
        import psycopg

        self.connect = psycopg.connect
        self.database_error = psycopg.Error
        self.dsn = dsn
        self.code = code

    @contextmanager
    def _connect(self):
        try:
            with self.connect(self.dsn, connect_timeout=5, options="-c statement_timeout=15000") as db:
                yield db
        except self.database_error:
            raise ArchiveError("時序資料庫無法使用") from None

    def initialize(self):
        with self._connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS agent_replay_sources (
                    id text PRIMARY KEY, filename text NOT NULL, site text NOT NULL,
                    starts_at timestamp NOT NULL, ends_at timestamp NOT NULL,
                    payload jsonb NOT NULL, active boolean NOT NULL DEFAULT true,
                    created_at timestamptz NOT NULL DEFAULT now()
                )
            """)

    def save(self, source, fingerprint):
        from psycopg.types.json import Jsonb

        key = uuid4().hex
        payload = Jsonb({"headers": source.headers,
                         "rows": {t.isoformat(): row for t, row in source.rows.items()},
                         "quality": source.quality, "fingerprint": fingerprint})
        with self._connect() as db:
            # Serialize concurrent duplicate submissions for this content and site.
            db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{source.site}:{fingerprint}",))
            prior = db.execute("""
                SELECT id FROM agent_replay_sources
                WHERE active AND site = %s AND payload->>'fingerprint' = %s LIMIT 1
            """, (source.site, fingerprint)).fetchone()
            if prior:
                return prior[0]
            db.execute("""
                INSERT INTO agent_replay_sources (id, filename, site, starts_at, ends_at, payload)
                VALUES (%s, %s, %s, %s, %s, %s)
            """, (key, source.filename, source.site, min(source.rows), max(source.rows), payload))
        return key

    def list(self):
        with self._connect() as db:
            items = db.execute("""
                SELECT id, filename, site, starts_at, ends_at
                FROM agent_replay_sources WHERE active
                ORDER BY created_at DESC LIMIT 200
            """).fetchall()
        return [{"id": key, "filename": filename, "site": site,
                 "start": start.date().isoformat(), "end": end.date().isoformat()}
                for key, filename, site, start, end in items]

    def load(self, key):
        with self._connect() as db:
            row = db.execute("""
                SELECT filename, site, payload FROM agent_replay_sources WHERE id = %s AND active
            """, (key,)).fetchone()
        if row is None:
            return None
        filename, site, payload = row
        rows = {datetime.fromisoformat(t): values for t, values in payload["rows"].items()}
        return ArchivedSource(filename, site, payload["headers"], rows, payload["quality"])
