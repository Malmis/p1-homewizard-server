"""Configuration management for P1 Monitor Pro."""

from dataclasses import dataclass
import os
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _get_int_env(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
        return max(minimum, value)
    except ValueError:
        return default


@dataclass(frozen=True)
class Config:
    p1_ip: str = "192.168.2.141"
    db_path: str = "p1.db"
    elomrade: str = "SE3"
    port: int = 8000
    host: str = "0.0.0.0"
    poll_interval_seconds: int = 10
    timezone_name: str = "Europe/Stockholm"
    log_level: str = "INFO"

    @property
    def tz(self) -> ZoneInfo:
        try:
            return ZoneInfo(self.timezone_name)
        except ZoneInfoNotFoundError:
            return ZoneInfo("UTC")

    @classmethod
    def from_env(cls) -> "Config":
        elomrade = os.getenv("ELOMRADE", cls.elomrade).strip().upper()
        if elomrade not in {"SE1", "SE2", "SE3", "SE4"}:
            elomrade = cls.elomrade

        return cls(
            p1_ip=os.getenv("P1_IP", cls.p1_ip).strip(),
            db_path=os.getenv("DB_PATH", cls.db_path).strip(),
            elomrade=elomrade,
            port=_get_int_env("PORT", cls.port, minimum=1),
            host=os.getenv("HOST", cls.host).strip(),
            poll_interval_seconds=_get_int_env(
                "POLL_INTERVAL", cls.poll_interval_seconds, minimum=1
            ),
            timezone_name=os.getenv("TZ", cls.timezone_name).strip(),
            log_level=os.getenv("LOG_LEVEL", cls.log_level).strip().upper(),
        )
