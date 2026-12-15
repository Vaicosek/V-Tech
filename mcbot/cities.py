"""Cities wire protocol, replay protection and private shop snapshots."""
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

import unicodedata
from decimal import ROUND_HALF_UP

def mask_key(key):
    key = (key or "").strip()
    return f"{key[:4]}…{key[-2:]}" if len(key) > 8 else "••••"

def content_key(seller, actor, verb, qty, item_raw, coins, sale_date):
    # Preserve the original occurrence identity, including migrated counters.
    def clean(value):
        return re.sub(r"\s+", " ", re.sub("§.", "", unicodedata.normalize("NFC", str(value)), flags=re.DOTALL)).strip()
    centi = int((Decimal(str(coins)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return "\x1f".join(("csnsig.v3", clean(seller).lower(), clean(actor).lower(),
                         clean(verb).lower(), str(int(qty)), clean(item_raw), str(centi), sale_date))

log = logging.getLogger("mcbot.cities")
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
CREATE TABLE IF NOT EXISTS cities_shoplist (
    market_id TEXT NOT NULL, server TEXT NOT NULL, time_ms INTEGER NOT NULL, shops_json TEXT NOT NULL,
    PRIMARY KEY (market_id, server)
);
CREATE TABLE IF NOT EXISTS cities_webviews (
    token_hash TEXT NOT NULL UNIQUE,
    market_id TEXT NOT NULL, server TEXT NOT NULL, owner_uuid TEXT NOT NULL,
    time_ms INTEGER NOT NULL, expires_ms INTEGER NOT NULL, snapshot_json TEXT NOT NULL,
    PRIMARY KEY (market_id, server, owner_uuid)
);
CREATE TABLE IF NOT EXISTS cities_pages (
    market_id TEXT NOT NULL, server TEXT NOT NULL, slug TEXT NOT NULL,
    time_ms INTEGER NOT NULL, snapshot_json TEXT NOT NULL,
    PRIMARY KEY (market_id, server, slug)
);
CREATE TABLE IF NOT EXISTS cities_edits (
    edit_id TEXT PRIMARY KEY, market_id TEXT NOT NULL, server TEXT NOT NULL,
    owner_uuid TEXT NOT NULL, shop TEXT NOT NULL, qty INTEGER NOT NULL,
    buy REAL NOT NULL, sell REAL NOT NULL, created_ms INTEGER NOT NULL,
    expires_ms INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending', reason TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS cities_edits_pending ON cities_edits(market_id, server, status);
CREATE TABLE IF NOT EXISTS cities_shadow_seen (
    market_id TEXT NOT NULL, event_id TEXT NOT NULL,
    PRIMARY KEY (market_id, event_id)
);
"""


def _db():
    from .db import db
    return db()


def init_schema(conn):
    conn.executescript(SCHEMA)
    conn.execute("BEGIN IMMEDIATE")
    columns = {row[1] for row in conn.execute("PRAGMA table_info(cities_edits)")}
    view_columns = {row[1] for row in conn.execute("PRAGMA table_info(cities_webviews)")}
    if "created_ms" not in view_columns:
        conn.execute("ALTER TABLE cities_webviews ADD COLUMN created_ms INTEGER")
    for name, definition in (("item", "TEXT NOT NULL DEFAULT ''"),
                             ("token_hash", "TEXT NOT NULL DEFAULT ''"),
                             ("ended_ms", "INTEGER"),
                             ("action", "TEXT NOT NULL DEFAULT 'edit'"),
                             ("name", "TEXT"),
                             ("description", "TEXT")):
        if name not in columns:
            conn.execute(f"ALTER TABLE cities_edits ADD COLUMN {name} {definition}")
    conn.execute("CREATE INDEX IF NOT EXISTS cities_edits_link_time "
                 "ON cities_edits(token_hash, created_ms)")
    conn.commit()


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
    ckey = content_key(row["seller"], row["actor"], row["verb"], row["qty"],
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
    with _db() as conn:
        # Serialize reservation across threads/processes, then release the write lock
        # before booking the sale and marking it delivered in one transaction.
        conn.execute("BEGIN IMMEDIATE")
        saved = conn.execute("SELECT row_json, delivered FROM cities_seen "
                             "WHERE market_id=? AND event_id=?", (market_id, event_id)).fetchone()
        if saved:
            if saved[1]:
                return 409
            row = json.loads(saved[0])
        else:
            row.update(server_id=body["server"], shop=body["shop"], wire_item=body["item"])
            assign_occ(conn, market_id, row)
            conn.execute("INSERT INTO cities_seen (market_id, event_id, row_json) VALUES (?, ?, ?)",
                         (market_id, event_id, json.dumps(row)))
    from .db import book_sale
    return book_sale(market_id, event_id, row, body["server"])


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
    if status == 200 and request.app.get("sale_callback"):
        await request.app["sale_callback"](json.loads(raw_body))
    messages = {200: "accepted", 409: "already seen", 401: "unauthorized", 400: "malformed body"}
    return web.json_response({"status": messages[status]}, status=status)


WEBVIEW_TTL_MS = 24 * 60 * 60 * 1000
# A link lasts 24 h from its last use (page view or edit) and never past 7 days from /c shop web.
WEBVIEW_MAX_LIFE_MS = 7 * WEBVIEW_TTL_MS
EDIT_RETENTION_MS = 7 * WEBVIEW_TTL_MS
EDIT_RATE_WINDOW_MS = 60 * 60 * 1000
EDIT_RATE_LIMIT = 30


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
                # Optional owner-chosen label; absent or blank means none.
                clean["labels"] = "name" in row  # only a plugin that knows names gets the name fields on the page
                for label, limit in (("name", 64), ("description", 256)):
                    value = row.get(label)
                    if value is not None and not isinstance(value, str):
                        raise ValueError("invalid label")
                    clean[label] = (value or "").strip()[:limit] or None
                # Older personal snapshots are safe; old city snapshots cannot prove ownership.
                clean["owner_uuid"] = str(uuid.UUID(row["owner_uuid"])) if "owner_uuid" in row else (
                    snapshot["owner_uuid"] if clean["city"] is None else None)
            else:
                clean["qty"] = integer(row.get("qty"), 1)
                clean["time_ms"] = integer(row.get("time_ms"), 0, 253402300799999)
                clean["buyer"] = text(row, "buyer")
            result.append(clean)
        snapshot[field] = result
    if "depot" in body:
        snapshot["depot"] = parse_depot(body["depot"], text, integer, price)
    return hashlib.sha256(token.encode("ascii")).hexdigest(), snapshot


def parse_depot(source, text, integer, price):
    """Read-only depot report from the plugin: stock per item, this owner's supplies and payouts."""
    if not isinstance(source, dict) or set(source) != {"stock", "supplied", "payouts"}:
        raise ValueError("invalid depot")
    out = {}
    for name, limit in (("stock", 500), ("supplied", 500), ("payouts", 50)):
        rows = source[name]
        if not isinstance(rows, list) or len(rows) > limit:
            raise ValueError("invalid depot rows")
        clean = []
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("invalid depot row")
            entry = dict(depot=text(row, "depot"), item=text(row, "item"))
            if name == "payouts":
                if row.get("role") not in ("supplier", "owner"):
                    raise ValueError("invalid role")
                entry.update(time_ms=integer(row.get("time_ms"), 0, 253402300799999),
                             qty=integer(row.get("qty"), 0), coins=price(row.get("coins")), role=row["role"])
            else:
                entry["count"] = integer(row.get("count"))
            if name == "stock":
                entry["city"] = None if row.get("city") is None else text(row, "city")
            clean.append(entry)
        out[name] = clean
    return out


def receive_shoplist(market_id, timestamp, supplied_signature, raw_body):
    """Public shop list from the plugin: full list per server, a newer one replaces it, older/equal is a replay."""
    if not authenticated(market_id, timestamp, supplied_signature, raw_body):
        return 401
    from cities_feed import parse_shoplist   # one parser for both stacks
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
            return 200
        conn.execute("INSERT INTO cities_shoplist (market_id, server, time_ms, shops_json) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT(market_id, server) DO UPDATE SET time_ms=excluded.time_ms, "
                     "shops_json=excluded.shops_json",
                     (market_id, server, time_ms, json.dumps(shops, ensure_ascii=False)))
    return 200


def get_shoplist(market_id):
    out = []
    with _db() as conn:
        init_schema(conn)
        for server, time_ms, blob in conn.execute(
                "SELECT server, time_ms, shops_json FROM cities_shoplist WHERE market_id=? ORDER BY server",
                (str(market_id),)):
            for row in json.loads(blob):
                out.append(dict(row, server=server, time_ms=time_ms))
    return out


def receive_webview(market_id, timestamp, supplied_signature, raw_body):
    if not authenticated(market_id, timestamp, supplied_signature, raw_body):
        return 401
    try:
        token_hash, snapshot = parse_webview(json.loads(raw_body))
    except (ValueError, TypeError, OverflowError, RecursionError):
        return 400
    now = int(time.time() * 1000)
    with _db() as conn:
        init_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        # An expired row stays until its hard cap so the plugin's snapshot pushes cannot resurrect the link.
        conn.execute("DELETE FROM cities_webviews WHERE COALESCE(created_ms, time_ms) + ? <= ?", (WEBVIEW_MAX_LIFE_MS, now))
        owner = (market_id, snapshot["server"], snapshot["owner_uuid"])
        old = conn.execute("SELECT token_hash, time_ms FROM cities_webviews "
                           "WHERE market_id=? AND server=? AND owner_uuid=?", owner).fetchone()
        if old and old[0] == token_hash:
            # The same link may refresh its snapshot (live stock); it never renews the link's lifetime,
            # and an older or equal snapshot is an idempotent replay.
            if snapshot["time_ms"] > old[1]:
                conn.execute("UPDATE cities_webviews SET time_ms=?, snapshot_json=? WHERE token_hash=?",
                             (snapshot["time_ms"], json.dumps(snapshot, ensure_ascii=False), token_hash))
            return 200
        if old and old[1] > snapshot["time_ms"]:
            return 400  # An older in-flight request cannot replace a newer snapshot.
        if conn.execute("SELECT 1 FROM cities_webviews WHERE token_hash=?", (token_hash,)).fetchone():
            return 400
        conn.execute("""INSERT INTO cities_webviews
            (token_hash, market_id, server, owner_uuid, time_ms, expires_ms, snapshot_json, created_ms)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(market_id, server, owner_uuid) DO UPDATE SET
            token_hash=excluded.token_hash, time_ms=excluded.time_ms,
            expires_ms=excluded.expires_ms, snapshot_json=excluded.snapshot_json,
            created_ms=excluded.created_ms""",
            (token_hash, *owner, snapshot["time_ms"], now + WEBVIEW_TTL_MS,
             json.dumps(snapshot, ensure_ascii=False), now))
    return 200


def _touch(conn, digest, now):
    """Use of the link (page view or accepted edit) keeps it alive another 24 h, never past its hard cap."""
    conn.execute("UPDATE cities_webviews SET expires_ms=MIN(?, COALESCE(created_ms, time_ms) + ?) "
                 "WHERE token_hash=? AND expires_ms>?", (now + WEBVIEW_TTL_MS, WEBVIEW_MAX_LIFE_MS, digest, now))


# ---- public city pages: /cities/<slug>, fed by signed snapshots from the plugin ----

def city_slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:64]


def _text(value, limit=64):
    if not isinstance(value, str) or not value or len(value) > limit:
        raise ValueError("bad text")
    return value


def _number(value, low=-1, high=1_000_000_000):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ValueError("bad number")
    return value


def parse_citypage(body):
    """Whitelist a city snapshot; "gone" asks to remove the page."""
    if not isinstance(body, dict):
        raise ValueError("body")
    server = _text(body.get("server"), 64)
    name = _text(body.get("name"), 64)
    time_ms = body.get("time_ms")
    if isinstance(time_ms, bool) or not isinstance(time_ms, int) or time_ms < 0:
        raise ValueError("time")
    slug = city_slug(name)
    if not slug:
        raise ValueError("name")
    if body.get("gone") is True:
        return server, slug, dict(server=server, name=name, time_ms=time_ms, gone=True)
    members = body.get("members")
    shops = body.get("shops")
    if not isinstance(members, list) or len(members) > 500 or not isinstance(shops, list) or len(shops) > 300:
        raise ValueError("lists")
    treasury = body.get("treasury")
    snapshot = dict(server=server, name=name, time_ms=time_ms,
                    type=_text(body.get("type"), 32), government=_text(body.get("government"), 32),
                    level=int(_number(body.get("level", 0), 0, 5)),
                    occupied_by=_text(body["occupied_by"], 64) if isinstance(body.get("occupied_by"), str) else "",
                    buildings=[dict(name=_text(x.get("name"), 64), ok=x.get("ok") is not False)
                               for x in (body.get("buildings") or [])[:60] if isinstance(x, dict)],
                    trade_capital=body.get("trade_capital") is True,
                    market=_text(body["market"], 96) if isinstance(body.get("market"), str) else "",
                    members=[_text(m, 64) for m in members], claims=int(_number(body.get("claims"), 0, 1_000_000)),
                    treasury=None if treasury is None else _number(treasury, -1_000_000_000_000, 1_000_000_000_000),
                    shops=[dict(item=_text(x.get("item"), 80), qty=int(_number(x.get("qty"), 0, 64)),
                                buy=_number(x.get("buy")), sell=_number(x.get("sell")), owner=_text(x.get("owner"), 64))
                           for x in shops if isinstance(x, dict)])
    return server, slug, snapshot


_TOMBSTONE = '{"gone": true}'


def receive_citypage(market_id, timestamp, supplied_signature, raw_body):
    if not authenticated(market_id, timestamp, supplied_signature, raw_body):
        return 401
    try:
        server, slug, snapshot = parse_citypage(json.loads(raw_body))
    except (ValueError, TypeError, AttributeError, OverflowError, RecursionError):
        return 400
    with _db() as conn:
        init_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        old = conn.execute("SELECT time_ms, snapshot_json FROM cities_pages WHERE market_id=? AND server=? AND slug=?",
                           (market_id, server, slug)).fetchone()
        if old and old[0] > snapshot["time_ms"]:
            return 200  # a late delivery never replaces a newer snapshot
        if old and old[1] == _TOMBSTONE and old[0] >= snapshot["time_ms"] and not snapshot.get("gone"):
            return 200  # a replayed push from before the city was deleted never brings it back
        if snapshot.get("gone"):
            # Keep a tombstone with the removal time: only a push made after it (a city founded again) shows the page.
            conn.execute("""INSERT INTO cities_pages (market_id, server, slug, time_ms, snapshot_json) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(market_id, server, slug) DO UPDATE SET time_ms=excluded.time_ms, snapshot_json=excluded.snapshot_json""",
                (market_id, server, slug, snapshot["time_ms"], _TOMBSTONE))
            return 200
        conn.execute("""INSERT INTO cities_pages (market_id, server, slug, time_ms, snapshot_json) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(market_id, server, slug) DO UPDATE SET time_ms=excluded.time_ms, snapshot_json=excluded.snapshot_json""",
            (market_id, server, slug, snapshot["time_ms"], json.dumps(snapshot, ensure_ascii=False)))
    return 200


def get_citypage(slug):
    if not re.fullmatch(r"[a-z0-9-]{1,64}", slug or ""):
        return None
    with _db() as conn:
        init_schema(conn)
        row = conn.execute("SELECT snapshot_json FROM cities_pages WHERE slug=? AND snapshot_json!=? "
                           "ORDER BY time_ms DESC LIMIT 1", (slug, _TOMBSTONE)).fetchone()
    return json.loads(row[0]) if row else None


def get_webview(token):
    if not re.fullmatch(r"[A-Za-z0-9_-]{22,128}", token):
        return None
    digest = hashlib.sha256(token.encode("ascii")).hexdigest()
    with _db() as conn:
        init_schema(conn)
        row = conn.execute("SELECT snapshot_json, expires_ms, market_id, server, owner_uuid, COALESCE(created_ms, time_ms) FROM cities_webviews "
                           "WHERE token_hash=? AND expires_ms>?",
                           (digest, int(time.time() * 1000))).fetchone()
        if row is None:
            return None
        _touch(conn, digest, int(time.time() * 1000))
        _expire_edits(conn, int(time.time() * 1000))
        snapshot = json.loads(row[0])
        snapshot["edits"] = [dict(r) for r in conn.execute(
            "SELECT * FROM cities_edits WHERE market_id=? AND server=? AND owner_uuid=? "
            "ORDER BY created_ms DESC, rowid DESC LIMIT 1000", (row[2], row[3], row[4]))]
    # Reflect confirmed settings in the price table as well as in the edit form.
    latest = {}
    removed = set()
    for edit in snapshot["edits"]:
        if edit["status"] == "applied" and edit.get("action") == "remove":
            if (edit["ended_ms"] or edit["created_ms"]) >= snapshot["time_ms"]:
                removed.add(edit["shop"])
        elif edit["status"] == "applied":
            latest.setdefault((edit["shop"], edit["item"]), edit)
    offers = []
    seen = set()
    for offer in snapshot["shops"]:
        if offer["shop"] in removed:
            continue
        edit = latest.get((offer["shop"], offer["item"]))
        if edit and edit["status"] == "applied" and edit["created_ms"] >= snapshot["time_ms"]:
            if offer["shop"] not in seen:
                labels = {k: edit[k] for k in ("name", "description") if edit.get(k) is not None}
                for side, field in (("BUY", "buy"), ("SELL", "sell")):
                    if edit[field] >= 0:
                        offers.append(dict(offer, side=side, price=edit[field], qty=edit["qty"], **labels))
                seen.add(offer["shop"])
        else:
            offers.append(offer)
    snapshot["shops"] = offers
    return snapshot, min(int(time.time() * 1000) + WEBVIEW_TTL_MS, row[5] + WEBVIEW_MAX_LIFE_MS)  # the sliding expiry after this view


_PRIVATE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                    "X-Robots-Tag": "noindex, nofollow, noarchive", "X-Frame-Options": "DENY"}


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


async def handle_shoplist_read(request):
    """Public, read-only: the market's shops as the plugin reported them (no owner uuid, no tokens)."""
    from aiohttp import web
    market = request.query.get("market", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", market):
        return web.json_response({"error": "bad market"}, status=400)
    shops = await asyncio.to_thread(get_shoplist, market)
    return web.json_response({"market": market, "shops": shops},
                             headers={"Cache-Control": "public, max-age=30"})


async def handle_citypage(request):
    from aiohttp import web
    raw = await request.read()
    try:
        status = await asyncio.to_thread(receive_citypage,
            request.headers.get("X-Cities-Market", ""), request.headers.get("X-Cities-Time", ""),
            request.headers.get("X-Cities-Signature", ""), raw)
    except Exception:
        log.error("[cities] city page delivery failed")
        return web.json_response({"error": "delivery failed"}, status=500)
    return web.json_response({"status": {200: "accepted", 401: "unauthorized", 400: "malformed body"}[status]}, status=status)


async def handle_city_page(request):
    from aiohttp import web
    try:
        snapshot = await asyncio.to_thread(get_citypage, request.match_info["slug"].lower())
        if snapshot is None:
            return web.Response(text="Not found", status=404)
        from .web import render_city_page
        return web.Response(text=render_city_page(snapshot), content_type="text/html",
                            headers={"Cache-Control": "no-cache", "Referrer-Policy": "no-referrer"})
    except Exception:
        log.error("[cities] city page unavailable")
        return web.Response(text="Unavailable", status=500)


async def handle_shop_page(request):
    from aiohttp import web
    try:
        saved = await asyncio.to_thread(get_webview, request.match_info["token"])
        if saved is None:
            return web.Response(text="Not found", status=404, headers=_PRIVATE_HEADERS)
        from .web import render_cities_shops
        html = render_cities_shops(*saved, token=request.match_info["token"])
        return web.Response(text=html, content_type="text/html", headers=_PRIVATE_HEADERS)
    except Exception:
        # Do not let exception/access logging include a private request URL.
        log.error("[cities] webview unavailable")
        return web.Response(text="Unavailable", status=500, headers=_PRIVATE_HEADERS)


async def handle_shop_stock(request):
    """Small JSON for the open page to poll: current stock per shop and the snapshot time. Same link rules as the page."""
    from aiohttp import web
    try:
        saved = await asyncio.to_thread(get_webview, request.match_info["token"])
        if saved is None:
            return web.json_response({"error": "not found"}, status=404, headers=_PRIVATE_HEADERS)
        snapshot = saved[0]
        rows, seen = [], set()
        for offer in snapshot["shops"]:
            if offer["shop"] in seen:
                continue
            seen.add(offer["shop"])
            rows.append({"shop": offer["shop"], "stock": offer["stock"], "qty": offer["qty"],
                         "buys": any(o["shop"] == offer["shop"] and o["side"] == "BUY" for o in snapshot["shops"])})
        pending = any(e["status"] == "pending" for e in snapshot.get("edits", []))
        return web.json_response({"time_ms": snapshot["time_ms"], "shops": rows, "pending": pending}, headers=_PRIVATE_HEADERS)
    except Exception:
        log.error("[cities] stock unavailable")
        return web.json_response({"error": "unavailable"}, status=500, headers=_PRIVATE_HEADERS)


def register_cities_routes(app):
    app.router.add_post("/api/cities/sale", handle_sale)
    app.router.add_post("/api/cities/webview", handle_webview)
    app.router.add_post("/api/cities/shoplist", handle_shoplist)
    app.router.add_get("/api/cities/shoplist", handle_shoplist_read)
    app.router.add_post("/api/cities/citypage", handle_citypage)
    app.router.add_get("/cities/{slug}", handle_city_page)
    app.router.add_get("/shops/{token}", handle_shop_page)
    app.router.add_get("/shops/{token}/stock", handle_shop_stock)
    app.router.add_post("/shops/{token}/edit", handle_edit)
    app.router.add_post("/shops/{token}/remove", handle_remove)
    app.router.add_get("/api/cities/pending", handle_pending)
    app.router.add_post("/api/cities/edit_ack", handle_edit_ack)


# Edits are durable and scoped by market, server and the bearer link's owner.
def csrf_for(token):
    return hashlib.sha256(("cities-shop-edit-csrf:" + token).encode("ascii")).hexdigest()


def _expire_edits(conn, now):
    # Old edits cannot prove which item the owner intended to reprice.
    conn.execute("UPDATE cities_edits SET status='refused', reason='Missing item. Reload the shop page.', "
                 "ended_ms=? WHERE status='pending' AND item=''", (now,))
    conn.execute("UPDATE cities_edits SET status='expired', reason='Edit expired after 24h.', "
                 "ended_ms=expires_ms WHERE status='pending' AND expires_ms<=?", (now,))
    # Legacy terminal rows have no answer timestamp; retain through expiry + a week.
    conn.execute("DELETE FROM cities_edits WHERE status!='pending' "
                 "AND COALESCE(ended_ms, expires_ms)<=?", (now - EDIT_RETENTION_MS,))


def clean_label(form, field, limit):
    """None when the form has no such field (leave as is); "" clears it; otherwise the trimmed text."""
    if field not in form:
        return None
    value = " ".join(str(form[field]).split())
    if len(value) > limit or any(ord(c) < 32 or c in "§&<>" for c in value):
        raise ValueError("label")
    return value


def queue_edit(token, form):
    import uuid
    if not re.fullmatch(r"[A-Za-z0-9_-]{22,128}", token):
        return 404
    digest = hashlib.sha256(token.encode("ascii")).hexdigest()
    now = int(time.time() * 1000)
    with _db() as conn:
        init_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        view = conn.execute("SELECT * FROM cities_webviews WHERE token_hash=? AND expires_ms>?",
                            (digest, now)).fetchone()
        if view is None:
            return 404
        if not hmac.compare_digest(str(form.get("csrf", "")).encode("utf-8"), csrf_for(token).encode("ascii")):
            return 403
        _touch(conn, digest, now)
        snapshot = json.loads(view["snapshot_json"])
        shop = form.get("shop")
        item = form.get("item")
        if not any(s["shop"] == shop and s["item"] == item and s.get("owner_uuid") == view["owner_uuid"]
                   for s in snapshot["shops"]):
            return 403
        if conn.execute("SELECT 1 FROM cities_edits WHERE market_id=? AND server=? AND shop=? AND "
                        "action='remove' AND status='applied' AND COALESCE(ended_ms, created_ms)>=?",
                        (view["market_id"], view["server"], shop, snapshot["time_ms"])).fetchone():
            return 403
        try:
            edit_id = str(uuid.UUID(form["edit_id"]))
            if not re.fullmatch(r"[0-9]{1,2}", form["qty"]):
                return 400
            qty = int(form["qty"])
            def price(value):
                if value == "-":
                    return -1.0
                if not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?", value):
                    raise ValueError()
                amount = Decimal(value)
                if amount > 1_000_000:
                    raise ValueError()
                return float(amount)
            def side_price(name):
                if "side_controls" in form and name + "_enabled" not in form:
                    return -1.0
                return price(form[name])
            buy, sell = side_price("buy"), side_price("sell")
            if not 1 <= qty <= 64 or (buy < 0 and sell < 0):
                return 400
            name, description = clean_label(form, "name", 32), clean_label(form, "description", 120)
        except (KeyError, ValueError, TypeError):
            return 400
        values = (view["market_id"], view["server"], view["owner_uuid"], shop, item, qty, buy, sell, name, description)
        old = conn.execute("SELECT market_id, server, owner_uuid, shop, item, qty, buy, sell, name, description "
                           "FROM cities_edits WHERE edit_id=?", (edit_id,)).fetchone()
        if old:
            return 303 if tuple(old) == values else 409
        _expire_edits(conn, now)
        if conn.execute("SELECT COUNT(*) FROM cities_edits WHERE token_hash=? AND created_ms>?",
                        (digest, now - EDIT_RATE_WINDOW_MS)).fetchone()[0] >= EDIT_RATE_LIMIT:
            return 429
        if conn.execute("SELECT 1 FROM cities_edits WHERE market_id=? AND server=? AND shop=? "
                        "AND status='pending'", (values[0], values[1], shop)).fetchone():
            return 409
        conn.execute("INSERT INTO cities_edits (edit_id, market_id, server, owner_uuid, shop, item, qty, buy, sell, "
                     "name, description, created_ms, expires_ms, token_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (edit_id, *values, now, now + WEBVIEW_TTL_MS, digest))
    return 303


def queue_remove(token, form):
    """Owner asks the plugin to close a shop (the chest stays). Same edit queue and poll path as price edits."""
    import uuid
    if not re.fullmatch(r"[A-Za-z0-9_-]{22,128}", token):
        return 404
    digest = hashlib.sha256(token.encode("ascii")).hexdigest()
    now = int(time.time() * 1000)
    with _db() as conn:
        init_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        view = conn.execute("SELECT * FROM cities_webviews WHERE token_hash=? AND expires_ms>?",
                            (digest, now)).fetchone()
        if view is None:
            return 404
        if not hmac.compare_digest(str(form.get("csrf", "")).encode("utf-8"), csrf_for(token).encode("ascii")):
            return 403
        _touch(conn, digest, now)
        snapshot = json.loads(view["snapshot_json"])
        shop, item = form.get("shop"), form.get("item")
        if not any(s["shop"] == shop and s["item"] == item and s.get("owner_uuid") == view["owner_uuid"]
                   for s in snapshot["shops"]):
            return 403
        if form.get("confirm") != "remove":
            return 400
        try:
            edit_id = str(uuid.UUID(form["edit_id"]))
        except (KeyError, ValueError, TypeError):
            return 400
        # qty 1 with both sides off: a plugin that predates the action field refuses it ("at least one side"),
        # so it can never reprice by accident.
        values = (view["market_id"], view["server"], view["owner_uuid"], shop, item, 1, -1.0, -1.0)
        old = conn.execute("SELECT market_id, server, owner_uuid, shop, item, qty, buy, sell "
                           "FROM cities_edits WHERE edit_id=? AND action='remove'", (edit_id,)).fetchone()
        if old:
            return 303 if tuple(old) == values else 409
        if conn.execute("SELECT 1 FROM cities_edits WHERE edit_id=?", (edit_id,)).fetchone():
            return 409
        _expire_edits(conn, now)
        if conn.execute("SELECT COUNT(*) FROM cities_edits WHERE token_hash=? AND created_ms>?",
                        (digest, now - EDIT_RATE_WINDOW_MS)).fetchone()[0] >= EDIT_RATE_LIMIT:
            return 429
        if conn.execute("SELECT 1 FROM cities_edits WHERE market_id=? AND server=? AND shop=? "
                        "AND status='pending'", (values[0], values[1], shop)).fetchone():
            return 409
        conn.execute("INSERT INTO cities_edits (edit_id, market_id, server, owner_uuid, shop, item, qty, buy, sell, "
                     "created_ms, expires_ms, token_hash, action) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'remove')",
                     (edit_id, *values, now, now + WEBVIEW_TTL_MS, digest))
    return 303


def _drop_lost_shop_edits(conn, market, server):
    """A queued edit is refused when a snapshot newer than the edit shows its owner no longer has the shop (sold, removed,
    rights lost). The plugin checks owner and rights again when it applies the edit; this stops the stale edit leaving the bot."""
    rows = conn.execute("SELECT edit_id, owner_uuid, shop, created_ms FROM cities_edits "
                        "WHERE market_id=? AND server=? AND status='pending'", (market, server)).fetchall()
    now = int(time.time() * 1000)
    for edit_id, owner, shop, created in rows:
        view = conn.execute("SELECT snapshot_json, time_ms FROM cities_webviews WHERE market_id=? AND server=? AND owner_uuid=?",
                            (market, server, owner)).fetchone()
        if view is None or view[1] <= created:
            continue
        if any(row.get("shop") == shop for row in json.loads(view[0]).get("shops", [])):
            continue
        conn.execute("UPDATE cities_edits SET status='refused', reason=?, ended_ms=? WHERE edit_id=? AND status='pending'",
                     ("That shop is no longer yours.", now, edit_id))


def pending_edits(market, server):
    with _db() as conn:
        init_schema(conn)
        _expire_edits(conn, int(time.time() * 1000))
        _drop_lost_shop_edits(conn, market, server)
        return [dict(r) for r in conn.execute(
            "SELECT edit_id, server, owner_uuid, shop, item, qty, buy, sell, expires_ms, action, name, description FROM cities_edits "
            "WHERE market_id=? AND server=? AND status='pending' ORDER BY created_ms, rowid LIMIT 100",
            (market, server))]


def acknowledge_edit(market, body):
    if (not isinstance(body, dict) or type(body.get("ok")) is not bool
            or not isinstance(body.get("reason"), str) or len(body["reason"]) > 500
            or not isinstance(body.get("edit_id"), str) or not isinstance(body.get("server"), str)):
        return 400
    with _db() as conn:
        init_schema(conn)
        _expire_edits(conn, int(time.time() * 1000))
        row = conn.execute("SELECT status FROM cities_edits WHERE market_id=? AND server=? AND edit_id=?",
                           (market, body["server"], body["edit_id"])).fetchone()
        if row is None:
            return 404
        # Expiry is not an answer: the first plugin acknowledgement wins.
        if row[0] in ("pending", "expired"):
            conn.execute("UPDATE cities_edits SET status=?, reason=?, ended_ms=? WHERE edit_id=? "
                         "AND status IN ('pending', 'expired')",
                         ("applied" if body["ok"] else "refused", body["reason"],
                          int(time.time() * 1000), body["edit_id"]))
    return 200


async def handle_edit(request):
    from aiohttp import web
    token = request.match_info["token"]
    form = await request.post()
    status = await asyncio.to_thread(queue_edit, token, form)
    if status == 303:
        return web.Response(status=303, headers={**_PRIVATE_HEADERS,
                            "Location": "/shops/" + token})
    message = {404: "Not found", 403: "Forbidden", 400:
        "Use quantity 1–64 and prices 0–1000000 (up to two decimals). Keep at least one side on. "
        "Name up to 32 and description up to 120 characters, without § & < >.",
        429: "This link allows 30 edits per hour. Wait an hour and try again.",
        409: "This shop already has a pending edit, or this form was already used. Reload the page."}[status]
    if status == 400:
        for name, label in (("buy", "Customer pays"), ("sell", "Customer gets")):
            if ("side_controls" not in form or name + "_enabled" in form) and not form.get(name, "").strip():
                message = f"Enter a price for {label}, or turn that side off."
                break
    if status in (400, 409, 429):
        saved = await asyncio.to_thread(get_webview, token)
        if saved is not None:
            from .web import render_cities_shops
            html = render_cities_shops(*saved, token=token, failed_form=form, error=message)
            return web.Response(status=status, text=html, content_type="text/html", headers=_PRIVATE_HEADERS)
    return web.Response(status=status, text=message, headers=_PRIVATE_HEADERS)


async def handle_remove(request):
    from aiohttp import web
    token = request.match_info["token"]
    form = await request.post()
    status = await asyncio.to_thread(queue_remove, token, form)
    if status == 303:
        return web.Response(status=303, headers={**_PRIVATE_HEADERS, "Location": "/shops/" + token})
    message = {404: "Not found", 403: "Forbidden",
               400: "Please confirm: tick the box to say you want this shop removed.",
               429: "This link allows 30 edits per hour. Wait an hour and try again.",
               409: "This shop already has a pending change, or this form was already used. Reload the page."}[status]
    if status in (400, 409, 429):
        saved = await asyncio.to_thread(get_webview, token)
        if saved is not None:
            from .web import render_cities_shops
            html = render_cities_shops(*saved, token=token, error=message)
            return web.Response(status=status, text=html, content_type="text/html", headers=_PRIVATE_HEADERS)
    return web.Response(status=status, text=message, headers=_PRIVATE_HEADERS)


async def handle_pending(request):
    from aiohttp import web
    market = request.headers.get("X-Cities-Market", "")
    server = request.query.get("server", "")
    # Sign the endpoint purpose and server, without ambiguous query encoding.
    payload = ("pending\n" + server).encode("utf-8")
    valid = await asyncio.to_thread(authenticated, market, request.headers.get("X-Cities-Time", ""),
                                   request.headers.get("X-Cities-Signature", ""), payload)
    if not valid:
        return web.json_response({"error": "unauthorized"}, status=401, headers=_PRIVATE_HEADERS)
    return web.json_response({"edits": await asyncio.to_thread(pending_edits, market, server)},
                             headers=_PRIVATE_HEADERS)


async def handle_edit_ack(request):
    from aiohttp import web
    raw = await request.read()
    market = request.headers.get("X-Cities-Market", "")
    valid = await asyncio.to_thread(authenticated, market, request.headers.get("X-Cities-Time", ""),
                                   request.headers.get("X-Cities-Signature", ""), raw)
    if not valid:
        status = 401
    else:
        try:
            status = await asyncio.to_thread(acknowledge_edit, market, json.loads(raw))
        except (ValueError, TypeError, RecursionError):
            status = 400
    return web.json_response({"status": status}, status=status, headers=_PRIVATE_HEADERS)
