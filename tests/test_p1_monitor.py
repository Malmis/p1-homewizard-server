"""Unit and integration tests for P1 Monitor Pro."""

from datetime import date, datetime, timezone
import json
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from p1_monitor.app import create_app
from p1_monitor.collector import SubscriberHub, parse_p1_payload, store_measurement
from p1_monitor.config import Config
from p1_monitor.db import get_connection, init_db
from p1_monitor.prices import PriceCache, get_price_key, get_prices_for_date, normalize_prices
from p1_monitor.stats import calculate_period_stats, get_day_history, local_day_utc_bounds

STOCKHOLM = ZoneInfo("Europe/Stockholm")


def _make_96_prices(price: float = 1.5) -> dict:
    return {
        f"{h:02d}:{m:02d}": price
        for h in range(24)
        for m in (0, 15, 30, 45)
    }


def test_local_day_utc_bounds_winter_and_summer():
    # Winter (CET = UTC+1)
    start_w, end_w = local_day_utc_bounds(date(2026, 1, 15), STOCKHOLM)
    assert start_w == "2026-01-14T23:00:00Z"
    assert end_w == "2026-01-15T23:00:00Z"

    # Summer (CEST = UTC+2)
    start_s, end_s = local_day_utc_bounds(date(2026, 7, 15), STOCKHOLM)
    assert start_s == "2026-07-14T22:00:00Z"
    assert end_s == "2026-07-15T22:00:00Z"

    # Spring DST transition (23-hour day in Sweden: 2026-03-29)
    start_dst, end_dst = local_day_utc_bounds(date(2026, 3, 29), STOCKHOLM)
    assert start_dst == "2026-03-28T23:00:00Z"
    assert end_dst == "2026-03-29T22:00:00Z"


def test_get_price_key():
    assert get_price_key(datetime(2026, 5, 1, 8, 0)) == "08:00"
    assert get_price_key(datetime(2026, 5, 1, 8, 14)) == "08:00"
    assert get_price_key(datetime(2026, 5, 1, 8, 15)) == "08:15"
    assert get_price_key(datetime(2026, 5, 1, 23, 59)) == "23:45"


def test_normalize_prices_expands_hourly_and_preserves_quarterly():
    hourly = [
        {"time_start": f"2026-01-01T{h:02d}:00:00+01:00", "SEK_per_kWh": 1.0 + h * 0.1}
        for h in range(24)
    ]
    expanded = normalize_prices(hourly)
    assert len(expanded) == 96
    assert expanded["00:00"] == pytest.approx(1.0)
    assert expanded["00:45"] == pytest.approx(1.0)
    assert expanded["23:30"] == pytest.approx(3.3)

    # Spring DST quarterly (92 entries: hour 02 skipped)
    quarterly_92 = [
        {"time_start": f"2026-03-29T{h:02d}:{m:02d}:00+01:00", "SEK_per_kWh": 2.0}
        for h in range(24)
        if h != 2
        for m in (0, 15, 30, 45)
    ]
    parsed_92 = normalize_prices(quarterly_92)
    assert len(parsed_92) == 92


def test_spring_dst_92_entries_uses_sqlite_cache(tmp_path):
    db_path = str(tmp_path / "test.db")
    init_db(db_path)

    prices_92 = {
        f"{h:02d}:{m:02d}": 1.25
        for h in range(24)
        if h != 2
        for m in (0, 15, 30, 45)
    }
    with get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO daily_prices (date_str, json_data) VALUES (?, ?)",
            ("2026-03-29", json.dumps(prices_92)),
        )

    with patch("p1_monitor.prices.requests.get") as mock_get:
        result = get_prices_for_date(date(2026, 3, 29), db_path, "SE3")
        assert len(result) == 92
        mock_get.assert_not_called()


def test_price_cache_keeps_existing_prices_on_network_failure(tmp_path):
    db_path = str(tmp_path / "test.db")
    init_db(db_path)
    cache = PriceCache(db_path, "SE3", STOCKHOLM)

    now_day1 = datetime(2026, 6, 10, 12, 10, tzinfo=STOCKHOLM)
    with patch("p1_monitor.prices.get_prices_for_date", return_value=_make_96_prices(2.5)):
        assert cache.get_current_price(now_day1) == pytest.approx(2.5)

    # Transient API failure later the same day must NOT wipe out valid prices
    with patch("p1_monitor.prices.get_prices_for_date", return_value={}):
        cache.refresh(datetime(2026, 6, 10, 13, 0, tzinfo=STOCKHOLM))
        assert cache.get_current_price(datetime(2026, 6, 10, 13, 5, tzinfo=STOCKHOLM)) == pytest.approx(2.5)

    # Next day rollover fetches new day's prices
    now_day2 = datetime(2026, 6, 11, 0, 5, tzinfo=STOCKHOLM)
    with patch("p1_monitor.prices.get_prices_for_date", return_value=_make_96_prices(0.75)):
        assert cache.get_current_price(now_day2) == pytest.approx(0.75)


