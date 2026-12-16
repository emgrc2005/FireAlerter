#!/usr/bin/env python3
"""
Hourly check: alerts via Telegram if an active wildfire appears within
NEARBY_RADIUS_KM of Castanheira da Serra (Fajão, Pampilhosa da Serra).

Independent of daily_report.py — run this one every hour via cron.

Data source: fogos.pt public endpoint (unofficial but widely used, no key)
             https://api-dev.fogos.pt/new/fires
             If this stops working, check https://api.fogos.pt/docs/ for
             the current official API, or use EFFIS as a fallback.

State: keeps a small JSON file (STATE_FILE) of fire IDs already alerted on,
so you get ONE notification per fire (not a repeat every hour while it's
still active), plus a follow-up notification when a previously-alerted
fire is no longer active/nearby ("resolved").

Run manually:  python3 fire_alert.py
Test message:  python3 fire_alert.py --test   (sends a fake nearby-fire alert,
               using real data formatting, without touching the state file)
Schedule:      see the cron line at the bottom of this file.
"""

import argparse
import json
import os
import sys
import html
from math import radians, sin, cos, sqrt, atan2

import requests

import common

# ---------------------------------------------------------------------------
# Configuration — edit these or set as environment variables
# ---------------------------------------------------------------------------
LATITUDE = 40.188392
LONGITUDE = -7.891371
LOCATION_NAME = "Castanheira da Serra (Fajão, Pampilhosa da Serra)"

NEARBY_RADIUS_KM = 30

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

STATE_FILE = os.environ.get("FIRE_ALERT_STATE_FILE", "/data/state.json")

WIND_DIRS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
             "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]


def deg_to_compass(deg):
    ix = int((deg / 22.5) + 0.5) % 16
    return WIND_DIRS[ix]


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return r * 2 * atan2(sqrt(a), sqrt(1 - a))


def get_fires():
    return common.get_fires(user_agent="fire-alert-script/1.1")


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"alerted_ids": []}


def reset_state():
    """Forget alerted fires (used when the fire season ends), so next season
    does not start with a bogus "fires resolved" message."""
    save_state({"alerted_ids": []})


def save_state(state):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)


def send_telegram(text):
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        print("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set. Message would have been:\n")
        print(text)
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    r = requests.post(
        url,
        data={"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"},
        timeout=15,
    )
    if r.ok:
        print("Telegram message sent.")
    else:
        print(common.redact(f"Telegram send failed: {r.status_code} {r.text}"), file=sys.stderr)


def fire_block(f):
    """One readable multi-line block for a single fire."""
    loc = html.escape(str(f.get("location") or f.get("freguesia") or "?"))
    status = html.escape(str(f.get("status") or "?"))
    started = html.escape(f"{f.get('date', '?')} {f.get('hour', '')}".strip())
    man = f.get("man")
    terrain = f.get("terrain")
    aerial = f.get("aerial")
    dist = f.get("_dist_km")
    wind = f.get("_wind")
    lines = [f"📍 <b>{loc}</b>"]
    if dist is not None:
        lines.append(f"   📏 {dist:.1f} km · estado: {status}")
    else:
        lines.append(f"   estado: {status}")
    lines.append(f"   🕒 início: {started}")
    if wind:
        lines.append(f"   💨 vento no local: {wind['wind_speed']} km/h, direção {wind['wind_dir']} ({wind['wind_dir_deg']}°)")
    else:
        lines.append("   💨 vento no local: indisponível")
    lines.append(
        f"   🚒 {man if man is not None else '?'} bombeiros"
        f"  🚛 {terrain if terrain is not None else '?'} veículos"
        f"  ✈️ {aerial if aerial is not None else '?'} meios aéreos"
    )
    return "\n".join(lines)


