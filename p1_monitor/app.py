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
from .db import get_connection, init_db
from .prices import PriceCache
from .stats import get_day_history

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
        return render_template("index.html", elomrade=cfg.elomrade)

    @app.route("/api/health")
    def api_health():
        return jsonify(
            {
                "status": "ok",
                "elomrade": cfg.elomrade,
                "timezone": cfg.timezone_name,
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

        try:
            history = get_day_history(target_date, cfg.db_path, cfg.elomrade, cfg.tz)
            return jsonify(history)
        except Exception as exc:
            logger.exception("Failed loading history for %s: %s", target_date, exc)
            return jsonify({"error": "Kunde inte läsa historik."}), 500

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
        with get_connection(cfg.db_path) as conn:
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
