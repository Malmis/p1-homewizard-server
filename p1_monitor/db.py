"""SQLite database helpers with WAL mode, busy timeout, serialized writes, and safe migrations."""

from contextlib import contextmanager
import sqlite3
import threading
from typing import Iterator, Set

# Serialize write transactions within this process so concurrent Flask/collector
# threads queue cleanly instead of colliding on SQLite's file lock.
DB_WRITE_LOCK = threading.RLock()


@contextmanager
def get_read_connection(db_path: str, timeout: float = 30.0) -> Iterator[sqlite3.Connection]:
    """Yield a read-only SQLite connection (does not acquire DB_WRITE_LOCK in WAL mode)."""
    conn = sqlite3.connect(db_path, timeout=timeout)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 30000")
        yield conn
    finally:
        conn.close()


@contextmanager
def get_connection(db_path: str, timeout: float = 30.0) -> Iterator[sqlite3.Connection]:
    """Yield a serialized read/write SQLite connection with WAL mode and busy timeout."""
    with DB_WRITE_LOCK:
        conn = sqlite3.connect(db_path, timeout=timeout)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 30000")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def _table_columns(conn: sqlite3.Connection, table_name: str) -> Set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {row["name"] for row in rows}


def init_db(db_path: str) -> None:
    """Create tables and indexes, enable WAL mode, and apply safe column migrations."""
    with get_connection(db_path) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS p1_measurements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                measured_at TEXT NOT NULL,
                active_power_w REAL,
                total_import_kwh REAL,
                total_export_kwh REAL,
                voltage_l1_v REAL,
                voltage_l2_v REAL,
                voltage_l3_v REAL,
                active_current_l1_a REAL,
                active_current_l2_a REAL,
                active_current_l3_a REAL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS daily_prices (
                date_str TEXT PRIMARY KEY,
                json_data TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS daily_stats (
                date_str TEXT PRIMARY KEY,
                total_kwh REAL NOT NULL,
                total_cost REAL NOT NULL,
                total_export_kwh REAL NOT NULL DEFAULT 0.0,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS hourly_stats (
                date_str TEXT NOT NULL,
                hour INTEGER NOT NULL,
                import_kwh REAL NOT NULL,
                export_kwh REAL NOT NULL DEFAULT 0.0,
                PRIMARY KEY (date_str, hour)
            )
            """
        )

        # Safe backward-compatible migrations for existing databases
        m_cols = _table_columns(conn, "p1_measurements")
        if "total_export_kwh" not in m_cols:
            conn.execute("ALTER TABLE p1_measurements ADD COLUMN total_export_kwh REAL")

        ds_cols = _table_columns(conn, "daily_stats")
        if "total_export_kwh" not in ds_cols:
            conn.execute(
                "ALTER TABLE daily_stats ADD COLUMN total_export_kwh REAL NOT NULL DEFAULT 0.0"
            )

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_measured_at ON p1_measurements(measured_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_hourly_date ON hourly_stats(date_str)"
        )