def get_wind_for_locations(fires):
    """
    Fetches current wind speed/direction at each fire's own coordinates,
    in a single batched Open-Meteo request. Returns dict fire_id(f) ->
    {"wind_speed": .., "wind_dir": .., "wind_dir_deg": ..}. {} on failure.
    """
    targets = []
    for f in fires:
        try:
            flat = float(f.get("lat"))
            flon = float(f.get("lng") or f.get("lon"))
        except (TypeError, ValueError):
            continue
        targets.append((fire_id(f), flat, flon))

    if not targets:
        return {}

    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": ",".join(str(t[1]) for t in targets),
        "longitude": ",".join(str(t[2]) for t in targets),
        "current": "wind_speed_10m,wind_direction_10m",
        "wind_speed_unit": "kmh",
        "timezone": "Europe/Lisbon",
    }
    try:
        r = requests.get(url, params=params, timeout=15)
        r.raise_for_status()
        data = r.json()
    except Exception as e:
        print(common.redact(f"Wind-at-fire lookup failed: {e}"), file=sys.stderr)
        return {}

    results = data if isinstance(data, list) else [data]

    winds = {}
    for (fid, _lat, _lon), res in zip(targets, results):
        try:
            cur = res["current"]
            winds[fid] = {
                "wind_speed": cur["wind_speed_10m"],
                "wind_dir_deg": cur["wind_direction_10m"],
                "wind_dir": deg_to_compass(cur["wind_direction_10m"]),
            }
        except (KeyError, TypeError):
            continue
    return winds


def fire_id(f):
    return str(f.get("id") or f.get("sgif") or f"{f.get('lat')},{f.get('lng') or f.get('lon')}")


def send_test_message():
    """Sends a fake 'new fire nearby' alert through the real formatting/
    send path, so you can confirm Telegram delivery without waiting for
    (or faking) an actual fire. Does NOT touch the state file."""
    fake_fire = {
        "id": "TEST-0000",
        "location": "Fajão, Pampilhosa da Serra (mensagem de TESTE)",
        "status": "Em Curso",
        "date": "17-07-2026",
        "hour": "12:00",
        "man": 42,
        "terrain": 10,
        "aerial": 2,
        "_dist_km": 1.2,
        "_wind": {"wind_speed": 15.0, "wind_dir_deg": 270, "wind_dir": "W"},
    }
    lines = [f"🧪 <b>MENSAGEM DE TESTE — fire_alert.py</b>\n"]
    lines.append(fire_block(fake_fire))
    lines.append("\nSe recebeste isto, o Telegram está configurado corretamente.")
    send_telegram("\n".join(lines))


def main():
    try:
        fires = get_fires()
    except Exception as e:
        print(common.redact(f"Could not fetch fire data: {e}"), file=sys.stderr, flush=True)
        return  # keep previous state; try again next cycle

    nearby = {}
    for f in fires:
        try:
            flat = float(f.get("lat"))
            flon = float(f.get("lng") or f.get("lon"))
            dist = haversine_km(LATITUDE, LONGITUDE, flat, flon)
        except (TypeError, ValueError):
            continue
        if dist <= NEARBY_RADIUS_KM:
            f["_dist_km"] = dist
            nearby[fire_id(f)] = f

    state = load_state()
    already_alerted = set(state.get("alerted_ids", []))
    nearby_ids = set(nearby.keys())

    new_fires = [nearby[fid] for fid in nearby_ids - already_alerted]
    resolved_fires = already_alerted - nearby_ids

    if new_fires:
        winds = get_wind_for_locations(new_fires)
        for f in new_fires:
            f["_wind"] = winds.get(fire_id(f))

        lines = [f"🔥 <b>NOVO INCÊNDIO a menos de {NEARBY_RADIUS_KM} km de {html.escape(LOCATION_NAME)}!</b>\n"]
        for f in sorted(new_fires, key=lambda x: x["_dist_km"]):
            lines.append(fire_block(f))
            lines.append("")
        lines.append("Em caso de emergência ligue 112 ou 117.")
        send_telegram("\n".join(lines))

    if resolved_fires:
        send_telegram(
            f"✅ <b>{len(resolved_fires)} incêndio(s)</b> perto de {html.escape(LOCATION_NAME)} "
            f"já não constam como ativos/próximos."
        )

    if not new_fires and not resolved_fires:
        print(f"No change. {len(nearby)} fire(s) currently within {NEARBY_RADIUS_KM} km.")

    save_state({"alerted_ids": list(nearby_ids)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fire proximity alert checker")
    parser.add_argument("--test", action="store_true", help="Send a fake test alert via Telegram and exit")
    args = parser.parse_args()

    if args.test:
        send_test_message()
    else:
        main()

# ---------------------------------------------------------------------------
# Cron example (bare-metal/LXC use) — runs every hour, on the hour
# ---------------------------------------------------------------------------
# 0 * * * * /opt/fire-alert/venv/bin/python3 /opt/fire-alert/fire_alert.py >> /var/log/fire_alert.log 2>&1
#
# For the Docker version, see docker-fire-weather/loop_hourly.py instead —
# it runs this same main() function on a schedule inside the container.
