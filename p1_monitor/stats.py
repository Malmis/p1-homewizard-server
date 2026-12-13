"""Timezone-aware energy, cost, peak-hour, yearly, and year-over-year statistics."""

import calendar
from datetime import date, datetime, time, timedelta, timezone
import logging
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from .db import get_connection, get_read_connection
from .prices import find_cheapest_windows, get_price_key, get_prices_for_date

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


def same_day_previous_year(target_date: date) -> date:
    """Return the same calendar date one year earlier (Feb 29 -> Feb 28)."""
    try:
        return target_date.replace(year=target_date.year - 1)
    except ValueError:
        return date(target_date.year - 1, 2, 28)


def subtract_months(target_date: date, months: int) -> date:
    """Return the same day N months earlier, clamping day to the target month's length."""
    total_months = (target_date.year * 12 + (target_date.month - 1)) - months
    new_year = total_months // 12
    new_month = (total_months % 12) + 1
    last_day = calendar.monthrange(new_year, new_month)[1]
    return date(new_year, new_month, min(target_date.day, last_day))


def compute_day_breakdown(
    rows: List[Any],
    prices: Dict[str, float],
    tz: ZoneInfo,
) -> Tuple[float, float, float, Dict[str, float], Dict[int, float], Dict[int, float]]:
    """Compute (cost, import_kwh, export_kwh, quarterly_kwh, hourly_import, hourly_export)."""
    total_cost = 0.0
    total_kwh = 0.0
    total_export = 0.0
    quarterly_kwh: Dict[str, float] = {k: 0.0 for k in prices.keys()}
    hourly_import: Dict[int, float] = {}
    hourly_export: Dict[int, float] = {}

    for i in range(1, len(rows)):
        row_curr = rows[i]
        row_prev = rows[i - 1]
        dt_local: Optional[datetime] = None

        v_curr = row_curr["total_import_kwh"]
        v_prev = row_prev["total_import_kwh"]
        if v_curr is not None and v_prev is not None:
            diff = v_curr - v_prev
            if 0 < diff < MAX_STEP_KWH:
                dt_local = parse_utc_timestamp(row_curr["measured_at"]).astimezone(tz)
                pk = get_price_key(dt_local)
                total_cost += diff * prices.get(pk, 0.0)
                total_kwh += diff
                if pk in quarterly_kwh:
                    quarterly_kwh[pk] += diff
                hourly_import[dt_local.hour] = hourly_import.get(dt_local.hour, 0.0) + diff

        # Optional solar export column
        e_curr = row_curr["total_export_kwh"] if "total_export_kwh" in row_curr.keys() else None
        e_prev = row_prev["total_export_kwh"] if "total_export_kwh" in row_prev.keys() else None
        if e_curr is not None and e_prev is not None:
            ediff = e_curr - e_prev
            if 0 < ediff < MAX_STEP_KWH:
                if dt_local is None:
                    dt_local = parse_utc_timestamp(row_curr["measured_at"]).astimezone(tz)
                total_export += ediff
                hourly_export[dt_local.hour] = hourly_export.get(dt_local.hour, 0.0) + ediff

    return total_cost, total_kwh, total_export, quarterly_kwh, hourly_import, hourly_export


def _downsample_and_align_comparison(
    rows: List[Any],
    target_date: date,
    tz: ZoneInfo,
) -> List[Dict[str, Any]]:
    """Aggregate comparison-day readings into 1-minute buckets aligned onto target_date."""
    buckets: Dict[Tuple[int, int], List[float]] = {}
    for r in rows:
        power = r["active_power_w"]
        if power is None:
            continue
        dt_local = parse_utc_timestamp(r["measured_at"]).astimezone(tz)
        key = (dt_local.hour, dt_local.minute)
        buckets.setdefault(key, []).append(float(power))

    aligned: List[Dict[str, Any]] = []
    for (hour, minute) in sorted(buckets.keys()):
        vals = buckets[(hour, minute)]
        avg_power = round(sum(vals) / len(vals), 1)
        aligned_dt = datetime(
            target_date.year,
            target_date.month,
            target_date.day,
            hour,
            minute,
            0,
            tzinfo=tz,
        )
        aligned_utc = aligned_dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        aligned.append({"measured_at": aligned_utc, "active_power_w": avg_power})
    return aligned


