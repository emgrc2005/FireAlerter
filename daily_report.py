#!/usr/bin/env python3
"""
Daily report: weather (temp/wind) for Castanheira da Serra (Fajão, Pampilhosa
da Serra) + active wildfires in Portugal, sent via Telegram.

Data sources:
  - Weather: Open-Meteo (free, no API key) https://open-meteo.com
  - Fires:   fogos.pt public endpoint (unofficial but widely used, no key)
             https://api-dev.fogos.pt/new/fires
             Note: fogos.pt has announced it may restrict API access to
             registered users in the future. If this endpoint stops working,
             check https://api.fogos.pt/docs/ for the current official API,
             or switch to EFFIS: https://forest-fire.emergency.copernicus.eu

Behaviour:
  - Sends the full daily report via Telegram.
  - For hourly proximity alerts via Telegram, see the separate
    fire_alert.py script (runs independently, e.g. every hour via cron).

Run manually:   python3 daily_report.py
Schedule daily: see the cron line at the bottom of this file.
"""

import os
import sys
import html
import time
from datetime import datetime
from math import radians, sin, cos, sqrt, atan2

import requests

import common

# ---------------------------------------------------------------------------
# Configuration — edit these or set as environment variables
# ---------------------------------------------------------------------------
LATITUDE = 40.188392
LONGITUDE = -7.891371
LOCATION_NAME = "Castanheira da Serra (Fajão, Pampilhosa da Serra)"

# Radius (km) to flag a fire as "nearby" in the report
NEARBY_RADIUS_KM = 30

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

WIND_DIRS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
             "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]


def deg_to_compass(deg):
    ix = int((deg / 22.5) + 0.5) % 16
    return WIND_DIRS[ix]


def get_with_retry(url, params=None, headers=None, timeout=15, retries=3, backoff=5):
    """
    GET with a few retries on transient failures (5xx, timeouts, connection
    errors). Raises the last exception if every attempt fails.
    """
    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            r = requests.get(url, params=params, headers=headers, timeout=timeout)
            r.raise_for_status()
            return r
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else None
            if status is not None and status < 500:
                raise  # client error (4xx) — retrying won't help
            last_exc = e
        except requests.exceptions.RequestException as e:
            last_exc = e

        if attempt < retries:
            wait = backoff * attempt
            print(common.redact(f"Request to {url} failed (attempt {attempt}/{retries}): {last_exc}. Retrying in {wait}s..."), file=sys.stderr)
            time.sleep(wait)

    raise last_exc


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return r * 2 * atan2(sqrt(a), sqrt(1 - a))


def get_weather():
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": LATITUDE,
        "longitude": LONGITUDE,
        "current": "temperature_2m,wind_speed_10m,wind_direction_10m,relative_humidity_2m",
        "daily": "temperature_2m_max,temperature_2m_min",
        "wind_speed_unit": "kmh",
        "timezone": "Europe/Lisbon",
    }
    r = get_with_retry(url, params=params, timeout=15)
    data = r.json()
    cur = data["current"]
    daily = data["daily"]
    return {
        "temp": cur["temperature_2m"],
        "humidity": cur["relative_humidity_2m"],
        "wind_speed": cur["wind_speed_10m"],
        "wind_dir_deg": cur["wind_direction_10m"],
        "wind_dir": deg_to_compass(cur["wind_direction_10m"]),
        "temp_max": daily["temperature_2m_max"][0],
        "temp_min": daily["temperature_2m_min"][0],
    }


def get_wind_for_locations(fires):
    """
    Fetches current wind speed/direction at each fire's own coordinates,
    in a single batched Open-Meteo request. Returns a dict keyed by the
    fire's id (fallback: index) -> {"wind_speed": .., "wind_dir": .., "wind_dir_deg": ..}
    Fires without valid coordinates are skipped. Returns {} on total failure.
    """
    targets = []
    for f in fires:
        try:
            flat = float(f.get("lat"))
            flon = float(f.get("lng") or f.get("lon"))
        except (TypeError, ValueError):
            continue
        targets.append((str(f.get("id") or id(f)), flat, flon))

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
        r = get_with_retry(url, params=params, timeout=15)
        data = r.json()
    except Exception as e:
        print(common.redact(f"Wind-at-fire lookup failed: {e}"), file=sys.stderr)
        return {}

    # Single location -> Open-Meteo returns one object; multiple -> a list.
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


def get_fires():
    """Returns the full list of active fire occurrences in Portugal."""
    return common.get_fires(user_agent="daily-report-script/1.1")


def fire_block(f, show_distance=False):
    """One readable multi-line block for a single fire."""
    loc = html.escape(str(f.get("location") or f.get("freguesia") or f.get("district") or "?"))
    status = html.escape(str(f.get("status") or "?"))
    started = html.escape(f"{f.get('date', '?')} {f.get('hour', '')}".strip())
    man = f.get("man")
    terrain = f.get("terrain")
    aerial = f.get("aerial")
    wind = f.get("_wind")
    lines = [f"📍 <b>{loc}</b>"]
    if show_distance and f.get("_dist_km") is not None:
        lines.append(f"   📏 {f['_dist_km']:.1f} km · estado: {status}")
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


