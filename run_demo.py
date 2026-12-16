"""Run the website alone, on made-up data, for showing to people.

    python run_demo.py            # http://localhost:8080

Needs no .env, no Discord bot and no keys. It never logs in to Discord, never
reads .env, and writes only inside demo_runtime/.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / "demo_runtime"
RESEED_SECONDS = 24 * 3600


def _isolate() -> None:
    """Before any project import: no secrets, no .env, no Discord, own folder."""
    keep_port = os.environ.get("WEB_PORT") or os.environ.get("SERVER_PORT") or "8080"
    secretish = ("DISCORD", "TOKEN", "KEY", "SECRET", "WEBHOOK", "ANTHROPIC", "GITHUB", "CLOUDFLARE")
    for name in list(os.environ):
        if any(part in name.upper() for part in secretish):
            del os.environ[name]
    os.environ.update({
        "VTECH_DEMO": "1",
        "WEB_PORT": keep_port,
        "CLOUDFLARE_TUNNEL": "0",
        # Restocker_main refuses to import without one. It is never used.
        "CORE_DISCORD_TOKEN": "demo-never-logs-in",
        "DEFAULT_MARKET_ID": "vtech",
    })

    import dotenv
    dotenv.load_dotenv = lambda *args, **kwargs: False

    import discord

    async def _refuse(*args, **kwargs):
        raise RuntimeError("demo mode: Discord is switched off")

    discord.Client.login = discord.Client.connect = discord.Client.start = _refuse

    RUNTIME.mkdir(exist_ok=True)
    for old in RUNTIME.glob("restocker.db*"):
        old.unlink()
    sys.path.insert(0, str(ROOT))
    os.chdir(RUNTIME)


def _reseed_daily(demo_data) -> None:
    while True:
        time.sleep(RESEED_SECONDS)
        try:
            demo_data.seed()
        except Exception:
            logging.exception("demo reseed failed")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):  # cp1250 consoles cannot print the emoji in our logs
        stream.reconfigure(errors="replace")
    _isolate()

    import Restocker_db as db
    db.init_db()
    import demo_data
    import Restocker_main  # noqa: F401  (functions the pages call; VTECH_DEMO stops it starting a bot)
    demo_data.seed()

    import demo_mode
    import Restocker_web as web_app
    web_app._session_user = lambda request: dict(demo_mode.DEMO_USER)

    threading.Thread(target=_reseed_daily, args=(demo_data,), daemon=True).start()
    asyncio.run(web_app.start_webserver(int(os.environ["WEB_PORT"])))


if __name__ == "__main__":
    main()
