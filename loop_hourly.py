#!/usr/bin/env python3
"""
Runs fire_alert.main() every CHECK_INTERVAL_SECONDS (default 3600 = hourly),
but only during the fire season (FIRE_SEASON_START..FIRE_SEASON_END, default
1 May to 30 October, inclusive). Outside the season it idles quietly: no
API calls, no Telegram messages, no error spam.
Meant to be the container's long-running process — no cron needed.
"""
import os
import time
from datetime import datetime

import common
import fire_alert

INTERVAL = int(os.environ.get("CHECK_INTERVAL_SECONDS", "3600"))

if __name__ == "__main__":
    print(f"fire_alert loop started. Checking every {INTERVAL}s, "
          f"season {common.season_description()}.", flush=True)
    was_in_season = None
    while True:
        in_season = common.in_fire_season()
        if in_season != was_in_season:
            if in_season:
                print(f"[{datetime.now().isoformat()}] Fire season is open: checks active.", flush=True)
            else:
                print(f"[{datetime.now().isoformat()}] Outside fire season: idling, no checks or alerts "
                      f"until {common.FIRE_SEASON_START}.", flush=True)
                try:
                    fire_alert.reset_state()
                except Exception as e:
                    print(common.redact(f"Could not reset state: {e}"), flush=True)
            was_in_season = in_season

        if in_season:
            print(f"[{datetime.now().isoformat()}] Checking for nearby fires...", flush=True)
            try:
                fire_alert.main()
            except SystemExit:
                pass
            except Exception as e:
                print(common.redact(f"fire_alert.main() raised: {e}"), flush=True)
        time.sleep(INTERVAL)
