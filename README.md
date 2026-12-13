# P1 Monitor Pro ⚡

En avancerad realtidsmonitor för **HomeWizard P1 Wi-Fi Meter**. Systemet loggar din elförbrukning var 10:e sekund, hämtar spotpriser med kvartsupplösning och hjälper dig att optimera din fasbalans för att skydda dina huvudsäkringar.

## ✨ Huvudfunktioner

* **Realtidsvisning:** Effekt (W), Ström per fas (A), Spänning (V) och aktuellt spotpris via WebSockets med automatisk återanslutning och statusindikator.
* **Kvartsbaserade Elpriser:** Systemet hanterar kvartspriser (inklusive övergång till sommar- och vintertid) och synkar automatiskt vid dygnsbyte.
* **Fasbalans-modul:**
  * Grafiskt tårtdiagram över belastningen i realtid.
  * Beräkning av **Max obalans** (differensen mellan högsta och lägsta fas) med färgvarning (Grön `< 5 A` / Gul `5–10 A` / Röd `> 10 A`).
* **Historik & Ekonomi:**
  * Tidszonssäker beräkning (`Europe/Stockholm`) av faktiska kostnader per kvart, dygn och månad.
  * Snabb månadsstatistik tack vare lokal cachning av avslutade dygn i SQLite.
* **Permanent Lagring:**
  * **Mätdata & Priser:** Sparas i lokal SQLite-databas (`p1.db`) med WAL-läge för stabil samtidig läsning och skrivning.
* **Smart & Responsivt GUI:**
  * Interaktiva grafer med zoom och pan (Chart.js 4.x) i tidsintervall 1h, 6h och 24h.
  * **Mörkt läge (Dark Mode):** Sparas i webbläsaren och anpassar även grafernas färger.
  * **Exportfunktioner:** Dedikerade knappar för Effekt-CSV, Effekt-PNG, All Data-CSV och Pris-PNG.

## 🚀 Installation

### 1. Förutsättningar
Du behöver Python 3.10+ installerat. Installera nödvändiga bibliotek med:

```bash
pip install -r requirements.txt
```

### 2. Konfiguration
Systemet konfigureras via miljövariabler (med standardvärden i `p1_monitor/config.py`):

| Variabel | Standardvärde | Beskrivning |
| :--- | :--- | :--- |
| `P1_IP` | `192.168.2.141` | IP-adress till din HomeWizard P1 |
| `ELOMRADE` | `SE3` | Elområde (`SE1`, `SE2`, `SE3` eller `SE4`) |
| `PORT` | `8000` | Port för webbgränssnittet |
| `DB_PATH` | `p1.db` | Sökväg till SQLite-databasen |
| `POLL_INTERVAL` | `10` | Insamlingsintervall i sekunder |
| `TZ` | `Europe/Stockholm` | Tidszon för dygnsgränser och prisnycklar |
| `LOG_LEVEL` | `INFO` | Loggnivå (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |

### 3. Starta manuellt
```bash
P1_IP=192.168.2.141 ELOMRADE=SE3 python3 p1-server.py
```

Gå till `http://localhost:8000` i din webbläsare för att se din dashboard.

För snabb kontroll direkt i terminalen finns även CLI-verktyget `p1-api.py`:
```bash
python3 p1-api.py 192.168.2.141
# eller rå JSON:
python3 p1-api.py 192.168.2.141 --raw
```

---

## 🐧 Kör som en tjänst i Linux (Ubuntu)

För att scriptet ska köras dygnet runt och starta automatiskt vid omstart, sätt upp det som en `systemd`-tjänst:

1. **Skapa tjänstefilen:**
```bash
sudo nano /etc/systemd/system/p1monitor.service
```

2. **Klistra in följande** (ersätt `dittnamn`, sökväg och miljövariabler med dina uppgifter):
```ini
[Unit]
Description=P1 Monitor Pro Service
After=network-online.target
Wants=network-online.target

[Service]
User=dittnamn
WorkingDirectory=/home/dittnamn/p1-monitor
Environment="P1_IP=192.168.2.141"
Environment="ELOMRADE=SE3"
Environment="PORT=8000"
ExecStart=/usr/bin/python3 /home/dittnamn/p1-monitor/p1-server.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

3. **Aktivera tjänsten:**
```bash
sudo systemctl daemon-reload
sudo systemctl enable p1monitor.service
sudo systemctl start p1monitor.service
```

Följ loggar med:
```bash
journalctl -u p1monitor.service -f
```

---

## 🧪 Tester & Projektstruktur

```text
.
├── p1-server.py          # Startpunkt för webbserver & bakgrundstrådar
├── p1-api.py             # CLI-verktyg för direkt läsning från HomeWizard P1
├── p1_monitor/           # Backend-moduler (app, config, db, prices, stats, collector)
├── templates/index.html  # HTML-mall
├── static/               # CSS och JavaScript
├── tests/                # Enhets- och API-tester (pytest)
└── requirements.txt      # Python-beroenden
```

Kör testerna:
```bash
pip install pytest
python3 -m pytest -v
```

## 🛠 Teknikstack

* **Backend:** Python 3 (Flask, Flask-Sock för WebSockets).
* **Databas:** SQLite 3 (WAL-läge, lokal lagring av mätvärden, priser och cachad dagsstatistik).
* **Frontend:** Vanilla JS, CSS Variables, Chart.js 4.x.
* **Spotpriser:** Hämtas automatiskt från elprisetjustnu.se.

## 💡 Varför Fasbalans?
Håll ett öga på **Max obalans**. Om värdet ofta överstiger 10 A kan det innebära att en av dina huvudsäkringar är kraftigt belastad medan de andra går tomma. Detta kan leda till att strömmen går trots att din totala förbrukning inte är för hög. Justera din belastning genom att flytta tunga förbrukare mellan faserna i elcentralen.

---
*Projektet är skapat för enkel energiövervakning i smarta hem.*