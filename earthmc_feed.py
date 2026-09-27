"""earthmc_feed — EarthMC shop sales, from the official API, into the CSN ingest path.

WHY THIS EXISTS
═══════════════
Abex moved from Stoneworks to EarthMC (play.earthmc.net). EarthMC shops are not
ChestShop signs, so the CSN Export mod has nothing to read there. It does not need
to: EarthMC publishes an official API (https://api.earthmc.net/v4) whose `/events`
endpoint is a Server-Sent-Events stream carrying ShopSoldItem / ShopBoughtItem /
ShopOutOfStock / ShopOutOfSpace / ShopOutOfGold.

SCOPE — same as /csn. Shop events are sent ONLY to the key's owner, so one key sees
one player's shops. Each market owner registers their own key (`/api key create`
in-game) against their market id; this module holds one stream per key.

SHADOW MODE (default). The shop-event payload is NOT documented in EarthMC's
OpenAPI spec. Until one real event has been read, field names and — critically —
whether `price` is per piece, per stack or per transaction are GUESSES. So by
default every event is only CAPTURED (raw JSON lines under data/earthmc/) and
parsed into a preview row that is logged but NOT booked. Set
EARTHMC_INGEST=1 only after `parse_shop_event` has been checked against real
captures. Booking a guessed price into the ledger is exactly the per-piece /
per-stack bug this codebase keeps paying for.

DEDUP. A stream delivers each sale once; the risks are (a) a reconnect replaying
events and (b) two genuinely identical sales on one day. (a) is caught by the
event id, when EarthMC sends one (`emc_seen`). (b) is handled by minting `occ` from
a persisted per-day counter (`emc_occ`) — NOT by csn_sig.assign_occurrences, whose
file-scoped numbering would give every single-event batch occ=1 and silently merge
the second identical sale into the first.

Keys are secrets: they live only in the (git-ignored) restocker.db and are never
logged; `mask_key` is the only form that reaches a log line or a reply.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

log = logging.getLogger("restocker.earthmc")

API_BASE = os.getenv("EARTHMC_API_BASE", "https://api.earthmc.net/v4").rstrip("/")
SHOP_EVENTS = ("ShopSoldItem", "ShopBoughtItem",
               "ShopOutOfStock", "ShopOutOfSpace", "ShopOutOfGold")
SALE_EVENTS = {"ShopSoldItem", "ShopBoughtItem"}
CAPTURE_DIR = Path(os.getenv("EARTHMC_CAPTURE_DIR", "data/earthmc"))


def ingest_enabled() -> bool:
    return os.getenv("EARTHMC_INGEST", "0").strip() == "1"


def mask_key(key: str) -> str:
    key = (key or "").strip()
    return f"{key[:4]}…{key[-2:]}" if len(key) > 8 else "••••"


# ── schema ──────────────────────────────────────────────────────────────────
SCHEMA = """
CREATE TABLE IF NOT EXISTS emc_keys (
    market_id     TEXT PRIMARY KEY,          -- Abex market id (an id, never a name)
    api_key       TEXT NOT NULL,             -- secret: never logged, never echoed
    owner_ign     TEXT NOT NULL DEFAULT '',  -- shop owner as the ledger shows them
    added_by      TEXT NOT NULL DEFAULT '',  -- Discord id of whoever registered it
    added_at      TEXT NOT NULL DEFAULT (datetime('now')),
    enabled       INTEGER NOT NULL DEFAULT 1,
    last_event_at TEXT,
    last_error    TEXT
);
CREATE TABLE IF NOT EXISTS emc_seen (       -- reconnect replay guard, by event id
    market_id TEXT NOT NULL,
    event_id  TEXT NOT NULL,
    seen_at   TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (market_id, event_id)
);
CREATE TABLE IF NOT EXISTS emc_occ (        -- per-day occurrence counter for csn_sig
    market_id TEXT NOT NULL,
    ckey      TEXT NOT NULL,                -- csn_sig.content_key(...)
    n         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (market_id, ckey)
);
"""


def init_schema(conn) -> None:
    conn.executescript(SCHEMA)


# ── key store ───────────────────────────────────────────────────────────────
def _db():
    import Restocker_db
    return Restocker_db.db()


def set_key(market_id: str, api_key: str, owner_ign: str, added_by: str) -> None:
    with _db() as conn:
        init_schema(conn)
        conn.execute(
            """INSERT INTO emc_keys (market_id, api_key, owner_ign, added_by, enabled)
               VALUES (?, ?, ?, ?, 1)
               ON CONFLICT(market_id) DO UPDATE SET
                 api_key=excluded.api_key, owner_ign=excluded.owner_ign,
                 added_by=excluded.added_by, added_at=datetime('now'),
                 enabled=1, last_error=NULL""",
            (market_id, api_key.strip(), owner_ign.strip(), str(added_by)))


def remove_key(market_id: str) -> bool:
    with _db() as conn:
        init_schema(conn)
        return conn.execute("DELETE FROM emc_keys WHERE market_id=?",
                            (market_id,)).rowcount > 0


def list_keys() -> list:
    with _db() as conn:
        init_schema(conn)
        return [dict(r) for r in conn.execute(
            "SELECT * FROM emc_keys WHERE enabled=1 ORDER BY market_id")]


def _mark(market_id: str, *, event: bool = False, error: Optional[str] = None) -> None:
    with _db() as conn:
        if event:
            conn.execute("UPDATE emc_keys SET last_event_at=datetime('now'), "
                         "last_error=NULL WHERE market_id=?", (market_id,))
        if error is not None:
            conn.execute("UPDATE emc_keys SET last_error=? WHERE market_id=?",
                         (error[:300], market_id))


# ── SSE framing ─────────────────────────────────────────────────────────────
class SSEParser:
    """Incremental text/event-stream parser (WHATWG rules, the parts that matter).

    feed(text) -> list of {"event", "data", "id"}; `data` is the joined data lines.
    Comment lines (":keepalive") and unknown fields are ignored."""

    def __init__(self):
        self._buf = ""
        self._event = ""
        self._data: list = []
        self._id = None
        self.last_id = None

    def feed(self, chunk: str) -> list:
        out = []
        self._buf += chunk.replace("\r\n", "\n").replace("\r", "\n")
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            if line == "":
                if self._data:
                    out.append({"event": self._event or "message",
                                "data": "\n".join(self._data), "id": self._id})
                    if self._id is not None:
                        self.last_id = self._id
                self._event, self._data, self._id = "", [], None
                continue
            if line.startswith(":"):
                continue
            field, _, value = line.partition(":")
            if value.startswith(" "):
                value = value[1:]
            if field == "event":
                self._event = value
            elif field == "data":
                self._data.append(value)
            elif field == "id":
                self._id = value
        return out


# ── event -> CSN row ────────────────────────────────────────────────────────
_ITEM_KEYS = ("item", "material", "itemType", "item_type", "itemName")
_QTY_KEYS = ("amount", "quantity", "qty", "count")
_TOTAL_KEYS = ("total", "totalPrice", "total_price", "gold", "cost")
_PRICE_KEYS = ("price", "unitPrice", "unit_price")
_ACTOR_KEYS = ("customer", "player", "buyer", "seller", "trader", "playerName", "name")
_TIME_KEYS = ("timestamp", "time", "date", "createdAt")
_ID_KEYS = ("id", "eventId", "event_id", "uuid")


def _pick(d: dict, keys) -> object:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def _name_of(v) -> str:
    if isinstance(v, dict):
        return str(_pick(v, ("name", "username", "ign")) or "")
    return str(v or "")


def _unwrap(frame: dict) -> tuple:
    """-> (event_type, payload dict). Handles both `event: X` + data JSON and a
    single JSON envelope like {"type": X, "data": {...}}."""
    try:
        body = json.loads(frame.get("data") or "{}")
    except json.JSONDecodeError:
        return frame.get("event") or "", {}
    if not isinstance(body, dict):
        return frame.get("event") or "", {}
    etype = frame.get("event") or ""
    if etype in ("", "message"):
        etype = str(body.get("type") or body.get("event") or body.get("name") or "")
    inner = body.get("data") if isinstance(body.get("data"), dict) else None
    return etype, (inner if inner is not None else body)


def _iso_ts(v) -> str:
    if isinstance(v, (int, float)):
        secs = v / 1000.0 if v > 1e11 else float(v)
        return datetime.fromtimestamp(secs, tz=timezone.utc).isoformat(timespec="seconds")
    if isinstance(v, str) and v:
        try:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).isoformat(timespec="seconds")
        except ValueError:
            pass
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_shop_event(frame: dict, owner_ign: str) -> Optional[dict]:
    """One SSE frame -> a CSN-shaped row, or None if it is not a sale.

    Row shape matches what Restocker_main's CSN export path hands to
    `add_csn_transactions_detailed`: seller/actor/verb/item/item_raw/qty/coins/
    coins_str/sale_date/sale_ts. `occ` is added later, by `assign_occ`.

    Direction, from the SHOP's point of view (EarthMC's event names):
      ShopSoldItem   -> the shop sold, the customer BOUGHT -> verb "bought", +coins
      ShopBoughtItem -> the shop bought, the customer SOLD -> verb "sold",   -coins
    which is the CSN convention (income is "bought", spend is negative "sold").

    Money: a transaction total is used when the payload has one. Otherwise the
    UNIT price × qty — ASSUMED per piece. `_price_basis` records which, so a
    wrong assumption is visible in the preview log instead of in a dividend."""
    etype, p = _unwrap(frame)
    if etype not in SALE_EVENTS or not p:
        return None
    item = _pick(p, _ITEM_KEYS)
    if isinstance(item, dict):
        item = _pick(item, ("type", "material", "name"))
    qty = _pick(p, _QTY_KEYS)
    actor = _name_of(_pick(p, _ACTOR_KEYS))
    if not item or qty is None:
        return None
    try:
        qty_i = int(qty)
    except (TypeError, ValueError):
        return None

    from decimal import Decimal, InvalidOperation
    total = _pick(p, _TOTAL_KEYS)
    basis = "total"
    if total is None:
        unit = _pick(p, _PRICE_KEYS)
        if unit is None:
            return None
        try:
            total = Decimal(str(unit)) * qty_i
        except InvalidOperation:
            return None
        basis = "unit×qty (assumed per piece)"
    try:
        amount = abs(Decimal(str(total)))
    except InvalidOperation:
        return None

    verb = "bought" if etype == "ShopSoldItem" else "sold"
    coins_str = f"{amount:.2f}" if verb == "bought" else f"-{amount:.2f}"
    owner = owner_ign or _name_of(_pick(p, ("owner", "shopOwner", "shop_owner")))
    item_name = str(item).replace("minecraft:", "").replace("_", " ").title()
    ts = _iso_ts(_pick(p, _TIME_KEYS))
    return {
        "seller": owner, "actor": actor or "?", "verb": verb,
        "item": item_name, "item_raw": item_name, "qty": qty_i,
        "coins": coins_str, "coins_str": coins_str,
        "sale_ts": ts, "sale_date": ts[:10],
        "_price_basis": basis, "_event_type": etype,
        "_event_id": frame.get("id") or (str(_pick(p, _ID_KEYS))
                                         if _pick(p, _ID_KEYS) is not None else None),
    }


def assign_occ(conn, market_id: str, row: dict) -> dict:
    """Mint `occ` from the persisted per-(market, content, day) counter."""
    import csn_sig
    ckey = csn_sig.content_key(row["seller"], row["actor"], row["verb"], row["qty"],
                               row["item_raw"], row["coins_str"], row["sale_date"])
    conn.execute("INSERT INTO emc_occ (market_id, ckey, n) VALUES (?, ?, 1) "
                 "ON CONFLICT(market_id, ckey) DO UPDATE SET n = n + 1",
                 (market_id, ckey))
    row["occ"] = conn.execute("SELECT n FROM emc_occ WHERE market_id=? AND ckey=?",
                              (market_id, ckey)).fetchone()[0]
    return row


def _already_seen(conn, market_id: str, event_id: Optional[str]) -> bool:
    if not event_id:
        return False
    cur = conn.execute("INSERT OR IGNORE INTO emc_seen (market_id, event_id) "
                       "VALUES (?, ?)", (market_id, event_id))
    return cur.rowcount == 0


# ── capture ─────────────────────────────────────────────────────────────────
def capture(market_id: str, frame: dict) -> None:
    """Append the raw frame to data/earthmc/<market>-<YYYY-MM-DD>.jsonl."""
    try:
        CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        rec = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **frame}
        with open(CAPTURE_DIR / f"{market_id}-{day}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as exc:
        log.warning("[earthmc] capture failed for %s: %s", market_id, exc)


# ── handling one frame ──────────────────────────────────────────────────────
def handle_frame(market_id: str, owner_ign: str, frame: dict) -> Optional[dict]:
    """Capture, parse, and (only when EARTHMC_INGEST=1) book one frame.
    Returns the parsed row, or None. Never raises."""
    capture(market_id, frame)
    try:
        row = parse_shop_event(frame, owner_ign)
    except Exception as exc:
        log.warning("[earthmc] %s: parse failed: %s", market_id, exc)
        return None
    if row is None:
        return None
    _mark(market_id, event=True)
    if not ingest_enabled():
        log.info("[earthmc shadow] %s: %s %s x%d %s for %s (%s) — not booked",
                 market_id, row["actor"], row["verb"], row["qty"], row["item"],
                 row["coins_str"], row["_price_basis"])
        return row
    try:
        import Restocker_db
        with Restocker_db.db() as conn:
            init_schema(conn)
            if _already_seen(conn, market_id, row["_event_id"]):
                log.info("[earthmc] %s: replayed event %s skipped",
                         market_id, row["_event_id"])
                return None
            assign_occ(conn, market_id, row)
        clean = {k: v for k, v in row.items() if not k.startswith("_")}
        new, _ = Restocker_db.add_csn_transactions_detailed(market_id, [clean])
        log.info("[earthmc] %s: %s %s x%d %s for %s — %s", market_id, row["actor"],
                 row["verb"], row["qty"], row["item"], row["coins_str"],
                 "booked" if new else "already held")
    except Exception as exc:
        log.warning("[earthmc] %s: ingest failed: %s", market_id, exc)
    return row


# ── the stream ──────────────────────────────────────────────────────────────
async def _sleep(stop: asyncio.Event, seconds: float) -> None:
    """Sleep, but wake immediately when `stop` is set."""
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        pass


async def stream_market(session, market_id: str, api_key: str, owner_ign: str,
                        stop: asyncio.Event) -> None:
    """Hold one /events stream for one key, reconnecting with backoff until `stop`."""
    import aiohttp
    url = f"{API_BASE}/events"
    params = {"listen": ",".join(SHOP_EVENTS)}
    backoff = 5
    last_id = None
    while not stop.is_set():
        headers = {"Authorization": f"Bearer {api_key}", "Accept": "text/event-stream"}
        if last_id:
            headers["Last-Event-ID"] = last_id
        try:
            async with session.get(url, params=params, headers=headers,
                                   timeout=aiohttp.ClientTimeout(total=None,
                                                                 sock_read=180)) as resp:
                if resp.status in (401, 403):
                    msg = f"HTTP {resp.status}: key rejected — re-register it"
                    log.warning("[earthmc] %s: %s (%s)", market_id, msg, mask_key(api_key))
                    _mark(market_id, error=msg)
                    return                      # a bad key does not fix itself
                if resp.status == 429:
                    wait = int(resp.headers.get("Retry-After", "60") or 60)
                    _mark(market_id, error="HTTP 429: rate limited")
                    await _sleep(stop, wait)
                    continue
                if resp.status != 200:
                    raise RuntimeError(f"HTTP {resp.status}")
                log.info("[earthmc] %s: stream open", market_id)
                backoff = 5
                parser = SSEParser()
                async for chunk in resp.content.iter_any():
                    if stop.is_set():
                        return
                    for frame in parser.feed(chunk.decode("utf-8", "replace")):
                        await asyncio.to_thread(handle_frame, market_id, owner_ign, frame)
                    last_id = parser.last_id or last_id
        except asyncio.TimeoutError:
            log.info("[earthmc] %s: stream idle, reconnecting", market_id)
        except Exception as exc:
            _mark(market_id, error=str(exc))
            log.warning("[earthmc] %s: stream dropped: %s — retry in %ss",
                        market_id, exc, backoff)
        if stop.is_set():
            return
        await _sleep(stop, backoff)
        backoff = min(backoff * 2, 300)
