"""Unit and integration tests for P1 Monitor Pro."""

from datetime import date, datetime, timezone
import json
import sqlite3
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from p1_monitor.app import create_app
from p1_monitor.collector import SubscriberHub, parse_p1_payload, store_measurement
from p1_monitor.config import Config
from p1_monitor.db import get_connection, init_db
from p1_monitor.notifications import AlertManager
from p1_monitor.prices import (
    PriceCache,
    find_cheapest_windows,
    get_price_key,
    get_prices_for_date,
    get_tomorrow_prices_summary,
    normalize_prices,
)
from p1_monitor.stats import (
    calculate_period_stats,
    get_day_history,
    get_monthly_overview,
    get_monthly_peaks,
    local_day_utc_bounds,
    same_day_previous_year,
)

STOCKHOLM = ZoneInfo("Europe/Stockholm")


def _make_96_prices(price: float = 1.5) -> dict:
    return {
        f"{h:02d}:{m:02d}": price
        for h in range(24)
        for m in (0, 15, 30, 45)
    }


def _seed_measurement(
    db_path: str,
    measured_at: str,
    power_w: float,
    import_kwh: float,
    export_kwh: float | None = None,
) -> None:
    store_measurement(
        db_path,
        {
            "measured_at": measured_at,
            "active_power_w": power_w,
            "total_import_kwh": import_kwh,
            "total_export_kwh": export_kwh,
            "voltage_l1_v": 230.0,
            "voltage_l2_v": 230.0,
            "voltage_l3_v": 230.0,
            "active_current_l1_a": 2.0,
            "active_current_l2_a": 2.0,
            "active_current_l3_a": 2.0,
        },
    )


def test_local_day_utc_bounds_winter_and_summer():
    start_w, end_w = local_day_utc_bounds(date(2026, 1, 15), STOCKHOLM)
    assert start_w == "2026-01-14T23:00:00Z"
    assert end_w == "2026-01-15T23:00:00Z"

    start_s, end_s = local_day_utc_bounds(date(2026, 7, 15), STOCKHOLM)
    assert start_s == "2026-07-14T22:00:00Z"
    assert end_s == "2026-07-15T22:00:00Z"

    start_dst, end_dst = local_day_utc_bounds(date(2026, 3, 29), STOCKHOLM)
    assert start_dst == "2026-03-28T23:00:00Z"
    assert end_dst == "2026-03-29T22:00:00Z"


def test_same_day_previous_year_handles_leap_day():
    assert same_day_previous_year(date(2026, 12, 13)) == date(2025, 12, 13)
    assert same_day_previous_year(date(2024, 2, 29)) == date(2023, 2, 28)


def test_db_migration_adds_export_column_to_legacy_schema(tmp_path):
    db_path = str(tmp_path / "legacy.db")
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE p1_measurements ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, measured_at TEXT, active_power_w REAL, "
        "total_import_kwh REAL, voltage_l1_v REAL, voltage_l2_v REAL, voltage_l3_v REAL, "
        "active_current_l1_a REAL, active_current_l2_a REAL, active_current_l3_a REAL)"
    )
    conn.execute(
        "CREATE TABLE daily_stats (date_str TEXT PRIMARY KEY, total_kwh REAL, total_cost REAL, updated_at TEXT)"
    )
    conn.commit()
    conn.close()

    init_db(db_path)

    with get_connection(db_path) as c:
        m_cols = {r["name"] for r in c.execute("PRAGMA table_info(p1_measurements)").fetchall()}
        ds_cols = {r["name"] for r in c.execute("PRAGMA table_info(daily_stats)").fetchall()}
        assert "total_export_kwh" in m_cols
        assert "total_export_kwh" in ds_cols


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

    quarterly_92 = [
        {"time_start": f"2026-03-29T{h:02d}:{m:02d}:00+01:00", "SEK_per_kWh": 2.0}
        for h in range(24)
        if h != 2
        for m in (0, 15, 30, 45)
    ]
    assert len(normalize_prices(quarterly_92)) == 92


def test_find_cheapest_windows():
    prices = _make_96_prices(2.0)
    # Make 02:00-05:00 cheap (0.20 kr/kWh)
    for h in (2, 3, 4):
        for m in (0, 15, 30, 45):
            prices[f"{h:02d}:{m:02d}"] = 0.20

    windows = find_cheapest_windows(prices, (1, 3))
    assert len(windows) == 2
    assert windows[0]["hours"] == 1
    assert windows[0]["avg_sek_kwh"] == pytest.approx(0.20)
    assert windows[1] == {"hours": 3, "start": "02:00", "end": "05:00", "avg_sek_kwh": 0.2}


