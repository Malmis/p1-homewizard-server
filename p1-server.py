#!/usr/bin/env python3
"""Entry point for P1 Monitor Pro."""

import logging
import socket
import threading

from flask import cli

from p1_monitor.app import create_app
from p1_monitor.collector import SubscriberHub, collector_loop, price_scheduler_loop
from p1_monitor.config import Config
from p1_monitor.prices import PriceCache


def configure_logging(level_name: str) -> None:
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    cli.show_server_banner = lambda *args: None
    logging.getLogger("werkzeug").setLevel(logging.WARNING)


def detect_local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def main() -> None:
    config = Config.from_env()
    configure_logging(config.log_level)
    logger = logging.getLogger("p1_monitor")

    price_cache = PriceCache(config.db_path, config.elomrade, config.tz)
    hub = SubscriberHub()
    app = create_app(config=config, price_cache=price_cache, hub=hub)

    stop_event = threading.Event()
    threading.Thread(
        target=collector_loop,
        args=(config, price_cache, hub, stop_event),
        name="p1-collector",
        daemon=True,
    ).start()
    threading.Thread(
        target=price_scheduler_loop,
        args=(price_cache, stop_event),
        name="price-scheduler",
        daemon=True,
    ).start()

    local_ip = detect_local_ip()
    logger.info(
        "Connecting to HomeWizard P1 at %s (elområde=%s, db=%s)",
        config.p1_ip,
        config.elomrade,
        config.db_path,
    )
    logger.info("Listening on http://127.0.0.1:%d and http://%s:%d", config.port, local_ip, config.port)

    try:
        app.run(host=config.host, port=config.port, threaded=True, debug=False)
    finally:
        stop_event.set()


if __name__ == "__main__":
    main()