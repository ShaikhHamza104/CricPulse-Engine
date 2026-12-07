"""
CricPulse Cloud Keep-Alive Heartbeat Daemon.
Periodically pings cloud instances to keep them warm and active.
"""

import time
import httpx

TARGETS = [
    "https://cricpulse-engine.onrender.com/health",
]
INTERVAL_SECONDS = 12 * 60  # Every 12 minutes (Render sleeps after 15 minutes)


def run_heartbeat():
    print("🏏 CricPulse Heartbeat Daemon Started...")
    while True:
        for url in TARGETS:
            try:
                start = time.perf_counter()
                resp = httpx.get(url, timeout=15.0)
                duration = time.perf_counter() - start
                print(
                    f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] "
                    f"PING {url} -> {resp.status_code} ({duration:.2f}s)"
                )
            except Exception as exc:
                print(
                    f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] PING {url} -> Error: {exc}"
                )
        time.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    run_heartbeat()
