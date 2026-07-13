#!/usr/bin/env python3
"""
Runs fire_alert.main() every CHECK_INTERVAL_SECONDS (default 3600 = hourly).
Meant to be the container's long-running process — no cron needed.
"""
import os
import time
from datetime import datetime

import fire_alert

INTERVAL = int(os.environ.get("CHECK_INTERVAL_SECONDS", "3600"))

if __name__ == "__main__":
    print(f"fire_alert loop started. Checking every {INTERVAL}s.", flush=True)
    while True:
        print(f"[{datetime.now().isoformat()}] Checking for nearby fires...", flush=True)
        try:
            fire_alert.main()
        except SystemExit:
            pass  # fire_alert.main() may sys.exit(1) on fetch failure; keep looping
        except Exception as e:
            print(f"fire_alert.main() raised: {e}", flush=True)
        time.sleep(INTERVAL)
