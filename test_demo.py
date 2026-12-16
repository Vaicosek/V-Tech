"""Starts run_demo.py and checks what a visitor gets.

    python test_demo.py

Proves: pages load, every page says it is a demo, nothing can be changed, and a
.env lying next to the code is not used.
"""
import collections
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PAGES = ["/hub", "/hub/banking", "/hub/exchange", "/hub/markets", "/hub/work", "/hub/auctions",
         "/lands", "/sales/vtech", "/hub/stocks/vtech", "/history", "/ledger", "/exchange"]
FAILS = []


def check(label, ok, detail=""):
    print(("  PASS  " if ok else "  FAIL  ") + label + ("" if ok else f" ({detail})"))
    if not ok:
        FAILS.append(label)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def fetch(url, method="GET"):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method=method), timeout=20) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def main():
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    log_path = ROOT / "demo_runtime" / "test.log"
    log_path.parent.mkdir(exist_ok=True)
    env = dict(os.environ, WEB_PORT=str(port), WEB_HOST="127.0.0.1",
               DISCORD_TOKEN="must-be-removed", PYTHONIOENCODING="utf-8")
    with open(log_path, "w", encoding="utf-8") as log:
        proc = subprocess.Popen([sys.executable, "run_demo.py"], cwd=ROOT, env=env, stdout=log, stderr=log)
        try:
            for _ in range(60):
                if proc.poll() is not None:
                    break
                try:
                    fetch(base + "/health")
                    break
                except OSError:
                    time.sleep(1)
            check("server starts", proc.poll() is None, f"see {log_path}")
            if proc.poll() is None:
                for path in PAGES:
                    status, body = fetch(base + path)
                    check(f"{path} loads and says DEMO", status == 200 and "DEMO — anonymised" in body, status)
                for path in ("/api/trade", "/api/order", "/api/link"):
                    status, body = fetch(base + path, "POST")
                    check(f"POST {path} is refused", status == 403 and "read-only demo" in body, status)
                sales = json.loads((ROOT / "demo_snapshot.json").read_text(encoding="utf-8"))["csn_transactions"]
                busiest = collections.Counter(r["market_id"] for r in sales).most_common(1)[0][0]
                status, body = fetch(f"{base}/sales/{busiest}")
                check(f"/sales/{busiest} has sales", "Income, last 30 days" in body)
        finally:
            proc.kill()
            proc.wait()
    text = log_path.read_text(encoding="utf-8")
    check("no Discord login attempted", "logging in using static token" not in text)
    check("no errors in the log", "Traceback" not in text, f"see {log_path}")
    print(f"\n{len(FAILS)} failed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
