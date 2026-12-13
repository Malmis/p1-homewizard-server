"""Timezone-aware energy and cost statistics with daily caching."""

from datetime import date, datetime, time, timedelta, timezone
import logging
from typing import Any, Dict, List, Tuple
from zoneinfo import ZoneInfo

from .db import get_connection
from .prices import get_price_key, get_prices_for_date

logger = logging.getLogger(__name__)

# Guard against anomalous meter resets or spikes between consecutive readings.
MAX_STEP_KWH = 50.0


def local_day_utc_bounds(target_date: date, tz: ZoneInfo) -> Tuple[str, str]:
    """Return [start_utc, end_utc) ISO-8601 strings covering a full local calendar day."""
    start_local = datetime.combine(target_date, time.min, tzinfo=tz)
    next_day_local = datetime.combine(
        target_date + timedelta(days=1), time.min, tzinfo=tz
    )
    start_utc = start_local.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    end_utc = next_day_local.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return start_utc, end_utc


def parse_utc_timestamp(ts: str) -> datetime:
    """Parse an ISO-8601 UTC timestamp (with or without trailing Z)."""
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def compute_day_breakdown(
    rows: List[Dict[str, Any]],
    prices: Dict[str, float],
    tz: ZoneInfo,
) -> Tuple[float, float, Dict[str, float]]:
    """Compute (total_cost, total_kwh, quarterly_kwh) from ordered measurement rows."""
    total_cost = 0.0
    total_kwh = 0.0
    quarterly_kwh: Dict[str, float] = {k: 0.0 for k in prices.keys()}

    for i in range(1, len(rows)):
        v_curr = rows[i]["total_import_kwh"]
        v_prev = rows[i - 1]["total_import_kwh"]
        if v_curr is None or v_prev is None:
            continue
        diff = v_curr - v_prev
        if 0 < diff < MAX_STEP_KWH:
            dt_local = parse_utc_timestamp(rows[i]["measured_at"]).astimezone(tz)
            pk = get_price_key(dt_local)
            total_cost += diff * prices.get(pk, 0.0)
            total_kwh += diff
            if pk in quarterly_kwh:
                quarterly_kwh[pk] += diff

    return total_cost, total_kwh, quarterly_kwh


def get_day_history(
    target_date: date,
    db_path: str,
    elomrade: str,
    tz: ZoneInfo,
) -> Dict[str, Any]:
    """Return full history data, prices, and stats for a local calendar day."""
    prices = get_prices_for_date(target_date, db_path, elomrade)
    start_utc, end_utc = local_day_utc_bounds(target_date, tz)

    with get_connection(db_path) as conn:
        pts = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM p1_measurements "
                "WHERE measured_at >= ? AND measured_at < ? "
                "ORDER BY measured_at ASC",
                (start_utc, end_utc),
            ).fetchall()
        ]

    day_cost, day_kwh, quarterly_kwh = compute_day_breakdown(pts, prices, tz)
    mon_cost, mon_kwh = calculate_period_stats(
        target_date.replace(day=1), target_date, db_path, elomrade, tz
    )

    return {
        "date": target_date.strftime("%Y-%m-%d"),
        "total_kwh": round(day_kwh, 2),
        "total_cost": round(day_cost, 2),
        "monthly_kwh": mon_kwh,
        "monthly_cost": mon_cost,
        "prices": prices,
        "quarterly_kwh": {k: round(v, 4) for k, v in quarterly_kwh.items()},
        "points": pts,
    }


def calculate_period_stats(
    start_date: date,
    end_date: date,
    db_path: str,
    elomrade: str,
    tz: ZoneInfo,
    today: date | None = None,
) -> Tuple[float, float]:
    """Return (total_cost, total_kwh) for [start_date, end_date], caching completed days."""
    if today is None:
        today = datetime.now(tz).date()

    total_cost = 0.0
    total_kwh = 0.0
    curr = start_date

    with get_connection(db_path) as conn:
        while curr <= end_date:
            date_str = curr.strftime("%Y-%m-%d")
            is_completed_day = curr < today

            if is_completed_day:
                cached = conn.execute(
                    "SELECT total_kwh, total_cost FROM daily_stats WHERE date_str = ?",
                    (date_str,),
                ).fetchone()
                if cached is not None:
                    total_kwh += float(cached["total_kwh"])
                    total_cost += float(cached["total_cost"])
                    curr += timedelta(days=1)
                    continue

            start_utc, end_utc = local_day_utc_bounds(curr, tz)
            rows = conn.execute(
                "SELECT measured_at, total_import_kwh FROM p1_measurements "
                "WHERE measured_at >= ? AND measured_at < ? "
                "ORDER BY measured_at ASC",
                (start_utc, end_utc),
            ).fetchall()

            if len(rows) < 2:
                day_cost, day_kwh = 0.0, 0.0
                prices = {}
            else:
                prices = get_prices_for_date(curr, db_path, elomrade)
                day_cost, day_kwh, _ = compute_day_breakdown(rows, prices, tz)

            total_cost += day_cost
            total_kwh += day_kwh

            # Cache completed days only if prices were fetched (or there was no consumption)
            if is_completed_day and (prices or day_kwh == 0.0):
                now_utc = (
                    datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
                )
                conn.execute(
                    "INSERT OR REPLACE INTO daily_stats "
                    "(date_str, total_kwh, total_cost, updated_at) "
                    "VALUES (?, ?, ?, ?)",
                    (date_str, day_kwh, day_cost, now_utc),
                )

            curr += timedelta(days=1)

    return round(total_cost, 2), round(total_kwh, 2)
