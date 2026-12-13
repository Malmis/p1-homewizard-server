"""Optional webhook notifications (ntfy, Discord, Slack, generic JSON) with cooldown."""

import logging
import time
from typing import Any, Dict, Optional

import requests

from .config import Config

logger = logging.getLogger(__name__)


def send_webhook(url: str, title: str, message: str, timeout: int = 5) -> bool:
    """Send a notification to Discord, Slack, ntfy, or a generic JSON webhook."""
    if not url:
        return False
    lower = url.lower()
    try:
        if "discord.com/api/webhooks" in lower or "discordapp.com/api/webhooks" in lower:
            resp = requests.post(
                url,
                json={"content": f"**{title}**\n{message}"},
                timeout=timeout,
            )
        elif "hooks.slack.com" in lower:
            resp = requests.post(
                url,
                json={"text": f"*{title}*\n{message}"},
                timeout=timeout,
            )
        elif "ntfy.sh" in lower or "/ntfy" in lower:
            resp = requests.post(
                url,
                data=message.encode("utf-8"),
                headers={"Title": title.encode("ascii", "ignore").decode("ascii") or "P1 Monitor"},
                timeout=timeout,
            )
        else:
            resp = requests.post(
                url,
                json={"title": title, "message": message},
                timeout=timeout,
            )
        resp.raise_for_status()
        return True
    except requests.RequestException as exc:
        logger.warning("Failed sending notification webhook: %s", exc)
        return False


class AlertManager:
    """Evaluates live measurements and connection state to dispatch throttled alerts."""

    def __init__(self, config: Config) -> None:
        self._config = config
        self._last_sent: Dict[str, float] = {}
        self._last_ok_monotonic: float = time.monotonic()
        self._offline_alerted: bool = False

    @property
    def enabled(self) -> bool:
        return bool(self._config.notify_webhook_url)

    def _can_send(self, key: str, now_mono: float) -> bool:
        last = self._last_sent.get(key)
        if last is None:
            return True
        return (now_mono - last) >= self._config.notify_cooldown_seconds

    def _dispatch(self, key: str, title: str, message: str, now_mono: float) -> bool:
        if not self.enabled or not self._can_send(key, now_mono):
            return False
        if send_webhook(self._config.notify_webhook_url, title, message):
            self._last_sent[key] = now_mono
            return True
        return False

    def check_measurement(self, payload: Dict[str, Any], now_mono: Optional[float] = None) -> None:
        """Check fuse load and high price thresholds on a fresh measurement."""
        now = now_mono if now_mono is not None else time.monotonic()
        self._last_ok_monotonic = now

        if self._offline_alerted:
            self._offline_alerted = False
            self._dispatch(
                "p1_recovered",
                "P1 Monitor: Kontakt återställd",
                f"HomeWizard P1 ({self._config.p1_ip}) svarar igen.",
                now,
            )

        if not self.enabled:
            return

        # Check phase currents against main fuse threshold
        fuse_a = max(1, self._config.main_fuse_a)
        threshold_pct = self._config.notify_fuse_threshold_pct
        phases = [
            ("L1", payload.get("active_current_l1_a") or 0.0),
            ("L2", payload.get("active_current_l2_a") or 0.0),
            ("L3", payload.get("active_current_l3_a") or 0.0),
        ]
        overloaded = [
            f"{name}: {val:.1f} A ({(val / fuse_a) * 100:.0f}%)"
            for name, val in phases
            if (val / fuse_a) * 100.0 >= threshold_pct
        ]
        if overloaded:
            self._dispatch(
                "fuse_overload",
                "P1 Monitor: Hög fasbelastning",
                f"Huvudsäkring {fuse_a} A nära gränsen ({threshold_pct:.0f}%): {', '.join(overloaded)}.",
                now,
            )

        # Check optional high spot price alert
        price = payload.get("price_sek_kwh")
        high_limit = self._config.notify_price_high_sek
        if high_limit is not None and isinstance(price, (int, float)) and price >= high_limit:
            self._dispatch(
                "price_high",
                "P1 Monitor: Högt elpris",
                f"Aktuellt spotpris är {price:.2f} kr/kWh (gräns {high_limit:.2f} kr/kWh).",
                now,
            )

    def check_offline(self, now_mono: Optional[float] = None) -> None:
        """Send an alert if the P1 meter has been unreachable longer than configured."""
        if not self.enabled:
            return
        now = now_mono if now_mono is not None else time.monotonic()
        if (
            not self._offline_alerted
            and (now - self._last_ok_monotonic) >= self._config.notify_offline_seconds
        ):
            if self._dispatch(
                "p1_offline",
                "P1 Monitor: Ingen kontakt med P1-mätaren",
                f"HomeWizard P1 ({self._config.p1_ip}) har inte svarat på över "
                f"{self._config.notify_offline_seconds} sekunder.",
                now,
            ):
                self._offline_alerted = True