def test_subscriber_hub_handles_full_queue_without_affecting_other_clients():
    hub = SubscriberHub(max_queue_size=2)
    slow_q = hub.subscribe()
    fast_q = hub.subscribe()

    hub.broadcast({"seq": 1})
    hub.broadcast({"seq": 2})
    # Drain fast_q so only slow_q is full
    assert fast_q.get_nowait()["seq"] == 1
    assert fast_q.get_nowait()["seq"] == 2

    # Broadcasting when slow_q is full must succeed for fast_q and keep newest in slow_q
    hub.broadcast({"seq": 3})
    assert fast_q.get_nowait()["seq"] == 3
    assert slow_q.get_nowait()["seq"] == 2
    assert slow_q.get_nowait()["seq"] == 3


def test_parse_p1_payload_handles_nulls_and_voltage_fallback():
    raw = {
        "active_power_w": None,
        "voltage_l1_v": 231.5,
        "active_voltage_l2_v": 232.0,
        "active_voltage_l3_v": None,
        "active_current_l1_a": 4.2,
        "active_current_l2_a": None,
        "active_current_l3_a": 1.8,
        "total_import_kwh": 1234.56,
    }
    payload = parse_p1_payload(raw, datetime(2026, 5, 1, 10, 0, tzinfo=timezone.utc), 1.2)
    assert payload["active_power_w"] == 0.0
    assert payload["voltage_l1_v"] == 231.5
    assert payload["voltage_l2_v"] == 232.0
    assert payload["voltage_l3_v"] == 0.0
    assert payload["total_current_a"] == pytest.approx(6.0)
    assert payload["total_import_kwh"] == pytest.approx(1234.56)
    assert payload["price_sek_kwh"] == pytest.approx(1.2)


def test_timezone_day_attribution_and_daily_stats_caching(tmp_path):
    db_path = str(tmp_path / "test.db")
    init_db(db_path)

    # Seed prices for July 10 and July 11 (CEST = UTC+2)
    with get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO daily_prices (date_str, json_data) VALUES (?, ?)",
            ("2026-07-10", json.dumps(_make_96_prices(1.0))),
        )
        conn.execute(
            "INSERT INTO daily_prices (date_str, json_data) VALUES (?, ?)",
            ("2026-07-11", json.dumps(_make_96_prices(2.0))),
        )

    # 2026-07-10T22:10:00Z is 2026-07-11 00:10 CEST -> belongs to July 11!
    store_measurement(
        db_path,
        {
            "measured_at": "2026-07-10T22:10:00Z",
            "active_power_w": 1000.0,
            "total_import_kwh": 100.0,
            "voltage_l1_v": 230.0,
            "voltage_l2_v": 230.0,
            "voltage_l3_v": 230.0,
            "active_current_l1_a": 2.0,
            "active_current_l2_a": 2.0,
            "active_current_l3_a": 2.0,
        },
    )
    store_measurement(
        db_path,
        {
            "measured_at": "2026-07-10T22:20:00Z",
            "active_power_w": 1000.0,
            "total_import_kwh": 103.0,
            "voltage_l1_v": 230.0,
            "voltage_l2_v": 230.0,
            "voltage_l3_v": 230.0,
            "active_current_l1_a": 2.0,
            "active_current_l2_a": 2.0,
            "active_current_l3_a": 2.0,
        },
    )

    with patch("p1_monitor.prices.requests.get") as mock_get:
        hist_10 = get_day_history(date(2026, 7, 10), db_path, "SE3", STOCKHOLM)
        hist_11 = get_day_history(date(2026, 7, 11), db_path, "SE3", STOCKHOLM)
        mock_get.assert_not_called()

    assert hist_10["total_kwh"] == 0.0
    assert hist_11["total_kwh"] == 3.0
    assert hist_11["total_cost"] == 6.0  # 3 kWh * 2.0 SEK/kWh

    # Verify completed day gets cached in daily_stats
    cost, kwh = calculate_period_stats(
        date(2026, 7, 11),
        date(2026, 7, 11),
        db_path,
        "SE3",
        STOCKHOLM,
        today=date(2026, 7, 12),
    )
    assert (cost, kwh) == (6.0, 3.0)

    with get_connection(db_path) as conn:
        cached = conn.execute(
            "SELECT total_kwh, total_cost FROM daily_stats WHERE date_str = '2026-07-11'"
        ).fetchone()
        assert cached is not None
        assert cached["total_kwh"] == pytest.approx(3.0)
        assert cached["total_cost"] == pytest.approx(6.0)


def test_flask_api_validation_and_routes(tmp_path):
    cfg = Config(db_path=str(tmp_path / "api.db"), elomrade="SE3")
    app = create_app(config=cfg)
    client = app.test_client()

    # Index renders HTML template
    resp_index = client.get("/")
    assert resp_index.status_code == 200
    assert b"Energimonitor P1" in resp_index.data

    # Health check
    resp_health = client.get("/api/health")
    assert resp_health.status_code == 200
    assert resp_health.get_json()["status"] == "ok"

    # Invalid date -> 400
    assert client.get("/api/history?date=not-a-date").status_code == 400

    # Invalid hours -> 400
    assert client.get("/api/series?hours=abc").status_code == 400
    assert client.get("/api/series?hours=0").status_code == 400
    assert client.get("/api/series?hours=9999").status_code == 400

    # Valid series -> 200
    resp_series = client.get("/api/series?hours=1")
    assert resp_series.status_code == 200
    assert resp_series.get_json() == {"points": []}