def test_tomorrow_prices_summary(tmp_path):
    db_path = str(tmp_path / "test.db")
    init_db(db_path)

    with patch("p1_monitor.prices.get_prices_for_date", return_value={}):
        res_empty = get_tomorrow_prices_summary(db_path, "SE3", STOCKHOLM, today=date(2026, 12, 13))
        assert res_empty["date"] == "2026-12-14"
        assert res_empty["available"] is False
        assert res_empty["cheapest_windows"] == []

    with patch("p1_monitor.prices.get_prices_for_date", return_value=_make_96_prices(0.9)):
        res_ok = get_tomorrow_prices_summary(db_path, "SE3", STOCKHOLM, today=date(2026, 12, 13))
        assert res_ok["available"] is True
        assert len(res_ok["cheapest_windows"]) == 4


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

    with patch("p1_monitor.prices.get_prices_for_date", return_value={}):
        cache.refresh(datetime(2026, 6, 10, 13, 0, tzinfo=STOCKHOLM))
        assert cache.get_current_price(datetime(2026, 6, 10, 13, 5, tzinfo=STOCKHOLM)) == pytest.approx(2.5)

    now_day2 = datetime(2026, 6, 11, 0, 5, tzinfo=STOCKHOLM)
    with patch("p1_monitor.prices.get_prices_for_date", return_value=_make_96_prices(0.75)):
        assert cache.get_current_price(now_day2) == pytest.approx(0.75)


def test_subscriber_hub_handles_full_queue_without_affecting_other_clients():
    hub = SubscriberHub(max_queue_size=2)
    slow_q = hub.subscribe()
    fast_q = hub.subscribe()

    hub.broadcast({"seq": 1})
    hub.broadcast({"seq": 2})
    assert fast_q.get_nowait()["seq"] == 1
    assert fast_q.get_nowait()["seq"] == 2

    hub.broadcast({"seq": 3})
    assert fast_q.get_nowait()["seq"] == 3
    assert slow_q.get_nowait()["seq"] == 2
    assert slow_q.get_nowait()["seq"] == 3


def test_parse_p1_payload_handles_nulls_voltage_fallback_and_solar_export():
    raw = {
        "active_power_w": -1450.0,
        "voltage_l1_v": 231.5,
        "active_voltage_l2_v": 232.0,
        "active_voltage_l3_v": None,
        "active_current_l1_a": -4.2,
        "active_current_l2_a": None,
        "active_current_l3_a": 1.8,
        "total_import_kwh": 1234.56,
        "total_power_export_kwh": 567.89,
    }
    payload = parse_p1_payload(raw, datetime(2026, 5, 1, 10, 0, tzinfo=timezone.utc), 1.2)
    assert payload["active_power_w"] == -1450.0
    assert payload["voltage_l1_v"] == 231.5
    assert payload["voltage_l2_v"] == 232.0
    assert payload["voltage_l3_v"] == 0.0
    assert payload["total_current_a"] == pytest.approx(6.0)
    assert payload["total_import_kwh"] == pytest.approx(1234.56)
    assert payload["total_export_kwh"] == pytest.approx(567.89)


