"""SQLite storage. One connection per thread, WAL mode, plain SQL."""
import json
import sqlite3
import threading
import time

from .config import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE COLLATE NOCASE, name TEXT NOT NULL,
  password_hash TEXT, role TEXT NOT NULL DEFAULT 'member', disabled INTEGER NOT NULL DEFAULT 0,
  oidc_iss TEXT, oidc_sub TEXT, created REAL NOT NULL, UNIQUE(oidc_iss, oidc_sub));
CREATE TABLE IF NOT EXISTS sessions(
  id INTEGER PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, label TEXT NOT NULL, created REAL NOT NULL, last_seen REAL NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS device_codes(
  device_hash TEXT PRIMARY KEY, user_code TEXT NOT NULL UNIQUE, label TEXT NOT NULL,
  user_id INTEGER REFERENCES users(id) ON DELETE CASCADE, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS recordings(
  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL, status TEXT NOT NULL, stage TEXT NOT NULL DEFAULT '', progress REAL NOT NULL DEFAULT 0,
  error TEXT, source TEXT NOT NULL, duration REAL, width INTEGER, height INTEGER,
  crop TEXT, events TEXT, transcript TEXT, doc TEXT, rev INTEGER NOT NULL DEFAULT 0, video_rev INTEGER NOT NULL DEFAULT 0,
  share_token TEXT UNIQUE, created REAL NOT NULL, updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS recordings_user ON recordings(user_id, created DESC);
CREATE TABLE IF NOT EXISTS push_subs(
  endpoint TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  p256dh TEXT NOT NULL, auth TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS notifications(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  recording_id TEXT, kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
  read INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS problems(
  id INTEGER PRIMARY KEY, app TEXT NOT NULL, version TEXT NOT NULL, system TEXT NOT NULL DEFAULT '', message TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '', count INTEGER NOT NULL DEFAULT 1, first REAL NOT NULL, last REAL NOT NULL);
CREATE TABLE IF NOT EXISTS backups(
  recording_id TEXT NOT NULL, name TEXT NOT NULL, drive_id TEXT NOT NULL, md5 TEXT NOT NULL DEFAULT '',
  size INTEGER NOT NULL DEFAULT 0, sig TEXT NOT NULL DEFAULT '', away INTEGER NOT NULL DEFAULT 0, updated REAL NOT NULL,
  PRIMARY KEY(recording_id, name));
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

_local = threading.local()


def conn() -> sqlite3.Connection:
    path = str(config.data_dir / "showhow.db")
    if getattr(_local, "path", None) != path:
        config.rec_dir.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(path, timeout=15, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA synchronous=NORMAL")
        _local.c, _local.path = c, path
    return _local.c


def init() -> None:
    conn().executescript(SCHEMA)
    for table, column, kind in (("users", "email_notify", "INTEGER NOT NULL DEFAULT 0"), ("recordings", "eta", "REAL"),
                                ("recordings", "origin", "TEXT")):
        if not any(c["name"] == column for c in rows(f"PRAGMA table_info({table})")):
            run(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")


def one(sql: str, *args) -> dict | None:
    row = conn().execute(sql, args).fetchone()
    return dict(row) if row else None


def rows(sql: str, *args) -> list[dict]:
    return [dict(r) for r in conn().execute(sql, args).fetchall()]


def run(sql: str, *args) -> sqlite3.Cursor:
    return conn().execute(sql, args)


def update(rec_id: str, **fields) -> None:
    fields["updated"] = time.time()
    for k in ("crop", "events", "transcript", "doc", "origin"):
        if k in fields and fields[k] is not None and not isinstance(fields[k], str):
            fields[k] = json.dumps(fields[k])
    sets = ", ".join(f"{k}=?" for k in fields)
    run(f"UPDATE recordings SET {sets} WHERE id=?", *fields.values(), rec_id)


def get_setting(key: str, default=None):
    row = one("SELECT value FROM settings WHERE key=?", key)
    return json.loads(row["value"]) if row else default


def set_setting(key: str, value) -> None:
    run("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        key, json.dumps(value))
