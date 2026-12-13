"""SQLite database helpers with WAL mode and busy timeout."""

from contextlib import contextmanager
import sqlite3
from typing import Iterator


@contextmanager
def get_connection(db_path: str, timeout: float = 10.0) -> Iterator[sqlite3.Connection]:
    """Yield a configured SQLite connection with WAL mode and row factory."""
    conn = sqlite3.connect(db_path, timeout=timeout)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str) -> None:
    """Create tables and indexes, and enable WAL journal mode."""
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
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_measured_at ON p1_measurements(measured_at)"
        )
