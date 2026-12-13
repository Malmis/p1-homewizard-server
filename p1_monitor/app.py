"""Flask application factory and HTTP/WebSocket routes."""

from datetime import datetime, timedelta, timezone
import json
import logging
from pathlib import Path
from typing import Optional

from flask import Flask, jsonify, render_template, request
from flask_sock import Sock

from .collector import SubscriberHub
from .config import Config
from .db import get_read_connection, init_db
from .prices import PriceCache, get_tomorrow_prices_summary
from .stats import get_day_history, get_monthly_overview, get_monthly_peaks

logger = logging.getLogger(__name__)

MAX_SERIES_HOURS = 168  # 7 days


def create_app(
    config: Optional[Config] = None,
    price_cache: Optional[PriceCache] = None,
    hub: Optional[SubscriberHub] = None,
) -> Flask:
    """Create and configure the Flask application."""
    cfg = config or Config.from_env()
    init_db(cfg.db_path)

    base_dir = Path(__file__).resolve().parent.parent
    app = Flask(
        __name__,
        template_folder=str(base_dir / "templates"),
        static_folder=str(base_dir / "static"),
    )
    sock = Sock(app)

    active_hub = hub or SubscriberHub()
    active_price_cache = price_cache or PriceCache(
        cfg.db_path, cfg.elomrade, cfg.tz
    )

    app.config["P1_CONFIG"] = cfg
    app.config["P1_HUB"] = active_hub
    app.config["P1_PRICE_CACHE"] = active_price_cache

    @app.route("/")
    def index():
        ui_defaults = {
            "elomrade": cfg.elomrade,
            "mainFuseA": cfg.main_fuse_a,
            "energyTaxSek": cfg.default_energy_tax_sek,
            "gridFeeSek": cfg.default_grid_fee_sek,
            "supplierMarkupSek": cfg.default_supplier_markup_sek,
            "vatPct": cfg.default_vat_pct,
            "fixedMonthlyFeeSek": cfg.default_fixed_monthly_fee_sek,
        }
        return render_template("index.html", elomrade=cfg.elomrade, ui_defaults=ui_defaults)

    @app.route("/api/health")
    def api_health():
        return jsonify(
            {
                "status": "ok",
                "elomrade": cfg.elomrade,
                "timezone": cfg.timezone_name,
                "main_fuse_a": cfg.main_fuse_a,
                "notifications_enabled": bool(cfg.notify_webhook_url),
            }
        )

    @app.route("/api/history")
    def api_history():
        d_str = request.args.get("date")
        if not d_str:
            target_date = datetime.now(cfg.tz).date()
        else:
            try:
                target_date = datetime.strptime(d_str, "%Y-%m-%d").date()
            except ValueError:
                return (
                    jsonify({"error": "Ogiltigt datumformat. Använd YYYY-MM-DD."}),
                    400,
                )

        compare_mode = request.args.get("compare", "prev_day,prev_week").strip()
        try:
            history = get_day_history(
                target_date, cfg.db_path, cfg.elomrade, cfg.tz, compare_mode=compare_mode
            )
            return jsonify(history)
        except ValueError:
            return (
                jsonify(
                    {
                        "error": "Ogiltig jämförelseparameter. Använd prev_day, prev_week, prev_month, prev_2m, prev_3m, prev_6m, prev_year, auto, none eller YYYY-MM-DD."
                    }
                ),
                400,
            )
        except Exception as exc:
            logger.exception("Failed loading history for %s: %s", target_date, exc)
            return jsonify({"error": "Kunde inte läsa historik."}), 500

    @app.route("/api/prices/tomorrow")
    def api_prices_tomorrow():
        try:
            summary = get_tomorrow_prices_summary(cfg.db_path, cfg.elomrade, cfg.tz)
            return jsonify(summary)
        except Exception as exc:
            logger.exception("Failed loading tomorrow's prices: %s", exc)
            return jsonify({"error": "Kunde inte hämta morgondagens priser."}), 500

    @app.route("/api/peaks")
    def api_peaks():
        month_str = request.args.get("month")
        now_local = datetime.now(cfg.tz)
        if not month_str:
            year, month = now_local.year, now_local.month
        else:
            try:
                parsed = datetime.strptime(month_str, "%Y-%m")
                year, month = parsed.year, parsed.month
            except ValueError:
                return (
                    jsonify({"error": "Ogiltigt månadsformat. Använd YYYY-MM."}),
                    400,
                )

        try:
            peaks = get_monthly_peaks(year, month, cfg.db_path, cfg.elomrade, cfg.tz, now=now_local)
            return jsonify(peaks)
        except Exception as exc:
            logger.exception("Failed computing peaks for %04d-%02d: %s", year, month, exc)
            return jsonify({"error": "Kunde inte beräkna effekttoppar."}), 500

    @app.route("/api/monthly")
    def api_monthly():
        raw_year = request.args.get("year")
        now_local = datetime.now(cfg.tz)
        if not raw_year:
            year = now_local.year
        else:
            try:
                year = int(raw_year)
                if year < 2000 or year > 2100:
                    raise ValueError("out of range")
            except ValueError:
                return jsonify({"error": "Ogiltigt årtal."}), 400

        try:
            overview = get_monthly_overview(year, cfg.db_path, cfg.elomrade, cfg.tz, today=now_local.date())
            return jsonify(overview)
        except Exception as exc:
            logger.exception("Failed loading monthly overview for %d: %s", year, exc)
            return jsonify({"error": "Kunde inte läsa månadsöversikt."}), 500

    @app.route("/api/series")
    def api_series():
        raw_hours = request.args.get("hours", "1")
        try:
            hours = int(raw_hours)
        except (TypeError, ValueError):
            return jsonify({"error": "Parametern 'hours' måste vara ett heltal."}), 400

        if hours < 1 or hours > MAX_SERIES_HOURS:
            return (
                jsonify(
                    {
                        "error": f"Parametern 'hours' måste vara mellan 1 och {MAX_SERIES_HOURS}."
                    }
                ),
                400,
            )

        since_utc = (
            (datetime.now(timezone.utc) - timedelta(hours=hours))
            .isoformat()
            .replace("+00:00", "Z")
        )
        with get_read_connection(cfg.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM p1_measurements WHERE measured_at >= ? "
                "ORDER BY measured_at ASC",
                (since_utc,),
            ).fetchall()
        return jsonify({"points": [dict(r) for r in rows]})

    @sock.route("/ws")
    def ws_route(ws):
        q = active_hub.subscribe()
        try:
            while True:
                msg = q.get()
                ws.send(json.dumps(msg))
        except Exception as exc:
            logger.debug("WebSocket client disconnected: %s", exc)
        finally:
            active_hub.unsubscribe(q)

    return app
