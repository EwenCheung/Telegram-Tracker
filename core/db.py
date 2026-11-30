"""Database seam: one interface, two adapters (SQLite locally, Postgres on Render).

Modules write SQL with '?' placeholders and get rows that support row['column'].
"""
import os
import sqlite3
from datetime import datetime
from typing import Optional


class Database:
    """execute(sql, params) -> cursor; commit(); apply_schema(sql) runs a module's CREATE ... IF NOT EXISTS script."""

    _placeholder = '?'

    def __init__(self, connection):
        self._conn = connection

    def execute(self, sql: str, params=()):
        if self._placeholder != '?':
            sql = sql.replace('?', self._placeholder)
        return self._conn.execute(sql, params)

    def commit(self):
        self._conn.commit()

    def apply_schema(self, sql: str):
        raise NotImplementedError


class SQLiteDatabase(Database):

    def __init__(self, path: str):
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        super().__init__(conn)

    def apply_schema(self, sql: str):
        self._conn.executescript(sql)


class PostgresDatabase(Database):

    _placeholder = '%s'

    def __init__(self, url: str):
        import psycopg
        from psycopg.rows import dict_row
        super().__init__(psycopg.connect(url, row_factory=dict_row))

    def apply_schema(self, sql: str):
        self._conn.execute(sql)  # no params: psycopg allows several statements
        self.commit()


def connect() -> Database:
    """DB_TYPE=sqlite (default, DB_PATH) or postgres (DATABASE_URL)."""
    db_type = os.getenv('DB_TYPE', 'sqlite').lower()
    if db_type == 'sqlite':
        return SQLiteDatabase(os.getenv('DB_PATH', 'database.sqlite'))
    if db_type == 'postgres':
        return PostgresDatabase(os.environ['DATABASE_URL'])
    raise ValueError(f'Unknown DB_TYPE: {db_type} (use sqlite or postgres)')


def to_datetime(value) -> Optional[datetime]:
    """DB value -> aware datetime in local time. SQLite returns ISO strings, Postgres returns datetimes."""
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.astimezone()