def test_timezone_day_attribution_prev_year_and_daily_stats_caching(tmp_path):
    db_path = str(tmp_path / "test.db")
    init_db(db_path)

    with get_connection(db_path) as conn:
        for ds, p in (("2025-07-11", 1.5), ("2026-07-10", 1.0), ("2026-07-11", 2.0)):
            conn.execute(
                "INSERT INTO daily_prices (date_str, json_data) VALUES (?, ?)",
                (ds, json.dumps(_make_96_prices(p))),
            )

    # Previous year same day (2025-07-11 08:00-08:10 CEST = 06:00-06:10Z)
    _seed_measurement(db_path, "2025-07-11T06:00:00Z", 1500.0, 50.0, 10.0)
    _seed_measurement(db_path, "2025-07-11T06:10:00Z", 1700.0, 52.0, 10.5)

    # Current year: 2026-07-10T22:10:00Z is 2026-07-11 00:10 CEST -> belongs to July 11!
    _seed_measurement(db_path, "2026-07-10T22:10:00Z", 1000.0, 100.0, 20.0)
    _seed_measurement(db_path, "2026-07-10T22:20:00Z", 1000.0, 103.0, 21.0)

    with patch("p1_monitor.prices.requests.get") as mock_get:
        hist_10 = get_day_history(date(2026, 7, 10), db_path, "SE3", STOCKHOLM, compare_mode="prev_year")
        hist_11 = get_day_history(date(2026, 7, 11), db_path, "SE3", STOCKHOLM, compare_mode="prev_year")
        mock_get.assert_not_called()

    assert hist_10["total_kwh"] == 0.0
    assert hist_10["prev_year"] is None

    assert hist_11["total_kwh"] == 3.0
    assert hist_11["total_cost"] == 6.0
    assert hist_11["total_export_kwh"] == 1.0

    # Previous year comparison populated and aligned onto 2026-07-11!
    assert hist_11["prev_year"] is not None
    assert hist_11["prev_year"]["date"] == "2025-07-11"
    assert hist_11["prev_year"]["total_kwh"] == 2.0
    assert hist_11["prev_year"]["total_cost"] == 3.0
    assert len(hist_11["prev_year"]["points"]) == 2
    assert hist_11["prev_year"]["points"][0]["measured_at"].startswith("2026-07-11T06:00:00Z")

    cost, kwh, exp = calculate_period_stats(
        date(2026, 7, 11),
        date(2026, 7, 11),
        db_path,
        "SE3",
        STOCKHOLM,
        today=date(2026, 7, 12),
    )
    assert (cost, kwh, exp) == (6.0, 3.0, 1.0)


def test_monthly_peaks_and_yearly_overview(tmp_path):
    db_path = str(tmp_path / "peaks.db")
    init_db(db_path)

    with get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO daily_prices (date_str, json_data) VALUES (?, ?)",
            ("2026-01-05", json.dumps(_make_96_prices(1.0))),
        )

    # Hour 08 CET (07Z): 4.0 kWh, Hour 09 CET (08Z): 6.0 kWh, Hour 10 CET (09Z): 2.0 kWh
    _seed_measurement(db_path, "2026-01-05T07:05:00Z", 4000.0, 10.0)
    _seed_measurement(db_path, "2026-01-05T07:55:00Z", 4000.0, 14.0)
    _seed_measurement(db_path, "2026-01-05T08:55:00Z", 6000.0, 20.0)
    _seed_measurement(db_path, "2026-01-05T09:55:00Z", 2000.0, 22.0)

    with patch("p1_monitor.prices.requests.get") as mock_get:
        peaks = get_monthly_peaks(
            2026, 1, db_path, "SE3", STOCKHOLM, now=datetime(2026, 1, 5, 10, 30, tzinfo=STOCKHOLM)
        )
        overview = get_monthly_overview(
            2026, db_path, "SE3", STOCKHOLM, today=date(2026, 1, 10)
        )
        mock_get.assert_not_called()

    assert len(peaks["top_hours"]) == 3
    assert [h["kw"] for h in peaks["top_hours"]] == [6.0, 4.0, 2.0]
    assert peaks["average_top3_kw"] == 4.0
    assert peaks["current_hour_kw"] == 2.0

    assert overview["year"] == 2026
    assert overview["months"][0]["total_kwh"] == 12.0
    assert overview["year_total_kwh"] == 12.0


def test_alert_manager_fuse_price_offline_and_cooldown():
    cfg = Config(
        p1_ip="192.168.2.143",
        main_fuse_a=20,
        notify_webhook_url="https://ntfy.sh/test-p1-topic",
        notify_fuse_threshold_pct=90.0,
        notify_offline_seconds=60,
        notify_price_high_sek=3.0,
        notify_cooldown_seconds=300,
    )
    mgr = AlertManager(cfg)

    with patch("p1_monitor.notifications.send_webhook", return_value=True) as mock_send:
        payload = {
            "active_current_l1_a": 18.5,  # 92.5% of 20A
            "active_current_l2_a": 5.0,
            "active_current_l3_a": 3.0,
            "price_sek_kwh": 3.50,
        }
        mgr.check_measurement(payload, now_mono=100.0)
        assert mock_send.call_count == 2  # fuse + price

        # Within cooldown -> no duplicate sends
        mgr.check_measurement(payload, now_mono=150.0)
        assert mock_send.call_count == 2

        # Offline past 60s -> sends offline alert once
        mgr.check_offline(now_mono=250.0)
        assert mock_send.call_count == 3
        mgr.check_offline(now_mono=280.0)
        assert mock_send.call_count == 3