def get_day_comparison(
    target_date: date,
    compare_date: date,
    db_path: str,
    elomrade: str,
    tz: ZoneInfo,
) -> Optional[Dict[str, Any]]:
    """Return comparison data for compare_date aligned onto target_date, or None if no data."""
    start_utc, end_utc = local_day_utc_bounds(compare_date, tz)

    with get_read_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT measured_at, active_power_w, total_import_kwh, total_export_kwh "
            "FROM p1_measurements "
            "WHERE measured_at >= ? AND measured_at < ? "
            "ORDER BY measured_at ASC",
            (start_utc, end_utc),
        ).fetchall()

    if not rows:
        return None

    prices = get_prices_for_date(compare_date, db_path, elomrade) if len(rows) >= 2 else {}
    cost, kwh, export_kwh, _, _, _ = compute_day_breakdown(rows, prices, tz)
    aligned_points = _downsample_and_align_comparison(rows, target_date, tz)

    return {
        "date": compare_date.strftime("%Y-%m-%d"),
        "total_kwh": round(kwh, 2),
        "total_cost": round(cost, 2),
        "total_export_kwh": round(export_kwh, 2),
        "points": aligned_points,
    }


def get_previous_year_day_comparison(
    target_date: date,
    db_path: str,
    elomrade: str,
    tz: ZoneInfo,
) -> Optional[Dict[str, Any]]:
    """Return comparison data for the same calendar day one year earlier, or None if no data."""
    return get_day_comparison(
        target_date, same_day_previous_year(target_date), db_path, elomrade, tz
    )


COMPARE_MONTH_OFFSETS = {
    "prev_month": 1,
    "prev_2m": 2,
    "prev_3m": 3,
    "prev_6m": 6,
    "prev_year": 12,
}

COMPARE_DAY_OFFSETS = {
    "prev_day": 1,
    "prev_week": 7,
}

COMPARE_LABELS = {
    "prev_day": "Igår",
    "prev_week": "Förra veckan",
    "prev_month": "Förra månaden",
    "prev_2m": "2 mån sedan",
    "prev_3m": "3 mån sedan",
    "prev_6m": "6 mån sedan",
    "prev_year": "Förra året",
}

DEFAULT_COMPARE_MODE = "prev_day,prev_week"


def _resolve_single_compare(
    target_date: date,
    token: str,
    db_path: str,
    elomrade: str,
    tz: ZoneInfo,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Resolve one comparison token into (comparison_dict_or_none, requested_date_str)."""
    if token in COMPARE_DAY_OFFSETS:
        cdate = target_date - timedelta(days=COMPARE_DAY_OFFSETS[token])
        comp = get_day_comparison(target_date, cdate, db_path, elomrade, tz)
        if comp is not None:
            comp["label"] = COMPARE_LABELS[token]
        return comp, cdate.strftime("%Y-%m-%d")

    if token in COMPARE_MONTH_OFFSETS:
        cdate = subtract_months(target_date, COMPARE_MONTH_OFFSETS[token])
        comp = get_day_comparison(target_date, cdate, db_path, elomrade, tz)
        if comp is not None:
            comp["label"] = COMPARE_LABELS[token]
        return comp, cdate.strftime("%Y-%m-%d")

    # Explicit YYYY-MM-DD date
    cdate = datetime.strptime(token, "%Y-%m-%d").date()
    comp = get_day_comparison(target_date, cdate, db_path, elomrade, tz)
    if comp is not None:
        comp["label"] = cdate.strftime("%Y-%m-%d")
    return comp, cdate.strftime("%Y-%m-%d")


def resolve_comparisons(
    target_date: date,
    compare_mode: str,
    db_path: str,
    elomrade: str,
    tz: ZoneInfo,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Resolve one or more comparisons for a compare mode (supports comma-separated tokens)."""
    mode = (compare_mode or DEFAULT_COMPARE_MODE).strip().lower()
    if mode == "none":
        return [], []

    if mode == "auto":
        candidates = [
            ("prev_year", same_day_previous_year(target_date)),
            ("prev_month", subtract_months(target_date, 1)),
            ("prev_week", target_date - timedelta(days=7)),
            ("prev_day", target_date - timedelta(days=1)),
        ]
        for key, candidate in candidates:
            comp = get_day_comparison(target_date, candidate, db_path, elomrade, tz)
            if comp is not None:
                comp["label"] = COMPARE_LABELS[key]
                return [comp], [candidate.strftime("%Y-%m-%d")]
        return [], []

    tokens = [t.strip() for t in mode.split(",") if t.strip()]
    if not tokens:
        return [], []

    results: List[Dict[str, Any]] = []
    requested: List[str] = []
    seen_dates = set()

    for token in tokens[:4]:
        comp, req_date = _resolve_single_compare(target_date, token, db_path, elomrade, tz)
        if req_date and req_date not in seen_dates:
            seen_dates.add(req_date)
            requested.append(req_date)
            if comp is not None:
                results.append(comp)

    return results, requested


def _ensure_day_cached(
    day: date,
    db_path: str,
    elomrade: str,
    tz: ZoneInfo,
    is_completed: bool,
) -> Tuple[float, float, float, Dict[int, float]]:
    """Return (cost, import_kwh, export_kwh, hourly_import) without holding locks across HTTP/loops."""
    date_str = day.strftime("%Y-%m-%d")

    if is_completed:
        with get_read_connection(db_path) as conn:
            cached_day = conn.execute(
                "SELECT total_kwh, total_cost, total_export_kwh FROM daily_stats WHERE date_str = ?",
                (date_str,),
            ).fetchone()
            if cached_day is not None:
                hourly_rows = conn.execute(
                    "SELECT hour, import_kwh FROM hourly_stats WHERE date_str = ?",
                    (date_str,),
                ).fetchall()
                if hourly_rows or float(cached_day["total_kwh"]) == 0.0:
                    hourly_map = {int(r["hour"]): float(r["import_kwh"]) for r in hourly_rows}
                    return (
                        float(cached_day["total_cost"]),
                        float(cached_day["total_kwh"]),
                        float(cached_day["total_export_kwh"]),
                        hourly_map,
                    )

    start_utc, end_utc = local_day_utc_bounds(day, tz)
    with get_read_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT measured_at, total_import_kwh, total_export_kwh FROM p1_measurements "
            "WHERE measured_at >= ? AND measured_at < ? "
            "ORDER BY measured_at ASC",
            (start_utc, end_utc),
        ).fetchall()

    if len(rows) < 2:
        day_cost, day_kwh, day_export = 0.0, 0.0, 0.0
        hourly_import: Dict[int, float] = {}
        hourly_export: Dict[int, float] = {}
        prices: Dict[str, float] = {}
    else:
        # HTTP call happens completely outside any SQLite transaction
        prices = get_prices_for_date(day, db_path, elomrade)
        (
            day_cost,
            day_kwh,
            day_export,
            _,
            hourly_import,
            hourly_export,
        ) = compute_day_breakdown(rows, prices, tz)

    if is_completed and (prices or day_kwh == 0.0):
        now_utc = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with get_connection(db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO daily_stats "
                "(date_str, total_kwh, total_cost, total_export_kwh, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (date_str, day_kwh, day_cost, day_export, now_utc),
            )
            all_hours = set(hourly_import.keys()) | set(hourly_export.keys())
            for h in all_hours:
                conn.execute(
                    "INSERT OR REPLACE INTO hourly_stats (date_str, hour, import_kwh, export_kwh) "
                    "VALUES (?, ?, ?, ?)",
                    (date_str, h, hourly_import.get(h, 0.0), hourly_export.get(h, 0.0)),
                )

    return day_cost, day_kwh, day_export, hourly_import


