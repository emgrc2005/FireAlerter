"""
Shared helpers for fire_alert.py and daily_report.py:

- Fire season window (only run between FIRE_SEASON_START and FIRE_SEASON_END).
- Fetching fires from fogos.pt politely: optional API key, and respecting
  the server's "Retry-After" when it answers 429 Too Many Requests.
- Hiding the Telegram bot token from log lines.
"""
import os
import re
import time
from datetime import date, datetime

try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None

import requests

TZ_NAME = os.environ.get("TZ", "Europe/Lisbon")

# ---------------------------------------------------------------------------
# Fire season
# ---------------------------------------------------------------------------
# "MM-DD", both days inclusive. Default: 1 May to 30 October.
FIRE_SEASON_START = os.environ.get("FIRE_SEASON_START", "05-01")
FIRE_SEASON_END = os.environ.get("FIRE_SEASON_END", "10-30")


def today():
    return datetime.now(ZoneInfo(TZ_NAME)).date() if ZoneInfo else date.today()


def _md(s):
    m, d = s.strip().split("-")
    return int(m), int(d)


def in_fire_season(d=None):
    """True if date d (default: today, local time) is inside the season window."""
    d = d or today()
    start, end = _md(FIRE_SEASON_START), _md(FIRE_SEASON_END)
    cur = (d.month, d.day)
    if start <= end:
        return start <= cur <= end
    return cur >= start or cur <= end  # window that wraps over New Year


def season_description():
    return f"{FIRE_SEASON_START} to {FIRE_SEASON_END} (inclusive)"


# ---------------------------------------------------------------------------
# fogos.pt
# ---------------------------------------------------------------------------
FOGOS_URL = os.environ.get("FOGOS_URL", "https://api-dev.fogos.pt/new/fires")
# fogos.pt now rate-limits anonymous use and asks for an API key
# (request one at https://api.fogos.pt/api/request-access). When you have it,
# put FOGOS_API_KEY in .env. The header name is configurable in case
# fogos.pt documents a different one.
FOGOS_API_KEY = os.environ.get("FOGOS_API_KEY", "")
FOGOS_API_KEY_HEADER = os.environ.get("FOGOS_API_KEY_HEADER", "X-API-Key")


class RateLimited(Exception):
    pass


_blocked_until = 0.0  # epoch seconds; don't call fogos.pt before this


def get_fires(user_agent="fire-weather-report/1.1"):
    """Returns the list of active fires. Raises RateLimited if fogos.pt
    asked us to wait, other exceptions for other failures."""
    global _blocked_until
    now = time.time()
    if now < _blocked_until:
        raise RateLimited(
            f"fogos.pt asked us to wait; next attempt allowed in {int(_blocked_until - now)}s"
        )

    headers = {"User-Agent": user_agent}
    if FOGOS_API_KEY:
        headers[FOGOS_API_KEY_HEADER] = FOGOS_API_KEY

    r = requests.get(FOGOS_URL, timeout=15, headers=headers)
    if r.status_code == 429:
        try:
            wait = int(r.headers.get("Retry-After", "900"))
        except ValueError:
            wait = 900
        _blocked_until = time.time() + wait
        hint = "" if FOGOS_API_KEY else " (no FOGOS_API_KEY set; anonymous access is rate-limited)"
        raise RateLimited(f"fogos.pt rate limit (429), retry after {wait}s{hint}")
    r.raise_for_status()
    payload = r.json()
    if isinstance(payload, list):
        return payload
    return payload.get("data", [])


# ---------------------------------------------------------------------------
# Logging hygiene
# ---------------------------------------------------------------------------
_TOKEN_RE = re.compile(r"bot\d+:[A-Za-z0-9_-]+")


def redact(text):
    """Removes Telegram bot tokens (and the fogos.pt key) from a log line."""
    text = _TOKEN_RE.sub("bot<redacted>", str(text))
    if FOGOS_API_KEY:
        text = text.replace(FOGOS_API_KEY, "<redacted>")
    return text
