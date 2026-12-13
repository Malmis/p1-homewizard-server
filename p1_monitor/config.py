"""Configuration management for P1 Monitor Pro."""

from dataclasses import dataclass
import os
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def load_env_file(env_path: str | Path | None = None) -> None:
    """Load KEY=VALUE pairs from a local .env file without overriding existing env vars."""
    if env_path is None:
        custom = os.getenv("ENV_FILE")
        path = Path(custom) if custom else Path(__file__).resolve().parent.parent / ".env"
    else:
        path = Path(env_path)

    if not path.is_file():
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)


def _get_int_env(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
        return max(minimum, value)
    except ValueError:
        return default


def _get_float_env(name: str, default: float, minimum: float = 0.0) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw)
        return max(minimum, value)
    except ValueError:
        return default


def _get_optional_float_env(name: str) -> float | None:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return None
    try:
        return float(raw)
    except ValueError:
        return None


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

    # Main fuse & notifications
    main_fuse_a: int = 20
    notify_webhook_url: str = ""
    notify_fuse_threshold_pct: float = 90.0
    notify_offline_seconds: int = 120
    notify_price_high_sek: float | None = None
    notify_cooldown_seconds: int = 900

    # Default tax/fee settings (exkl. moms, Sweden 2025/2026 baseline)
    default_energy_tax_sek: float = 0.439
    default_grid_fee_sek: float = 0.30
    default_supplier_markup_sek: float = 0.05
    default_vat_pct: float = 25.0
    default_fixed_monthly_fee_sek: float = 0.0

    @property
    def tz(self) -> ZoneInfo:
        try:
            return ZoneInfo(self.timezone_name)
        except ZoneInfoNotFoundError:
            return ZoneInfo("UTC")

    @classmethod
    def from_env(cls, env_path: str | Path | None = None) -> "Config":
        load_env_file(env_path)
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
            main_fuse_a=_get_int_env("MAIN_FUSE_A", cls.main_fuse_a, minimum=6),
            notify_webhook_url=os.getenv("NOTIFY_WEBHOOK_URL", "").strip(),
            notify_fuse_threshold_pct=_get_float_env(
                "NOTIFY_FUSE_THRESHOLD_PCT", cls.notify_fuse_threshold_pct, minimum=10.0
            ),
            notify_offline_seconds=_get_int_env(
                "NOTIFY_OFFLINE_SECONDS", cls.notify_offline_seconds, minimum=30
            ),
            notify_price_high_sek=_get_optional_float_env("NOTIFY_PRICE_HIGH_SEK"),
            notify_cooldown_seconds=_get_int_env(
                "NOTIFY_COOLDOWN_SECONDS", cls.notify_cooldown_seconds, minimum=60
            ),
            default_energy_tax_sek=_get_float_env(
                "ENERGY_TAX_SEK", cls.default_energy_tax_sek, minimum=0.0
            ),
            default_grid_fee_sek=_get_float_env(
                "GRID_FEE_SEK", cls.default_grid_fee_sek, minimum=0.0
            ),
            default_supplier_markup_sek=_get_float_env(
                "SUPPLIER_MARKUP_SEK", cls.default_supplier_markup_sek, minimum=0.0
            ),
            default_vat_pct=_get_float_env(
                "VAT_PCT", cls.default_vat_pct, minimum=0.0
            ),
            default_fixed_monthly_fee_sek=_get_float_env(
                "FIXED_MONTHLY_FEE_SEK", cls.default_fixed_monthly_fee_sek, minimum=0.0
            ),
        )
