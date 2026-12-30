"""Database connection and migration handling.

Everything talks to SQLite through connect(). Migrations are numbered .sql
files in db/migrations/ applied in order and recorded in schema_migrations,
so the schema is never hand-edited on a live database.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DB_PATH = PROJECT_ROOT / "db" / "market.db"
MIGRATIONS_DIR = PROJECT_ROOT / "db" / "migrations"
SEED_DIR = PROJECT_ROOT / "data" / "seed"

_MIGRATION_RE = re.compile(r"^(\d+)_(.+)\.sql$")


def connect(db_path: Path | str = DB_PATH, *, read_only: bool = False) -> sqlite3.Connection:
    """Open a connection with the pragmas this project expects."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    if read_only and db_path.exists():
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, check_same_thread=False)
    else:
        conn = sqlite3.connect(db_path, check_same_thread=False)

    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if not read_only:
        # WAL lets the web GUI read while a scraper writes.
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def discover_migrations() -> list[tuple[int, str, Path]]:
    """Return [(version, name, path)] sorted by version."""
    found: list[tuple[int, str, Path]] = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        match = _MIGRATION_RE.match(path.name)
        if not match:
            continue
        found.append((int(match.group(1)), match.group(2), path))
    return sorted(found, key=lambda row: row[0])


def applied_versions(conn: sqlite3.Connection) -> set[int]:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    if row is None:
        return set()
    return {r["version"] for r in conn.execute("SELECT version FROM schema_migrations")}


def migrate(conn: sqlite3.Connection, *, verbose: bool = True) -> list[int]:
    """Apply any migrations not yet recorded. Returns the versions applied."""
    done = applied_versions(conn)
    newly_applied: list[int] = []

    for version, name, path in discover_migrations():
        if version in done:
            continue
        sql = path.read_text(encoding="utf-8")
        # executescript() implicitly commits, so the INSERT into
        # schema_migrations goes in the same script to keep them together.
        conn.executescript(sql)
        conn.execute(
            "INSERT INTO schema_migrations (version, name) VALUES (?, ?)",
            (version, name),
        )
        conn.commit()
        newly_applied.append(version)
        if verbose:
            print(f"  applied migration {version:03d}_{name}")

    if verbose and not newly_applied:
        print("  database already up to date")
    return newly_applied


def table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Row count per user table — used by the scripts to report state."""
    tables = [
        r["name"]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' AND name NOT LIKE '%_fts%' "
            "ORDER BY name"
        )
    ]
    return {t: conn.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone()["n"] for t in tables}