def calculate_period_stats(
    start_date: date,
    end_date: date,
    db_path: str,
    elomrade: str,
    tz: ZoneInfo,
    today: Optional[date] = None,
) -> Tuple[float, float, float]:
    """Return (total_cost, total_import_kwh, total_export_kwh) for [start_date, end_date]."""
    ref_today = today or datetime.now(tz).date()
    total_cost = 0.0
    total_kwh = 0.0
    total_export = 0.0
    curr = start_date

    while curr <= end_date:
        cost, kwh, exp, _ = _ensure_day_cached(
            curr, db_path, elomrade, tz, is_completed=(curr < ref_today)
        )
        total_cost += cost
        total_kwh += kwh
        total_export += exp
        curr += timedelta(days=1)

    return round(total_cost, 2), round(total_kwh, 2), round(total_export, 2)


def get_day_history(
    target_date: date,
    db_path: str,
    elomrade: str,
    tz: ZoneInfo,
    compare_mode: str = DEFAULT_COMPARE_MODE,
) -> Dict[str, Any]:
    """Return full history data, prices, cheapest windows, stats, and day comparisons."""
    prices = get_prices_for_date(target_date, db_path, elomrade)
    start_utc, end_utc = local_day_utc_bounds(target_date, tz)

    with get_read_connection(db_path) as conn:
        pts = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM p1_measurements "
                "WHERE measured_at >= ? AND measured_at < ? "
                "ORDER BY measured_at ASC",
                (start_utc, end_utc),
            ).fetchall()
        ]

    day_cost, day_kwh, day_export, quarterly_kwh, _, _ = compute_day_breakdown(
        pts, prices, tz
    )
    mon_cost, mon_kwh, mon_export = calculate_period_stats(
        target_date.replace(day=1), target_date, db_path, elomrade, tz
    )
    comparisons, requested_dates = resolve_comparisons(
        target_date, compare_mode, db_path, elomrade, tz
    )
    first_comp = comparisons[0] if comparisons else None
    prev_year_str = same_day_previous_year(target_date).strftime("%Y-%m-%d")
    prev_year = next((c for c in comparisons if c["date"] == prev_year_str), None)

    return {
        "date": target_date.strftime("%Y-%m-%d"),
        "total_kwh": round(day_kwh, 2),
        "total_cost": round(day_cost, 2),
        "total_export_kwh": round(day_export, 2),
        "monthly_kwh": mon_kwh,
        "monthly_cost": mon_cost,
        "monthly_export_kwh": mon_export,
        "prices": prices,
        "cheapest_windows": find_cheapest_windows(prices) if prices else [],
        "quarterly_kwh": {k: round(v, 4) for k, v in quarterly_kwh.items()},
        "points": pts,
        "comparisons": comparisons,
        "comparison": first_comp,
        "comparison_requested_dates": requested_dates,
        "comparison_requested_date": requested_dates[0] if requested_dates else None,
        "prev_year": prev_year,
    }


