"""Background P1 meter collector and thread-safe WebSocket broadcaster."""

from datetime import datetime, timezone
import logging
import queue
import threading
import time
from typing import Any, Dict, Optional, Set

import requests

from .config import Config
from .db import get_connection
from .notifications import AlertManager
from .prices import PriceCache

logger = logging.getLogger(__name__)


def _safe_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _optional_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_p1_payload(
    raw: Dict[str, Any],
    now_utc: datetime,
    price_sek_kwh: Optional[float],
) -> Dict[str, Any]:
    """Normalize a HomeWizard P1 /api/v1/data response (including solar export)."""
    now_str = now_utc.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    v1 = _safe_float(
        raw.get("active_voltage_l1_v")
        if raw.get("active_voltage_l1_v") is not None
        else raw.get("voltage_l1_v")
    )
    v2 = _safe_float(
        raw.get("active_voltage_l2_v")
        if raw.get("active_voltage_l2_v") is not None
        else raw.get("voltage_l2_v")
    )
    v3 = _safe_float(
        raw.get("active_voltage_l3_v")
        if raw.get("active_voltage_l3_v") is not None
        else raw.get("voltage_l3_v")
    )

    c1 = _safe_float(raw.get("active_current_l1_a"))
    c2 = _safe_float(raw.get("active_current_l2_a"))
    c3 = _safe_float(raw.get("active_current_l3_a"))

    active_power_w = _safe_float(raw.get("active_power_w"))

    total_import_raw = raw.get("total_power_import_kwh")
    if total_import_raw is None:
        total_import_raw = raw.get("total_import_kwh")
    if total_import_raw is None:
        total_import_raw = raw.get("total_import_t1_kwh")
    total_import_kwh = _optional_float(total_import_raw)

    total_export_raw = raw.get("total_power_export_kwh")
    if total_export_raw is None:
        total_export_raw = raw.get("total_export_kwh")
    if total_export_raw is None:
        total_export_raw = raw.get("total_power_export_t1_kwh")
    total_export_kwh = _optional_float(total_export_raw)

    return {
        "measured_at": now_str,
        "active_power_w": active_power_w,
        "total_import_kwh": total_import_kwh,
        "total_export_kwh": total_export_kwh,
        "voltage_l1_v": v1,
        "voltage_l2_v": v2,
        "voltage_l3_v": v3,
        "active_current_l1_a": c1,
        "active_current_l2_a": c2,
        "active_current_l3_a": c3,
        "total_current_a": round(abs(c1) + abs(c2) + abs(c3), 3),
        "price_sek_kwh": price_sek_kwh,
    }


class SubscriberHub:
    """Thread-safe pub/sub hub for WebSocket clients."""

    def __init__(self, max_queue_size: int = 100) -> None:
        self._lock = threading.Lock()
        self._subscribers: Set[queue.Queue] = set()
        self._max_queue_size = max_queue_size

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=self._max_queue_size)
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def broadcast(self, message: Dict[str, Any]) -> None:
        """Push a message to every subscriber without letting a full queue block others."""
        with self._lock:
            targets = list(self._subscribers)
        for q in targets:
            try:
                q.put_nowait(message)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(message)
                except (queue.Empty, queue.Full):
                    pass


def store_measurement(db_path: str, payload: Dict[str, Any]) -> None:
    """Persist a single measurement into SQLite."""
    vals = (
        payload["measured_at"],
        payload["active_power_w"],
        payload["total_import_kwh"],
        payload.get("total_export_kwh"),
        payload["voltage_l1_v"],
        payload["voltage_l2_v"],
        payload["voltage_l3_v"],
        payload["active_current_l1_a"],
        payload["active_current_l2_a"],
        payload["active_current_l3_a"],
    )
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO p1_measurements (
                measured_at, active_power_w, total_import_kwh, total_export_kwh,
                voltage_l1_v, voltage_l2_v, voltage_l3_v,
                active_current_l1_a, active_current_l2_a, active_current_l3_a
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            vals,
        )


def collector_loop(
    config: Config,
    price_cache: PriceCache,
    hub: SubscriberHub,
    stop_event: Optional[threading.Event] = None,
) -> None:
    """Continuously poll the HomeWizard P1 meter, save to DB, check alerts, and broadcast."""
    url = f"http://{config.p1_ip}/api/v1/data"
    session = requests.Session()
    alerts = AlertManager(config)
    consecutive_errors = 0

    while stop_event is None or not stop_event.is_set():
        started = time.monotonic()
        try:
            resp = session.get(url, timeout=5)
            resp.raise_for_status()
            raw = resp.json()

            now_utc = datetime.now(timezone.utc)
            price = price_cache.get_current_price(now_utc)
            payload = parse_p1_payload(raw, now_utc, price)

            store_measurement(config.db_path, payload)
            hub.broadcast(payload)
            alerts.check_measurement(payload)

            if consecutive_errors > 0:
                logger.info("Reconnected to HomeWizard P1 at %s", config.p1_ip)
                consecutive_errors = 0
        except requests.RequestException as exc:
            consecutive_errors += 1
            alerts.check_offline()
            if consecutive_errors in (1, 6, 30) or consecutive_errors % 60 == 0:
                logger.warning(
                    "Failed polling HomeWizard P1 at %s (attempt %d): %s",
                    config.p1_ip,
                    consecutive_errors,
                    exc,
                )
        except Exception as exc:
            logger.exception("Unexpected error in collector_loop: %s", exc)

        elapsed = time.monotonic() - started
        sleep_for = max(0.5, config.poll_interval_seconds - elapsed)
        if stop_event is not None:
            stop_event.wait(sleep_for)
        else:
            time.sleep(sleep_for)


def price_scheduler_loop(
    price_cache: PriceCache,
    stop_event: Optional[threading.Event] = None,
    interval_seconds: int = 900,
) -> None:
    """Periodically refresh today's spot prices (every 15 min to catch midnight/retries)."""
    while stop_event is None or not stop_event.is_set():
        try:
            price_cache.refresh()
        except Exception as exc:
            logger.exception("Unexpected error in price_scheduler_loop: %s", exc)
        if stop_event is not None:
            stop_event.wait(interval_seconds)
        else:
            time.sleep(interval_seconds)
