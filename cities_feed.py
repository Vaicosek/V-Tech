"""Authenticated Cities sales -> the existing CSN ingest/alert path.

EARTHMC_INGEST controls booking here too. Price is the transaction total.
Shadow deliveries are captured but do not consume live occurrence numbers.
Pending live rows retain their occurrence across failures and process restarts.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from earthmc_feed import ingest_enabled, mask_key

log = logging.getLogger("restocker.cities")
CAPTURE_DIR = Path("data/cities")
SCHEMA = """
CREATE TABLE IF NOT EXISTS cities_keys (
    market_id TEXT PRIMARY KEY, api_key TEXT NOT NULL,
    owner_ign TEXT NOT NULL DEFAULT '', added_by TEXT NOT NULL DEFAULT '',
    added_at TEXT NOT NULL DEFAULT (datetime('now')), enabled INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS cities_seen (
    market_id TEXT NOT NULL, event_id TEXT NOT NULL, row_json TEXT NOT NULL,
    delivered INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (market_id, event_id)
);
CREATE TABLE IF NOT EXISTS cities_occ (
    market_id TEXT NOT NULL, ckey TEXT NOT NULL, n INTEGER NOT NULL,
    PRIMARY KEY (market_id, ckey)
);
CREATE TABLE IF NOT EXISTS cities_webviews (
    token_hash TEXT NOT NULL UNIQUE,
    market_id TEXT NOT NULL, server TEXT NOT NULL, owner_uuid TEXT NOT NULL,
    time_ms INTEGER NOT NULL, expires_ms INTEGER NOT NULL, snapshot_json TEXT NOT NULL,
    PRIMARY KEY (market_id, server, owner_uuid)
);
CREATE TABLE IF NOT EXISTS cities_shoplist (
    market_id TEXT NOT NULL, server TEXT NOT NULL, time_ms INTEGER NOT NULL, shops_json TEXT NOT NULL,
    PRIMARY KEY (market_id, server)
);
CREATE TABLE IF NOT EXISTS cities_shadow_seen (
    market_id TEXT NOT NULL, event_id TEXT NOT NULL,
    PRIMARY KEY (market_id, event_id)
);
"""


def _db():
    import Restocker_db
    return Restocker_db.db()


def init_schema(conn):
    conn.executescript(SCHEMA)


def set_key(market_id, api_key, owner_ign="", added_by=""):
    if not market_id or not api_key.strip():
        raise ValueError("market and key are required")
    with _db() as conn:
        init_schema(conn)
        conn.execute("""INSERT INTO cities_keys
            (market_id, api_key, owner_ign, added_by) VALUES (?, ?, ?, ?)
            ON CONFLICT(market_id) DO UPDATE SET api_key=excluded.api_key,
            owner_ign=excluded.owner_ign, added_by=excluded.added_by,
            added_at=datetime('now'), enabled=1""",
            (market_id, api_key.strip(), owner_ign.strip(), str(added_by)))


def remove_key(market_id):
    with _db() as conn:
        init_schema(conn)
        return conn.execute("DELETE FROM cities_keys WHERE market_id=?",
                            (market_id,)).rowcount > 0


def list_keys():
    """Administrative output must never contain an unmasked secret."""
    with _db() as conn:
        init_schema(conn)
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM cities_keys WHERE enabled=1 ORDER BY market_id")]
    for row in rows:
        row["api_key"] = mask_key(row["api_key"])
    return rows


def signature(key: str, timestamp: str, raw_body: bytes) -> str:
    return hmac.new(key.encode("utf-8"), timestamp.encode("ascii") + b"." + raw_body,
                    hashlib.sha256).hexdigest()


def parse_sale(body):
    if not isinstance(body, dict):
        raise ValueError("expected object")
    for field in ("event_id", "server", "shop", "owner_uuid", "owner_name",
                  "player_uuid", "player_name", "item"):
        if not isinstance(body.get(field), str) or not body[field].strip():
            raise ValueError("missing or invalid field")
    if "city" not in body or (body["city"] is not None and
                                    not isinstance(body["city"], str)):
        raise ValueError("invalid city")
    if body.get("side") not in ("BUY", "SELL"):
        raise ValueError("invalid side")
    if type(body.get("qty")) is not int or not 0 < body["qty"] <= 2**63 - 1:
        raise ValueError("invalid quantity")
    if type(body.get("time_ms")) is not int or body["time_ms"] < 0:
        raise ValueError("invalid time")
    if type(body.get("price")) not in (int, float):
        raise ValueError("invalid price")
    amount = Decimal(str(body["price"]))
    if not amount.is_finite() or amount < 0 or amount * 100 > 2**63 - 1:
        raise ValueError("invalid price")
    ts = datetime.fromtimestamp(body["time_ms"] / 1000, timezone.utc).isoformat(
        timespec="seconds")
    verb = "bought" if body["side"] == "BUY" else "sold"
    coins = f"{amount:.2f}" if verb == "bought" else f"-{amount:.2f}"
    item = body["item"].replace("minecraft:", "").replace("_", " ").title()
    return dict(seller=body["owner_name"], actor=body["player_name"], verb=verb,
                item=item, item_raw=item, qty=body["qty"], coins=coins,
                coins_str=coins, sale_ts=ts, sale_date=ts[:10])


def assign_occ(conn, market_id, row):
    import csn_sig
    ckey = csn_sig.content_key(row["seller"], row["actor"], row["verb"], row["qty"],
                               row["item_raw"], row["coins_str"], row["sale_date"])
    conn.execute("INSERT INTO cities_occ VALUES (?, ?, 1) "
                 "ON CONFLICT(market_id, ckey) DO UPDATE SET n=n+1", (market_id, ckey))
    row["occ"] = conn.execute("SELECT n FROM cities_occ WHERE market_id=? AND ckey=?",
                              (market_id, ckey)).fetchone()[0]
    return row


def authenticated(market_id, timestamp, supplied_signature, raw_body):
    """Shared sale/webview HMAC and five-minute timestamp window."""
    if not re.fullmatch(r"[0-9]{1,16}", timestamp or ""):
        return False
    if abs(int(timestamp) - time.time() * 1000) > 300_000:
        return False
    with _db() as conn:
        init_schema(conn)
        key = conn.execute("SELECT api_key FROM cities_keys WHERE market_id=? AND enabled=1",
                           (market_id,)).fetchone()
    if key is None:
        return False
    if not re.fullmatch(r"[a-fA-F0-9]{64}", supplied_signature or ""):
        return False
    if not hmac.compare_digest(signature(key[0], timestamp, raw_body),
                               supplied_signature.lower()):
        return False
    return True


def receive_sale(market_id, timestamp, supplied_signature, raw_body):
    """Return HTTP status; never log authentication material."""
    if not authenticated(market_id, timestamp, supplied_signature, raw_body):
        return 401
    try:
        body = json.loads(raw_body)
        row = parse_sale(body)
    except (ValueError, TypeError, OverflowError, OSError, RecursionError):
        return 400
    event_id = body["event_id"]
    if not ingest_enabled():
        with _db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM cities_shadow_seen WHERE market_id=? AND event_id=?",
                            (market_id, event_id)).fetchone():
                return 409
            CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
            # Market headers are untrusted path components; use a stable safe filename.
            name = hashlib.sha256(market_id.encode()).hexdigest()
            with (CAPTURE_DIR / (name + ".jsonl")).open("a", encoding="utf-8") as out:
                out.write(json.dumps(body, ensure_ascii=False) + "\n")
            conn.execute("INSERT INTO cities_shadow_seen VALUES (?, ?)", (market_id, event_id))
        log.info("[cities shadow] sale captured, not booked")
        return 200
    with _db() as conn:
        # Serialize reservation across threads/processes, then release the write lock
        # before the existing ingest entry point opens its own transactions.
        conn.execute("BEGIN IMMEDIATE")
        saved = conn.execute("SELECT row_json, delivered FROM cities_seen "
                             "WHERE market_id=? AND event_id=?", (market_id, event_id)).fetchone()
        if saved:
            if saved[1]:
                return 409
            row = json.loads(saved[0])
        else:
            assign_occ(conn, market_id, row)
            conn.execute("INSERT INTO cities_seen (market_id, event_id, row_json) VALUES (?, ?, ?)",
                         (market_id, event_id, json.dumps(row)))
    import Restocker_db
    Restocker_db.add_csn_transactions_detailed(market_id, [row])
    with _db() as conn:
        conn.execute("UPDATE cities_seen SET delivered=1 WHERE market_id=? AND event_id=?",
                     (market_id, event_id))
    return 200


async def handle_sale(request):
    from aiohttp import web
    raw_body = await request.read()
    try:
        status = await asyncio.to_thread(
            receive_sale, request.headers.get("X-Cities-Market", ""),
            request.headers.get("X-Cities-Time", ""),
            request.headers.get("X-Cities-Signature", ""), raw_body)
    except Exception:
        # Exception text can contain input or secrets; keep this deliberately generic.
        log.error("[cities] delivery failed; sender should retry")
        return web.json_response({"error": "delivery failed"}, status=500)
    messages = {200: "accepted", 409: "already seen", 401: "unauthorized", 400: "malformed body"}
    return web.json_response({"status": messages[status]}, status=status)


WEBVIEW_TTL_MS = 24 * 60 * 60 * 1000


def parse_webview(body):
    """Whitelist the persisted snapshot: neither token nor extra fields enter JSON."""
    if not isinstance(body, dict):
        raise ValueError("expected object")

    def text(row, field):
        value = row.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > 256:
            raise ValueError("invalid text")
        return value

    def integer(value, minimum=0, maximum=2**63 - 1):
        if type(value) is not int or not minimum <= value <= maximum:
            raise ValueError("invalid integer")
        return value

    def price(value):
        if type(value) not in (int, float):
            raise ValueError("invalid price")
        amount = Decimal(str(value))
        if not amount.is_finite() or not 0 <= amount <= Decimal(2**63 - 1) / 100:
            raise ValueError("invalid price")
        return value

    token = body.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{22,128}", token):
        raise ValueError("invalid token")
    snapshot = {f: text(body, f) for f in ("owner_uuid", "owner_name", "server")}
    import uuid
    snapshot["owner_uuid"] = str(uuid.UUID(snapshot["owner_uuid"]))
    snapshot["time_ms"] = integer(body.get("time_ms"))
    if abs(snapshot["time_ms"] - time.time() * 1000) > 300_000:
        raise ValueError("stale snapshot")
    for field, limit in (("shops", 10000), ("sales", 50)):
        source = body.get(field)
        if not isinstance(source, list) or len(source) > limit:
            raise ValueError("invalid rows")
        result = []
        for row in source:
            if not isinstance(row, dict) or row.get("side") not in ("BUY", "SELL"):
                raise ValueError("invalid row")
            clean = dict(item=text(row, "item"), side=row["side"], price=price(row.get("price")))
            if field == "shops":
                clean["shop"] = text(row, "shop")
                if not re.fullmatch(r"[^:]+:-?[0-9]+:-?[0-9]+:-?[0-9]+", clean["shop"]):
                    raise ValueError("invalid location")
                if "stock" not in row or "city" not in row:
                    raise ValueError("missing stock or city")
                clean["stock"] = None if row["stock"] is None else integer(row["stock"])
                clean["city"] = None if row["city"] is None else text(row, "city")
                clean["qty"] = integer(row.get("qty", 1), 1, 64)
            else:
                clean["qty"] = integer(row.get("qty"), 1)
                clean["time_ms"] = integer(row.get("time_ms"), 0, 253402300799999)
                clean["buyer"] = text(row, "buyer")
            result.append(clean)
        snapshot[field] = result
    return hashlib.sha256(token.encode("ascii")).hexdigest(), snapshot


def receive_webview(market_id, timestamp, supplied_signature, raw_body):
    if not authenticated(market_id, timestamp, supplied_signature, raw_body):
        return 401
    try:
        token_hash, snapshot = parse_webview(json.loads(raw_body))
    except (ValueError, TypeError, OverflowError, RecursionError):
        return 400
    now = int(time.time() * 1000)
    with _db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM cities_webviews WHERE expires_ms<=?", (now,))
        owner = (market_id, snapshot["server"], snapshot["owner_uuid"])
        old = conn.execute("SELECT token_hash, time_ms FROM cities_webviews "
                           "WHERE market_id=? AND server=? AND owner_uuid=?", owner).fetchone()
        if old and old[0] == token_hash:
            return 200  # Exact link replay never renews its lifetime.
        if old and old[1] > snapshot["time_ms"]:
            return 400  # An older in-flight request cannot replace a newer snapshot.
        if conn.execute("SELECT 1 FROM cities_webviews WHERE token_hash=?", (token_hash,)).fetchone():
            return 400
        conn.execute("""INSERT INTO cities_webviews
            (token_hash, market_id, server, owner_uuid, time_ms, expires_ms, snapshot_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(market_id, server, owner_uuid) DO UPDATE SET
            token_hash=excluded.token_hash, time_ms=excluded.time_ms,
            expires_ms=excluded.expires_ms, snapshot_json=excluded.snapshot_json""",
            (token_hash, *owner, snapshot["time_ms"], now + WEBVIEW_TTL_MS,
             json.dumps(snapshot, ensure_ascii=False)))
    return 200


def get_webview(token):
    if not re.fullmatch(r"[A-Za-z0-9_-]{22,128}", token):
        return None
    digest = hashlib.sha256(token.encode("ascii")).hexdigest()
    with _db() as conn:
        init_schema(conn)
        row = conn.execute("SELECT snapshot_json, expires_ms FROM cities_webviews "
                           "WHERE token_hash=? AND expires_ms>?",
                           (digest, int(time.time() * 1000))).fetchone()
    return (json.loads(row[0]), row[1]) if row else None


_PRIVATE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                    "X-Robots-Tag": "noindex, nofollow, noarchive"}

SHOPLIST_MAX = 2000


def parse_shoplist(body):
    """Public shop list: whitelisted fields only. No owner uuid, no token, ever."""
    if not isinstance(body, dict) or set(body) - {"server", "time_ms", "shops"}:
        raise ValueError("expected {server, time_ms, shops}")

    def text(row, field, limit=64):
        value = row.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise ValueError("invalid text")
        return value

    def price(value):
        if value is None:
            return None
        if type(value) not in (int, float):
            raise ValueError("invalid price")
        amount = Decimal(str(value))
        if not amount.is_finite() or not 0 <= amount <= Decimal(2**63 - 1) / 100:
            raise ValueError("invalid price")
        return value

    time_ms = body.get("time_ms")
    if type(time_ms) is not int or abs(time_ms - time.time() * 1000) > 300_000:
        raise ValueError("invalid time")
    shops = body.get("shops")
    if not isinstance(shops, list) or len(shops) > SHOPLIST_MAX:
        raise ValueError("invalid shops")
    out = []
    allowed = {"shop", "owner_name", "city", "item", "qty", "buy", "sell", "stock", "unlimited"}
    for row in shops:
        if not isinstance(row, dict) or set(row) - allowed:
            raise ValueError("invalid row")
        clean = dict(shop=text(row, "shop", 128), owner_name=text(row, "owner_name"), item=text(row, "item"))
        if not re.fullmatch(r"[^:\s]+:-?[0-9]+:-?[0-9]+:-?[0-9]+", clean["shop"]):
            raise ValueError("invalid location")
        if not re.fullmatch(r"[a-z0-9_]{1,64}", clean["item"]):
            raise ValueError("invalid item")
        clean["city"] = None if row.get("city") is None else text(row, "city")
        qty = row.get("qty")
        if type(qty) is not int or not 1 <= qty <= 64 * 36:
            raise ValueError("invalid qty")
        clean["qty"] = qty
        clean["buy"], clean["sell"] = price(row.get("buy")), price(row.get("sell"))
        if clean["buy"] is None and clean["sell"] is None:
            raise ValueError("no side")
        stock = row.get("stock")
        if stock is not None and (type(stock) is not int or stock < 0):
            raise ValueError("invalid stock")
        clean["stock"] = stock
        unlimited = row.get("unlimited", False)
        if type(unlimited) is not bool:
            raise ValueError("invalid unlimited")
        clean["unlimited"] = unlimited
        out.append(clean)
    return text(body, "server"), time_ms, out


def receive_shoplist(market_id, timestamp, supplied_signature, raw_body):
    if not authenticated(market_id, timestamp, supplied_signature, raw_body):
        return 401
    try:
        server, time_ms, shops = parse_shoplist(json.loads(raw_body))
    except (ValueError, TypeError, OverflowError, RecursionError):
        return 400
    with _db() as conn:
        init_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        old = conn.execute("SELECT time_ms FROM cities_shoplist WHERE market_id=? AND server=?",
                           (market_id, server)).fetchone()
        if old and old[0] >= time_ms:
            return 200  # older or equal: an idempotent replay
        conn.execute("INSERT INTO cities_shoplist (market_id, server, time_ms, shops_json) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT(market_id, server) DO UPDATE SET time_ms=excluded.time_ms, "
                     "shops_json=excluded.shops_json",
                     (market_id, server, time_ms, json.dumps(shops, ensure_ascii=False)))
    return 200


def get_shoplist(market_id):
    """Every shop the plugin reported for this market (all servers), newest list per server."""
    out = []
    with _db() as conn:
        init_schema(conn)
        for server, time_ms, blob in conn.execute(
                "SELECT server, time_ms, shops_json FROM cities_shoplist WHERE market_id=? ORDER BY server",
                (str(market_id),)):
            for row in json.loads(blob):
                out.append(dict(row, server=server, time_ms=time_ms))
    return out


async def handle_shoplist(request):
    from aiohttp import web
    raw = await request.read()
    try:
        status = await asyncio.to_thread(receive_shoplist,
            request.headers.get("X-Cities-Market", ""), request.headers.get("X-Cities-Time", ""),
            request.headers.get("X-Cities-Signature", ""), raw)
    except Exception:
        log.error("[cities] shoplist delivery failed")
        return web.json_response({"error": "delivery failed"}, status=500)
    return web.json_response({"status": {200: "accepted", 401: "unauthorized", 400: "malformed body"}[status]},
                             status=status)


async def handle_webview(request):
    from aiohttp import web
    raw = await request.read()
    try:
        status = await asyncio.to_thread(receive_webview,
            request.headers.get("X-Cities-Market", ""), request.headers.get("X-Cities-Time", ""),
            request.headers.get("X-Cities-Signature", ""), raw)
    except Exception:
        log.error("[cities] webview delivery failed")
        return web.json_response({"error": "delivery failed"}, status=500, headers=_PRIVATE_HEADERS)
    return web.json_response({"status": {200: "accepted", 401: "unauthorized", 400: "malformed body"}[status]},
                             status=status, headers=_PRIVATE_HEADERS)


async def handle_shop_page(request):
    from aiohttp import web
    try:
        saved = await asyncio.to_thread(get_webview, request.match_info["token"])
        if saved is None:
            return web.Response(text="Not found", status=404, headers=_PRIVATE_HEADERS)
        from Restocker_web import render_cities_shops
        html = render_cities_shops(*saved)
        return web.Response(text=html, content_type="text/html", headers=_PRIVATE_HEADERS)
    except Exception:
        # Do not let exception/access logging include a private request URL.
        log.error("[cities] webview unavailable")
        return web.Response(text="Unavailable", status=500, headers=_PRIVATE_HEADERS)


def register_cities_routes(app):
    app.router.add_post("/api/cities/sale", handle_sale)
    app.router.add_post("/api/cities/webview", handle_webview)
    app.router.add_post("/api/cities/shoplist", handle_shoplist)
    app.router.add_get("/shops/{token}", handle_shop_page)
