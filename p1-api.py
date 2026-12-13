#!/usr/bin/env python3
"""Simple CLI utility to inspect live data from a HomeWizard P1 Wi-Fi Meter."""

import argparse
import json
import os

import requests
from requests.exceptions import RequestException

DEFAULT_P1_IP = "192.168.2.141"


def get_p1_v1_data(ip: str, timeout: int = 5) -> dict:
    url = f"http://{ip}/api/v1/data"
    try:
        resp = requests.get(url, timeout=timeout)
        resp.raise_for_status()
        return resp.json()
    except RequestException as exc:
        raise SystemExit(f"HTTP-fel: {exc}")
    except ValueError:
        raise SystemExit("Kunde inte tolka JSON-svar.")


def fmt(value, decimals: int = 1, unit: str = "") -> str:
    if value is None:
        return "—"
    try:
        formatted = f"{float(value):.{decimals}f}"
    except (TypeError, ValueError):
        return "—"
    return f"{formatted}{(' ' + unit) if unit else ''}"


def main() -> None:
    try:
        from p1_monitor.config import load_env_file

        load_env_file()
    except ImportError:
        pass

    parser = argparse.ArgumentParser(
        description="Läs och visa realtidsdata från HomeWizard P1."
    )
    parser.add_argument(
        "ip",
        nargs="?",
        default=os.getenv("P1_IP", DEFAULT_P1_IP),
        help="IP-adress till HomeWizard P1 (standard: P1_IP env eller 192.168.2.141)",
    )
    parser.add_argument(
        "--raw",
        action="store_true",
        help="Skriv ut rå JSON-data från mätaren",
    )
    args = parser.parse_args()

    data = get_p1_v1_data(args.ip)
    if args.raw:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return

    i_l1 = data.get("active_current_l1_a")
    i_l2 = data.get("active_current_l2_a")
    i_l3 = data.get("active_current_l3_a")

    currents = [v for v in (i_l1, i_l2, i_l3) if isinstance(v, (int, float))]
    total_current = sum(currents) if currents else None

    v_l1 = data.get("active_voltage_l1_v") if data.get("active_voltage_l1_v") is not None else data.get("voltage_l1_v")
    v_l2 = data.get("active_voltage_l2_v") if data.get("active_voltage_l2_v") is not None else data.get("voltage_l2_v")
    v_l3 = data.get("active_voltage_l3_v") if data.get("active_voltage_l3_v") is not None else data.get("voltage_l3_v")

    phases = [
        ("Fas 1", v_l1, i_l1),
        ("Fas 2", v_l2, i_l2),
        ("Fas 3", v_l3, i_l3),
    ]

    for name, v, i in phases:
        v_txt = fmt(v, 1, "V")
        i_txt = fmt(i, 2, "A")
        print(f"{name}: {v_txt} ({i_txt})")

    active_power_w = data.get("active_power_w")
    total_import_kwh = (
        data.get("total_power_import_kwh")
        if data.get("total_power_import_kwh") is not None
        else data.get("total_import_kwh")
        if data.get("total_import_kwh") is not None
        else data.get("total_import_t1_kwh")
    )

    print(f"Aktuell effekt (W): {fmt(active_power_w, 0, 'W')}")
    print(f"Total ström (summa av faser): {fmt(total_current, 3, 'A')}")
    print(f"Total förbrukning (kWh): {fmt(total_import_kwh, 2, 'kWh')}")


if __name__ == "__main__":
    main()