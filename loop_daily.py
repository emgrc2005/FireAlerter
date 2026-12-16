#!/usr/bin/env python3
"""
Runs daily_report.run() once per day at DAILY_HOUR:DAILY_MINUTE
(Europe/Lisbon time by default), AND listens for an on-demand "/report"
(or "/daily", "/relatorio") message on Telegram to send it immediately.
Meant to be the container's long-running process — no cron needed inside
the image.
"""
import os
import time
from datetime import datetime, timedelta

try:
    from zoneinfo import ZoneInfo
except ImportError:  # Python <3.9 fallback, shouldn't happen on slim images used here
    ZoneInfo = None

import common
import daily_report

TZ_NAME = os.environ.get("TZ", "Europe/Lisbon")
DAILY_HOUR = int(os.environ.get("DAILY_HOUR", "7"))
DAILY_MINUTE = int(os.environ.get("DAILY_MINUTE", "0"))


def now():
    return datetime.now(ZoneInfo(TZ_NAME)) if ZoneInfo else datetime.now()


def seconds_until_next_run():
    n = now()
    target = n.replace(hour=DAILY_HOUR, minute=DAILY_MINUTE, second=0, microsecond=0)
    if target <= n:
        target += timedelta(days=1)
    return (target - n).total_seconds()


if __name__ == "__main__":
    print(f"daily_report loop started. Will run daily at {DAILY_HOUR:02d}:{DAILY_MINUTE:02d} ({TZ_NAME}).", flush=True)
    print("Also listening for on-demand '/report' via Telegram (works all year).", flush=True)
    print(f"Scheduled report only runs in fire season: {common.season_description()}.", flush=True)
    offset = None
    while True:
        deadline = time.time() + seconds_until_next_run()
        while time.time() < deadline:
            remaining = deadline - time.time()
            poll_timeout = max(1, min(25, int(remaining)))
            try:
                offset, triggered = daily_report.poll_telegram_command(offset, timeout=poll_timeout)
            except Exception as e:
                print(common.redact(f"poll_telegram_command raised: {e}"), flush=True)
                triggered = False
                time.sleep(5)  # avoid a tight loop if something's persistently wrong
            if triggered:
                print(f"[{now().isoformat()}] On-demand /report received, sending now...", flush=True)
                try:
                    daily_report.run()
                except Exception as e:
                    print(common.redact(f"daily_report.run() raised: {e}"), flush=True)

        if not common.in_fire_season():
            print(f"[{now().isoformat()}] Outside fire season, skipping scheduled daily report.", flush=True)
            continue
        print(f"[{now().isoformat()}] Running scheduled daily report...", flush=True)
        try:
            daily_report.run()
        except Exception as e:
            print(common.redact(f"daily_report.run() raised: {e}"), flush=True)
