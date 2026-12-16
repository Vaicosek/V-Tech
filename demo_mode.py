"""Public demo of the website: anonymised data, no Discord, nothing can be changed.

Switched on by run_demo.py (VTECH_DEMO=1). The normal bot never imports the
middleware below, so production behaviour does not change.
"""
from __future__ import annotations

import os

from aiohttp import web

# The visitor is signed in as this anonymous shop owner, so owner pages have content.
DEMO_USER = {"user_id": "900000000000000001", "name": "Demo Owner",
             "csrf": "demo", "anonymous": False}

READ_ONLY_MESSAGE = "This is a read-only demo. Nothing can be changed."

BANNER = (
    "<div role='note' style='position:sticky;top:0;z-index:2147483647;background:#ffd54a;"
    "color:#1a1a1a;font:600 14px/1.4 system-ui,sans-serif;text-align:center;padding:8px 12px;"
    "border-bottom:2px solid #8a6d00'>DEMO — anonymised historical data: names and IDs are replaced, dates moved to today. "
    "Banking, bonds, auctions and votes are made-up samples. Read-only: nothing is saved.</div>"
)


def enabled() -> bool:
    return os.environ.get("VTECH_DEMO") == "1"


def add_banner(page: str) -> str:
    start = page.lower().find("<body")
    if start == -1:
        return BANNER + page
    end = page.find(">", start) + 1
    return page[:end] + BANNER + page[end:]


def _mark(response):
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    if isinstance(response, web.Response) and response.content_type == "text/html" and response.text:
        response.text = add_banner(response.text)
    return response


@web.middleware
async def middleware(request, handler):
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        return web.json_response({"ok": False, "error": READ_ONLY_MESSAGE}, status=403)
    try:
        return _mark(await handler(request))
    except web.HTTPException as exc:
        exc.headers["X-Robots-Tag"] = "noindex, nofollow"
        raise
