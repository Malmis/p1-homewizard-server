# P1 Monitor Pro ⚡

En avancerad realtidsmonitor för **HomeWizard P1 Wi-Fi Meter**. Systemet loggar din elförbrukning (och ev. solcellsexport) var 10:e sekund, hämtar spotpriser med kvartsupplösning och hjälper dig att optimera fasbalans, effekttoppar och elkostnader.

## ✨ Huvudfunktioner

* **Realtidsvisning:** Effekt (W, inkl. grön exportindikator vid solcellsöverskott), Ström per fas (A), Spänning (V) och aktuellt pris via WebSockets med automatisk återanslutning.
* **Valbar skatt, moms & avgifter:** Slå på/av **"Inkl. skatt & moms"** direkt i gränssnittet och anpassa energiskatt, elnätsavgift, elhandlarpåslag och moms (%) — uppdaterar live-pris, dygns-/månads-/årskostnad och prisgrafer direkt.
* **Fasbalans & Huvudsäkring:**
  * Grafiskt tårtdiagram och procentstaplar per fas mot din huvudsäkring (t.ex. 16 A / 20 A / 25 A).
  * Beräkning av **Max obalans** med färgvarning (Grön `< 5 A` / Gul `5–10 A` / Röd `> 10 A`).
* **Historik, Ekonomi & Jämförelse mot föregående år:**
  * Tidszonssäker beräkning (`Europe/Stockholm`) med stöd för sommar-/vintertid.
  * Om det finns mätdata från **samma dag föregående år** visas den automatiskt som streckad jämförelsekurva i effektgrafen tillsammans med förbruknings- och kostnadsjämförelse.
* **Morgondagens elpriser & billigaste fönster:** Hämtar morgondagens kvartspriser (när de släppts, normalt ca kl. 13:00) och lyfter fram billigaste sammanhängande 1h-, 2h-, 3h- och 4h-fönster.
* **Effekttoppar (Effekttariff):** Visar månadens Topp 3 timmedeleffekter (kW), snittet av Topp 3 samt aktuell timmes effekt med varning om du närmar dig en ny topp.
* **Års- & Månadsöversikt:** Stapel- och linjegraf månad för månad (kWh och kr) för valt år.
* **Notiser (valfritt):** Stöd för webhooks (ntfy, Discord, Slack eller generisk JSON) vid hög fasbelastning, högt spotpris eller tappad kontakt med P1-mätaren.
* **Permanent Lagring:** SQLite 3 (`p1.db`) i WAL-läge med automatisk migrering och cachad dags-/timstatistik.

## 🚀 Installation

### 1. Förutsättningar
Du behöver Python 3.10+ installerat. Installera nödvändiga bibliotek med:

```bash
pip install -r requirements.txt
```

### 2. Konfiguration
Kopiera `.env.example` till `.env` i samma mapp som `p1-server.py` och redigera dina värden (`.env` laddas automatiskt vid start och ignoreras av `git`):

```bash
cp .env.example .env
nano .env
```

Alla inställningar kan anges i `.env` eller som miljövariabler (standardvärden finns i `p1_monitor/config.py`):

| Variabel | Standardvärde | Beskrivning |
| :--- | :--- | :--- |
| `P1_IP` | `192.168.2.141` | IP-adress till din HomeWizard P1 |
| `ELOMRADE` | `SE3` | Elområde (`SE1`, `SE2`, `SE3` eller `SE4`) |
| `PORT` | `8000` | Port för webbgränssnittet |
| `DB_PATH` | `p1.db` | Sökväg till SQLite-databasen |
| `POLL_INTERVAL` | `10` | Insamlingsintervall i sekunder |
| `TZ` | `Europe/Stockholm` | Tidszon för dygnsgränser och prisnycklar |
| `LOG_LEVEL` | `INFO` | Loggnivå (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `MAIN_FUSE_A` | `20` | Huvudsäkring i Ampere (t.ex. `16`, `20`, `25`) |
| `ENERGY_TAX_SEK` | `0.439` | Standard energiskatt (kr/kWh exkl. moms) |
| `GRID_FEE_SEK` | `0.30` | Standard överföringsavgift (kr/kWh exkl. moms) |
| `SUPPLIER_MARKUP_SEK` | `0.05` | Standard elhandlarpåslag (kr/kWh exkl. moms) |
| `VAT_PCT` | `25` | Standard moms i procent |
| `FIXED_MONTHLY_FEE_SEK` | `0` | Fast elnätsavgift per månad (kr/mån inkl. moms) |
| `NOTIFY_WEBHOOK_URL` | *(tom)* | Webhook-URL (t.ex. `https://ntfy.sh/ditt-topic`, Discord eller Slack) |
| `NOTIFY_FUSE_THRESHOLD_PCT` | `90` | Skicka notis när en fas når denna % av huvudsäkringen |
| `NOTIFY_OFFLINE_SECONDS` | `120` | Skicka notis om P1-mätaren inte svarat på X sekunder |
| `NOTIFY_PRICE_HIGH_SEK` | *(av)* | Valfritt: skicka notis om spotpris ≥ detta värde (kr/kWh) |
| `NOTIFY_COOLDOWN_SECONDS` | `900` | Minsta tid mellan upprepade notiser av samma typ |

### 3. Starta manuellt
```bash
P1_IP=192.168.2.143 ELOMRADE=SE3 MAIN_FUSE_A=20 python3 p1-server.py
```

Gå till `http://localhost:8000` i din webbläsare för att se din dashboard.

För snabb kontroll direkt i terminalen finns även CLI-verktyget `p1-api.py`:
```bash
python3 p1-api.py 192.168.2.143
# eller rå JSON:
python3 p1-api.py 192.168.2.143 --raw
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
WorkingDirectory=/home/dittnamn/p1-homewizard-server
Environment="P1_IP=192.168.2.143"
Environment="ELOMRADE=SE3"
Environment="MAIN_FUSE_A=20"
Environment="PORT=8000"
ExecStart=/usr/bin/python3 /home/dittnamn/p1-homewizard-server/p1-server.py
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
├── p1_monitor/           # Backend-moduler (app, config, db, prices, stats, collector, notifications)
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
* **Databas:** SQLite 3 (WAL-läge, lokal lagring av mätvärden, priser samt cachad dags- och timstatistik).
* **Frontend:** Vanilla JS, CSS Variables, Chart.js 4.x.
* **Spotpriser:** Hämtas automatiskt från elprisetjustnu.se.

## 💡 Varför Fasbalans?
Håll ett öga på **Max obalans** och fasstaplarna. Om värdet ofta överstiger 10 A kan det innebära att en av dina huvudsäkringar är kraftigt belastad medan de andra går tomma. Detta kan leda till att strömmen går trots att din totala förbrukning inte är för hög. Justera din belastning genom att flytta tunga förbrukare mellan faserna i elcentralen.

---
*Projektet är skapat för enkel energiövervakning i smarta hem.*