def get_monthly_peaks(
    year: int,
    month: int,
    db_path: str,
    elomrade: str,
    tz: ZoneInfo,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Compute top-3 hourly power peaks (kW) for a calendar month (effekttariff)."""
    current = now.astimezone(tz) if now else datetime.now(tz)
    today = current.date()
    last_dom = calendar.monthrange(year, month)[1]
    start_d = date(year, month, 1)
    end_d = min(date(year, month, last_dom), today)

    all_hours: List[Dict[str, Any]] = []
    current_hour_kw: Optional[float] = None

    if start_d <= end_d:
        curr = start_d
        while curr <= end_d:
            _, _, _, hourly_map = _ensure_day_cached(
                curr, db_path, elomrade, tz, is_completed=(curr < today)
            )
            date_str = curr.strftime("%Y-%m-%d")
            for h, kwh in hourly_map.items():
                if kwh > 0:
                    all_hours.append(
                        {
                            "date": date_str,
                            "hour": h,
                            "label": f"{date_str} {h:02d}:00–{(h + 1) % 24:02d}:00",
                            "kw": round(kwh, 2),
                        }
                    )
            if curr == today:
                current_hour_kw = round(hourly_map.get(current.hour, 0.0), 2)
            curr += timedelta(days=1)

    all_hours.sort(key=lambda item: item["kw"], reverse=True)
    top3 = all_hours[:3]
    avg_top3 = round(sum(item["kw"] for item in top3) / len(top3), 2) if top3 else 0.0

    return {
        "month": f"{year:04d}-{month:02d}",
        "top_hours": top3,
        "average_top3_kw": avg_top3,
        "current_hour_kw": current_hour_kw,
    }


def get_monthly_overview(
    year: int,
    db_path: str,
    elomrade: str,
    tz: ZoneInfo,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """Return 12-month kWh, spot cost, and export overview for a given year."""
    ref_today = today or datetime.now(tz).date()
    months: List[Dict[str, Any]] = []

    for m in range(1, 13):
        first_d = date(year, m, 1)
        if first_d > ref_today:
            months.append(
                {
                    "month": f"{year:04d}-{m:02d}",
                    "label": f"{m:02d}",
                    "total_kwh": 0.0,
                    "total_cost": 0.0,
                    "total_export_kwh": 0.0,
                }
            )
            continue

        last_dom = calendar.monthrange(year, m)[1]
        end_d = min(date(year, m, last_dom), ref_today)

        m_start_utc, _ = local_day_utc_bounds(first_d, tz)
        _, m_end_utc = local_day_utc_bounds(end_d, tz)
        with get_read_connection(db_path) as conn:
            has_data = conn.execute(
                "SELECT 1 FROM p1_measurements WHERE measured_at >= ? AND measured_at < ? LIMIT 1",
                (m_start_utc, m_end_utc),
            ).fetchone()

        if not has_data:
            months.append(
                {
                    "month": f"{year:04d}-{m:02d}",
                    "label": f"{m:02d}",
                    "total_kwh": 0.0,
                    "total_cost": 0.0,
                    "total_export_kwh": 0.0,
                }
            )
            continue

        m_cost, m_kwh, m_export = 0.0, 0.0, 0.0
        curr = first_d
        while curr <= end_d:
            c, k, e, _ = _ensure_day_cached(
                curr, db_path, elomrade, tz, is_completed=(curr < ref_today)
            )
            m_cost += c
            m_kwh += k
            m_export += e
            curr += timedelta(days=1)

        months.append(
            {
                "month": f"{year:04d}-{m:02d}",
                "label": f"{m:02d}",
                "total_kwh": round(m_kwh, 2),
                "total_cost": round(m_cost, 2),
                "total_export_kwh": round(m_export, 2),
            }
        )

    return {
        "year": year,
        "months": months,
        "year_total_kwh": round(sum(x["total_kwh"] for x in months), 2),
        "year_total_cost": round(sum(x["total_cost"] for x in months), 2),
        "year_total_export_kwh": round(sum(x["total_export_kwh"] for x in months), 2),
    }