def build_report():
    """Returns (report_text, nearby_fires_list)."""
    weather = get_weather()
    try:
        fires = get_fires()
    except Exception as e:
        fires = None
        fires_error = common.redact(e)

    nearby = []
    lines = []
    lines.append(f"<b>Relatório diário — {datetime.now().strftime('%Y-%m-%d %H:%M')}</b>")
    lines.append(f"\n📍 <b>Meteorologia — {html.escape(LOCATION_NAME)}</b>")
    lines.append(f"🌡️ {weather['temp']}°C (min {weather['temp_min']}°C / max {weather['temp_max']}°C)")
    lines.append(f"💧 Humidade: {weather['humidity']}%")
    lines.append(f"💨 Vento: {weather['wind_speed']} km/h, direção {weather['wind_dir']} ({weather['wind_dir_deg']}°)")

    lines.append(f"\n🔥 <b>Incêndios ativos em Portugal</b>")
    if fires is None:
        lines.append(f"Não foi possível obter dados de incêndios ({html.escape(str(fires_error))})")
    elif not fires:
        lines.append("Nenhum incêndio ativo reportado neste momento.")
    else:
        for f in fires:
            try:
                flat = float(f.get("lat"))
                flon = float(f.get("lng") or f.get("lon"))
                dist = haversine_km(LATITUDE, LONGITUDE, flat, flon)
            except (TypeError, ValueError):
                dist = None
            f["_dist_km"] = dist
            if dist is not None and dist <= NEARBY_RADIUS_KM:
                nearby.append(f)

        lines.append(f"Total de ocorrências ativas: {len(fires)}")

        # Top 5 fires nationally with the largest deployed response, for context
        relevant = sorted(fires, key=lambda x: x.get("man") or 0, reverse=True)[:5]

        # Fetch wind at each fire location we're about to display, in one batch
        to_show = {id(f): f for f in nearby}
        to_show.update({id(f): f for f in relevant})
        winds = get_wind_for_locations(list(to_show.values()))
        for f in to_show.values():
            fid = str(f.get("id") or id(f))
            f["_wind"] = winds.get(fid)

        if nearby:
            lines.append(f"\n⚠️ <b>{len(nearby)} incêndio(s) a menos de {NEARBY_RADIUS_KM} km</b>")
            for f in sorted(nearby, key=lambda x: x["_dist_km"]):
                lines.append(fire_block(f, show_distance=True))
        else:
            lines.append(f"\nNenhum incêndio a menos de {NEARBY_RADIUS_KM} km da localização.")

        lines.append("\n🇵🇹 <b>Maiores ocorrências no país (top 5 por meios no terreno)</b>")
        for f in relevant:
            lines.append(fire_block(f, show_distance=False))

    lines.append("\nFontes: Open-Meteo, fogos.pt (dados ANEPC/ICNF). Em caso de emergência ligue 112.")
    return "\n".join(lines), nearby


def poll_telegram_command(offset, timeout=25):
    """
    Long-polls Telegram for new messages (up to `timeout`s) and checks
    whether the configured chat sent an on-demand command (/report, /daily,
    /relatorio). Returns (new_offset, command_received: bool). Safe to call
    in a loop — the long-poll timeout itself paces the calls.
    """
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        return offset, False

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getUpdates"
    params = {"timeout": timeout, "allowed_updates": '["message"]'}
    if offset is not None:
        params["offset"] = offset
    try:
        r = requests.get(url, params=params, timeout=timeout + 10)
        r.raise_for_status()
        data = r.json()
    except Exception as e:
        print(common.redact(f"Telegram command poll failed: {e}"), file=sys.stderr)
        return offset, False

    triggered = False
    new_offset = offset
    for update in data.get("result", []):
        new_offset = update["update_id"] + 1
        msg = update.get("message", {})
        chat_id = str(msg.get("chat", {}).get("id", ""))
        text = (msg.get("text") or "").strip().lower()
        if chat_id == str(TELEGRAM_CHAT_ID) and text in ("/report", "/daily", "/relatorio"):
            triggered = True
    return new_offset, triggered


def send_telegram(text):
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        print("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID must be set (env vars). Printing report instead:\n")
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


def run():
    """Build and send the daily report. Callable from a scheduler/loop."""
    try:
        report, _nearby_fires = build_report()
    except Exception as e:
        print(common.redact(f"Failed to build report: {e}"), file=sys.stderr)
        send_telegram(
            f"⚠️ <b>Falha ao gerar o relatório diário</b>\n"
            f"Não foi possível obter os dados necessários: {html.escape(common.redact(e))}\n"
            f"Vai tentar-se novamente na próxima execução agendada, ou envia /report para tentar já."
        )
        return
    send_telegram(report)


if __name__ == "__main__":
    run()

# ---------------------------------------------------------------------------
# Cron example (bare-metal/LXC use) — runs every day at 07:00
# ---------------------------------------------------------------------------
# 0 7 * * * /opt/daily-report/venv/bin/python3 /opt/daily-report/daily_report.py >> /var/log/daily_report.log 2>&1
#
# For the Docker version, see docker-fire-weather/loop_daily.py instead —
# it runs this same run() function on a schedule inside the container.
