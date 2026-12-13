"""Spot price fetching, caching, quarter-hour keys, and cheapest-window finder."""

from datetime import date, datetime, timedelta
import json
import logging
import threading
from typing import Any, Dict, List, Optional, Sequence
from zoneinfo import ZoneInfo

import requests

from .db import get_connection, get_read_connection

logger = logging.getLogger(__name__)

# A normal day has 96 quarters, spring DST transition has 92 quarters.
MIN_QUARTERLY_ENTRIES = 92


def get_price_key(dt_obj: datetime) -> str:
    """Return the 15-minute slot key (HH:MM) for a datetime."""
    minute = (dt_obj.minute // 15) * 15
    return f"{dt_obj.hour:02d}:{minute:02d}"


def normalize_prices(raw_data: list) -> Dict[str, float]:
    """Convert elprisetjustnu.se API payload into a 15-minute price map."""
    prices: Dict[str, float] = {}
    for entry in raw_data:
        time_start = entry.get("time_start")
        raw_val = entry.get("SEK_per_kWh")
        if raw_val is None:
            raw_val = entry.get("sek_per_kwh")
        if not time_start or raw_val is None:
            continue
        key = datetime.fromisoformat(time_start).strftime("%H:%M")
        prices[key] = float(raw_val)

    # Expand hourly data (23-25 entries depending on DST) to 15-minute intervals.
    if 0 < len(raw_data) <= 25:
        expanded: Dict[str, float] = {}
        for hour_key, val in prices.items():
            hour = hour_key.split(":")[0]
            for minute in ("00", "15", "30", "45"):
                expanded[f"{hour}:{minute}"] = val
        prices = expanded

    return prices


def _slot_end_label(start_key: str, slot_count: int) -> str:
    h, m = map(int, start_key.split(":"))
    total_min = h * 60 + m + slot_count * 15
    end_h = (total_min // 60) % 24
    end_m = total_min % 60
    if total_min == 24 * 60:
        return "24:00"
    return f"{end_h:02d}:{end_m:02d}"


def find_cheapest_windows(
    prices: Dict[str, float],
    hours_list: Sequence[int] = (1, 2, 3, 4),
) -> List[Dict[str, Any]]:
    """Find the cheapest contiguous N-hour windows from a quarterly price map."""
    if not prices:
        return []
    keys = sorted(prices.keys())
    vals = [prices[k] for k in keys]
    results: List[Dict[str, Any]] = []

    for hours in hours_list:
        slots = hours * 4
        if len(vals) < slots:
            continue
        best_idx = 0
        window_sum = sum(vals[:slots])
        best_sum = window_sum
        for i in range(1, len(vals) - slots + 1):
            window_sum += vals[i + slots - 1] - vals[i - 1]
            if window_sum < best_sum:
                best_sum = window_sum
                best_idx = i
        start_key = keys[best_idx]
        end_key = _slot_end_label(start_key, slots)
        results.append(
            {
                "hours": hours,
                "start": start_key,
                "end": end_key,
                "avg_sek_kwh": round(best_sum / slots, 4),
            }
        )
    return results


def get_prices_for_date(
    date_obj: date | datetime,
    db_path: str,
    elomrade: str,
    timeout: int = 10,
) -> Dict[str, float]:
    """Fetch quarter-hour prices for a date from SQLite cache or API."""
    target_date = date_obj.date() if isinstance(date_obj, datetime) else date_obj
    date_str = target_date.strftime("%Y-%m-%d")

    try:
        with get_read_connection(db_path) as conn:
            row = conn.execute(
                "SELECT json_data FROM daily_prices WHERE date_str = ?",
                (date_str,),
            ).fetchone()
            if row:
                cached = json.loads(row["json_data"])
                if len(cached) >= MIN_QUARTERLY_ENTRIES:
                    return cached
    except Exception as exc:
        logger.warning("Failed reading cached prices for %s: %s", date_str, exc)

    url = (
        f"https://www.elprisetjustnu.se/api/v1/prices/"
        f"{target_date.year}/{target_date.strftime('%m-%d')}_{elomrade}.json"
    )
    try:
        resp = requests.get(url, timeout=timeout)
        if resp.status_code == 200:
            prices = normalize_prices(resp.json())
            if prices:
                try:
                    with get_connection(db_path) as conn:
                        conn.execute(
                            "INSERT OR REPLACE INTO daily_prices (date_str, json_data) "
                            "VALUES (?, ?)",
                            (date_str, json.dumps(prices)),
                        )
                except Exception as exc:
                    logger.warning("Failed saving prices for %s: %s", date_str, exc)
                return prices
        elif resp.status_code != 404:
            logger.warning(
                "Price API returned HTTP %s for %s (%s)",
                resp.status_code,
                date_str,
                elomrade,
            )
    except requests.RequestException as exc:
        logger.warning("Network error fetching prices for %s: %s", date_str, exc)
    except (ValueError, KeyError, TypeError) as exc:
        logger.warning("Failed parsing price response for %s: %s", date_str, exc)

    return {}


class PriceCache:
    """Thread-safe in-memory cache of today's spot prices with automatic day rollover."""

    def __init__(self, db_path: str, elomrade: str, tz: ZoneInfo) -> None:
        self._db_path = db_path
        self._elomrade = elomrade
        self._tz = tz
        self._lock = threading.Lock()
        self._date: Optional[date] = None
        self._prices: Dict[str, float] = {}

    def refresh(self, now: Optional[datetime] = None) -> Dict[str, float]:
        """Refresh prices for today without clobbering existing data on transient errors."""
        current = now.astimezone(self._tz) if now else datetime.now(self._tz)
        today = current.date()
        fetched = get_prices_for_date(today, self._db_path, self._elomrade)
        with self._lock:
            if fetched:
                self._date = today
                self._prices = fetched
            elif self._date != today:
                self._date = today
                self._prices = {}
            return dict(self._prices)

    def get_current_price(self, now: Optional[datetime] = None) -> Optional[float]:
        """Return the current quarter-hour price in SEK/kWh, refreshing if day changed."""
        current = now.astimezone(self._tz) if now else datetime.now(self._tz)
        today = current.date()
        with self._lock:
            needs_refresh = self._date != today or not self._prices
        if needs_refresh:
            self.refresh(current)
        with self._lock:
            return self._prices.get(get_price_key(current))


def get_tomorrow_prices_summary(
    db_path: str,
    elomrade: str,
    tz: ZoneInfo,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """Return tomorrow's spot prices and cheapest contiguous hour windows."""
    base_today = today or datetime.now(tz).date()
    tomorrow = base_today + timedelta(days=1)
    prices = get_prices_for_date(tomorrow, db_path, elomrade)
    return {
        "date": tomorrow.strftime("%Y-%m-%d"),
        "available": bool(prices),
        "prices": prices,
        "cheapest_windows": find_cheapest_windows(prices) if prices else [],
    }
