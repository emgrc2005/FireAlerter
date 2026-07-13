# docker-fire-weather

Two small, independent bots that watch **Castanheira da Serra** (Fajão, Pampilhosa
da Serra, Portugal) and report over **Telegram**:

- **`daily-report`** — once a day, sends the current weather (temperature,
  wind speed/direction) plus a summary of active wildfires in Portugal.
- **`fire-alert`** — checks every hour whether any active wildfire is within
  30 km of the location, and sends an immediate alert if a new one appears
  (with a follow-up once it's no longer active/nearby).

Both run as separate containers built from a single Docker image, with no
cron daemon inside the container — each one is a small Python loop that
sleeps until its next scheduled run.

## How it looks

```
Relatório diário — 2026-07-13 07:00

📍 Meteorologia — Castanheira da Serra (Fajão, Pampilhosa da Serra)
🌡️ 24.3°C (min 14.7°C / max 29.1°C)
💧 Humidade: 38%
💨 Vento: 18.4 km/h, direção WNW (300°)

🔥 Incêndios ativos em Portugal
Total de ocorrências ativas: 6

⚠️ 2 incêndio(s) a menos de 30 km
📍 Coimbra, Pampilhosa da Serra, Fajão
   📏 0.8 km · estado: Em Resolução
   🕒 início: 13-07-2026 14:22
   🚒 12 bombeiros  🚛 4 veículos  ✈️ 0 meios aéreos
...

🇵🇹 Maiores ocorrências no país (top 5 por meios no terreno)
...

Fontes: Open-Meteo, fogos.pt (dados ANEPC/ICNF). Em caso de emergência ligue 112.
```

The hourly bot sends a similar block only when something changes nearby:

```
🔥 NOVO INCÊNDIO a menos de 30 km de Castanheira da Serra (Fajão, Pampilhosa da Serra)!

📍 Coimbra, Pampilhosa da Serra, Fajão
   📏 0.8 km · estado: Em Curso
   🕒 início: 13-07-2026 14:22
   🚒 12 bombeiros  🚛 4 veículos  ✈️ 0 meios aéreos

Em caso de emergência ligue 112 ou 117.
```

## Data sources

| Data | Source | Notes |
|---|---|---|
| Weather | [Open-Meteo](https://open-meteo.com) | Free, no API key required |
| Fires | `https://api-dev.fogos.pt/new/fires` | Unofficial endpoint used by fogos.pt's own website (aggregates ANEPC/ICNF data). No key required today, but fogos.pt has announced it may restrict API access to registered/authorised users in future — see [Troubleshooting](#troubleshooting) below. |

Coordinates used: `40.188392, -7.891371` (Castanheira da Serra).

## Project structure

```
.
├── Dockerfile              # Single image shared by both services
├── docker-compose.yml      # Defines the two containers
├── requirements.txt        # Python deps (requests)
├── daily_report.py         # Builds + sends the daily weather/fire report
├── fire_alert.py           # Checks proximity, sends hourly alert on change
├── loop_daily.py           # Container entrypoint for daily-report (scheduler)
├── loop_hourly.py          # Container entrypoint for fire-alert (scheduler)
└── .env.example            # Template for secrets (copy to .env)
```

`loop_daily.py` and `loop_hourly.py` are the processes that actually run
inside each container — they import `daily_report.py` / `fire_alert.py` and
call their `run()` / `main()` functions on a schedule, computed from the
`DAILY_HOUR`/`DAILY_MINUTE` and `CHECK_INTERVAL_SECONDS` environment
variables respectively. Both scripts can also be run standalone/manually
for testing.

## Setup

### 1. Requirements
- Docker + Docker Compose installed on your host (tested on Oracle Cloud's
  Ampere A1 Always Free instance)
- A Telegram bot token and chat ID (see below)

### 2. Get a Telegram bot token and chat ID
1. Talk to [@BotFather](https://t.me/BotFather) on Telegram, create a bot,
   copy the token it gives you.
2. Send your new bot any message.
3. Visit `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and
   find `"chat":{"id": ...}` — that number is your chat ID.

### 3. Configure secrets
```bash
cp .env.example .env
nano .env
```
```
TELEGRAM_BOT_TOKEN=123456:ABC-your-bot-token
TELEGRAM_CHAT_ID=your-chat-id
```

### 4. Build and run
```bash
docker compose up -d --build
docker compose ps
```

### 5. Test without waiting for the schedule
```bash
docker compose exec daily-report python3 daily_report.py
docker compose exec fire-alert python3 fire_alert.py
```

## Configuration reference

Set these in `docker-compose.yml` (or via `.env` for the secrets):

| Variable | Service | Default | Description |
|---|---|---|---|
| `TELEGRAM_BOT_TOKEN` | both | — | Bot token from @BotFather |
| `TELEGRAM_CHAT_ID` | both | — | Destination chat for messages |
| `DAILY_HOUR` / `DAILY_MINUTE` | daily-report | `7` / `0` | Local time the daily report is sent |
| `CHECK_INTERVAL_SECONDS` | fire-alert | `3600` | How often to check for nearby fires |
| `TZ` | both | `Europe/Lisbon` | Timezone used for scheduling |
| `FIRE_ALERT_STATE_FILE` | fire-alert | `/data/state.json` | Dedupe state, persisted via the `fire-alert-state` volume |

To change the location, edit `LATITUDE`, `LONGITUDE`, `LOCATION_NAME`, and
`NEARBY_RADIUS_KM` directly at the top of `daily_report.py` and
`fire_alert.py`, then rebuild.

## How the fire-alert dedupe works

`fire_alert.py` keeps a small JSON state file of fire IDs it has already
alerted on. Each hourly run:
- fires newly within the radius → alert sent, added to state
- fires previously alerted but no longer active/nearby → a "resolved"
  follow-up is sent, removed from state
- no change → nothing sent

This means you get one notification per fire event, not a repeat every
hour while it's still burning.

## Operations

```bash
docker compose logs -f              # tail logs from both services
docker compose logs -f daily-report # just the daily one
docker compose restart              # restart both
docker compose down                 # stop + remove containers (state volume persists)
docker compose up -d --build        # rebuild after editing any .py file
```

Containers are set to `restart: unless-stopped`. If the host reboots, make
sure the Docker daemon itself starts on boot:
```bash
sudo systemctl enable docker
```

## Troubleshooting

**Fire data stops coming back / requests start failing.**
`api-dev.fogos.pt/new/fires` is an unofficial endpoint (the same one
fogos.pt's own website uses internally). Fogos.pt has stated that API
access may be restricted to authorised users in the future. If it breaks:
- Request formal API access via fogos.pt's official form, or
- Switch to [EFFIS](https://forest-fire.emergency.copernicus.eu) (Copernicus)
  as an alternative fire-data source.

**Telegram messages aren't arriving.**
Confirm `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID` are correct by checking
container logs (`docker compose logs -f`) — both scripts print a clear
error if the send fails, and print the message to stdout instead if the
credentials aren't set at all.

**Weather looks off for the exact location.**
Open-Meteo interpolates from model grid data; for a specific mountain
village this is an approximation, not a local station reading.

## License / attribution

Weather data © [Open-Meteo](https://open-meteo.com). Fire data aggregated
by fogos.pt from ANEPC/ICNF. This project is for personal/non-commercial
use; check each source's terms if you plan to redistribute the data.
