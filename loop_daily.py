#!/usr/bin/env python3
"""
Runs daily_report.run() once per day at DAILY_HOUR:DAILY_MINUTE
(Europe/Lisbon time by default). Meant to be the container's long-running
process — no cron needed inside the image.
"""
import os
import time
from datetime import datetime, timedelta

try:
    from zoneinfo import ZoneInfo
except ImportError:  # Python <3.9 fallback, shouldn't happen on slim images used here
    ZoneInfo = None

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
    while True:
        wait = seconds_until_next_run()
        print(f"Sleeping {wait/3600:.1f}h until next run...", flush=True)
        time.sleep(wait)
        print(f"[{now().isoformat()}] Running daily report...", flush=True)
        try:
            daily_report.run()
        except Exception as e:
            print(f"daily_report.run() raised: {e}", flush=True)