def test_flask_api_validation_and_routes(tmp_path):
    cfg = Config(db_path=str(tmp_path / "api.db"), elomrade="SE3")
    app = create_app(config=cfg)
    client = app.test_client()

    resp_index = client.get("/")
    assert resp_index.status_code == 200
    assert b"Energimonitor P1" in resp_index.data
    assert b"P1_DEFAULTS" in resp_index.data

    resp_health = client.get("/api/health")
    assert resp_health.status_code == 200
    assert resp_health.get_json()["status"] == "ok"

    assert client.get("/api/history?date=not-a-date").status_code == 400
    assert client.get("/api/peaks?month=bad").status_code == 400
    assert client.get("/api/monthly?year=1990").status_code == 400
    assert client.get("/api/series?hours=abc").status_code == 400
    assert client.get("/api/series?hours=0").status_code == 400
    assert client.get("/api/series?hours=9999").status_code == 400

    assert client.get("/api/series?hours=1").status_code == 200
    assert client.get("/api/peaks?month=2026-01").status_code == 200
    assert client.get("/api/monthly?year=2026").status_code == 200

    with patch("p1_monitor.prices.get_prices_for_date", return_value={}):
        resp_tom = client.get("/api/prices/tomorrow")
        assert resp_tom.status_code == 200
        assert resp_tom.get_json()["available"] is False


def test_concurrent_reads_and_writes_no_database_locked(tmp_path):
    """Simulate collector writes running concurrently with history, peaks, and yearly overview."""
    import concurrent.futures

    db_path = str(tmp_path / "concurrent.db")
    init_db(db_path)

    for day in range(1, 10):
        _seed_measurement(db_path, f"2026-01-{day:02d}T08:00:00Z", 1500.0, day * 10.0)
        _seed_measurement(db_path, f"2026-01-{day:02d}T08:30:00Z", 1500.0, day * 10.0 + 2.0)

    def writer_task():
        for i in range(25):
            _seed_measurement(
                db_path,
                f"2026-01-10T09:00:{i:02d}Z",
                1200.0,
                100.0 + i * 0.01,
            )

    with patch("p1_monitor.prices.requests.get") as mock_get:
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = [
            {"time_start": f"2026-01-01T{h:02d}:00:00+01:00", "SEK_per_kWh": 1.2}
            for h in range(24)
        ]

        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
            futures = [
                ex.submit(writer_task),
                ex.submit(get_day_history, date(2026, 1, 10), db_path, "SE3", STOCKHOLM),
                ex.submit(get_monthly_peaks, 2026, 1, db_path, "SE3", STOCKHOLM),
                ex.submit(get_monthly_overview, 2026, db_path, "SE3", STOCKHOLM, date(2026, 1, 10)),
                ex.submit(writer_task),
            ]
            for fut in concurrent.futures.as_completed(futures):
                fut.result()  # Raises if any sqlite3.OperationalError occurred


def test_previous_month_and_custom_day_comparison(tmp_path):
    from p1_monitor.stats import subtract_months

    assert subtract_months(date(2026, 3, 31), 1) == date(2026, 2, 28)
    assert subtract_months(date(2026, 1, 15), 2) == date(2025, 11, 15)
    assert subtract_months(date(2026, 12, 13), 1) == date(2026, 11, 13)

    db_path = str(tmp_path / "compare.db")
    init_db(db_path)

    with get_connection(db_path) as conn:
        for ds, p in (("2026-10-13", 0.8), ("2026-11-13", 1.2), ("2026-12-13", 1.5)):
            conn.execute(
                "INSERT INTO daily_prices (date_str, json_data) VALUES (?, ?)",
                (ds, json.dumps(_make_96_prices(p))),
            )

    # Seed previous month (2026-11-13) and 2 months ago (2026-10-13), NO previous year!
    _seed_measurement(db_path, "2026-10-13T08:00:00Z", 900.0, 10.0)
    _seed_measurement(db_path, "2026-10-13T08:30:00Z", 900.0, 11.5)
    _seed_measurement(db_path, "2026-11-13T08:00:00Z", 1200.0, 20.0)
    _seed_measurement(db_path, "2026-11-13T08:30:00Z", 1200.0, 22.5)
    _seed_measurement(db_path, "2026-12-13T08:00:00Z", 1500.0, 30.0)
    _seed_measurement(db_path, "2026-12-13T08:30:00Z", 1500.0, 33.0)

    with patch("p1_monitor.prices.requests.get") as mock_get:
        # auto falls back to prev_month when prev_year has no data
        h_auto = get_day_history(date(2026, 12, 13), db_path, "SE3", STOCKHOLM, compare_mode="auto")
        assert h_auto["comparison"] is not None
        assert h_auto["comparison"]["date"] == "2026-11-13"
        assert h_auto["comparison"]["total_kwh"] == 2.5

        # prev_2m picks 2026-10-13
        h_2m = get_day_history(date(2026, 12, 13), db_path, "SE3", STOCKHOLM, compare_mode="prev_2m")
        assert h_2m["comparison"]["date"] == "2026-10-13"
        assert h_2m["comparison"]["total_kwh"] == 1.5

        # custom explicit date
        h_custom = get_day_history(date(2026, 12, 13), db_path, "SE3", STOCKHOLM, compare_mode="2026-10-13")
        assert h_custom["comparison"]["date"] == "2026-10-13"

        # none disables comparison
        h_none = get_day_history(date(2026, 12, 13), db_path, "SE3", STOCKHOLM, compare_mode="none")
        assert h_none["comparison"] is None
        mock_get.assert_not_called()

    # Invalid compare param -> HTTP 400
    app = create_app(config=Config(db_path=db_path, elomrade="SE3"))
    client = app.test_client()
    assert client.get("/api/history?date=2026-12-13&compare=invalid").status_code == 400


def test_default_prev_day_and_prev_week_comparison(tmp_path):
    db_path = str(tmp_path / "week_day.db")
    init_db(db_path)

    with get_connection(db_path) as conn:
        for ds, p in (("2026-12-06", 1.0), ("2026-12-12", 1.2), ("2026-12-13", 1.5)):
            conn.execute(
                "INSERT INTO daily_prices (date_str, json_data) VALUES (?, ?)",
                (ds, json.dumps(_make_96_prices(p))),
            )

    # Previous week (2026-12-06)
    _seed_measurement(db_path, "2026-12-06T08:00:00Z", 1000.0, 10.0)
    _seed_measurement(db_path, "2026-12-06T08:30:00Z", 1000.0, 14.0)
    # Previous day (2026-12-12)
    _seed_measurement(db_path, "2026-12-12T08:00:00Z", 1200.0, 20.0)
    _seed_measurement(db_path, "2026-12-12T08:30:00Z", 1200.0, 22.0)
    # Target day (2026-12-13)
    _seed_measurement(db_path, "2026-12-13T08:00:00Z", 1500.0, 30.0)
    _seed_measurement(db_path, "2026-12-13T08:30:00Z", 1500.0, 33.0)

    with patch("p1_monitor.prices.requests.get") as mock_get:
        hist = get_day_history(date(2026, 12, 13), db_path, "SE3", STOCKHOLM)
        mock_get.assert_not_called()

    assert len(hist["comparisons"]) == 2
    assert hist["comparisons"][0]["date"] == "2026-12-12"
    assert hist["comparisons"][0]["label"] == "Igår"
    assert hist["comparisons"][0]["total_kwh"] == 2.0
    assert hist["comparisons"][1]["date"] == "2026-12-06"
    assert hist["comparisons"][1]["label"] == "Förra veckan"
    assert hist["comparisons"][1]["total_kwh"] == 4.0


def test_config_loads_dotenv_file_and_respects_existing_env(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# Local settings\n"
        "P1_IP=192.168.2.143\n"
        'ELOMRADE="SE4"\n'
        "MAIN_FUSE_A=25\n"
        "ENERGY_TAX_SEK=0.36\n"
        "GRID_FEE_SEK=0.205\n"
        "SUPPLIER_MARKUP_SEK=0.0735\n"
        "FIXED_MONTHLY_FEE_SEK=639.58\n",
        encoding="utf-8",
    )

    for key in (
        "P1_IP",
        "ELOMRADE",
        "MAIN_FUSE_A",
        "ENERGY_TAX_SEK",
        "GRID_FEE_SEK",
        "SUPPLIER_MARKUP_SEK",
        "FIXED_MONTHLY_FEE_SEK",
    ):
        monkeypatch.delenv(key, raising=False)

    # Existing OS env var takes precedence over .env
    monkeypatch.setenv("ELOMRADE", "SE3")

    cfg = Config.from_env(env_path=env_file)
    assert cfg.p1_ip == "192.168.2.143"
    assert cfg.elomrade == "SE3"
    assert cfg.main_fuse_a == 25
    assert cfg.default_energy_tax_sek == pytest.approx(0.36)
    assert cfg.default_grid_fee_sek == pytest.approx(0.205)
    assert cfg.default_supplier_markup_sek == pytest.approx(0.0735)
    assert cfg.default_fixed_monthly_fee_sek == pytest.approx(639.58)




