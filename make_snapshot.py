"""Turn a real restocker.db into demo_snapshot.json with nobody in it.

    python make_snapshot.py path/to/COPY_of_restocker.db

Only the tables and columns listed here are copied. Player, shop and land names
and Discord IDs are replaced, free text is left out, and the script refuses to
write the file if any original name or ID is still in it.
"""
from __future__ import annotations

import json
import random
import re
import sqlite3
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent / "demo_snapshot.json"
DEMO_ID = "900000000000000001"
TEST_MARKETS = {"testmart"}
# Custom (renamed) items can carry a player's, shop's or community's name.
CUSTOM = re.compile(r"mardurak|greyhame|emporium|obidios|hora|ussviksye|mayri|warlord|future|thick skin|turtle ?master", re.I)
KEEP_MARKET = "vtech"  # the project owner's own shop keeps its name

FIRST = ["Amber", "Birch", "Cedar", "Dune", "Ember", "Fern", "Grove", "Hazel", "Iris", "Juniper",
         "Kestrel", "Larch", "Moss", "Nettle", "Onyx", "Pine", "Quill", "Rowan", "Sable", "Thistle"]
LAST = ["Fox", "Heron", "Otter", "Lynx", "Wren", "Badger", "Hare", "Raven", "Stag", "Vole"]
SHOPS = ["Copper Lantern", "North Quay Goods", "Bramble & Co", "Tidewater Tools", "Hollow Oak Traders",
         "Saltmarsh Supply", "Red Kiln Works", "Windmill Market", "Harbour Stall", "Greenstone Depot",
         "Ivy Gate Shop", "Lowfield Stores", "Sunken Bell Goods", "Cobble Lane", "Juniper Yard",
         "Ashford Counter", "Mill Race Trading", "Foxglove Mart", "Iron Wharf", "Meadow Exchange"]


def clean_item(name: str) -> str:
    """'Potion#1hN' and 'Diamond Axe - Efficiency V' -> the plain item. Anything odd -> 'Other'."""
    base = re.split(r"#| - ", str(name or ""))[0].strip()
    if CUSTOM.search(base):
        return "Custom item"
    return base if re.fullmatch(r"[A-Za-z][A-Za-z ]{1,29}", base) else "Other"


def reason_kind(text: str) -> str:
    low = str(text or "").lower()
    for word, label in (("order", "shop order"), ("share", "share trade"), ("stock", "share trade"),
                        ("divid", "dividend"), ("hive", "harvest pay"), ("harvest", "harvest pay"),
                        ("loan", "loan"), ("bond", "bond"), ("auction", "auction"), ("land", "land")):
        if word in low:
            return label
    return "adjustment"


class Names:
    """One stable made-up person per real id or in-game name."""

    def __init__(self, igns: dict[str, str], me: str):
        pool = [a + b for a in FIRST for b in LAST]
        random.SystemRandom().shuffle(pool)
        self.pool, self.people, self.alias = pool, {}, {k.lower(): v for k, v in igns.items()}
        self.me = me

    def _person(self, real) -> tuple[str, str]:
        key = str(real).strip().lower()
        key = str(self.alias.get(key, key)).lower()
        if key == self.me.lower():
            return DEMO_ID, "DemoOwner"
        if key not in self.people:
            n = len(self.people) + 2
            self.people[key] = (str(900000000000000000 + n), self.pool[n % len(self.pool)] + ("" if n < len(self.pool) else str(n)))
        return self.people[key]

    def uid(self, real):
        return None if real in (None, "") else self._person(real)[0]

    def name(self, real):
        return None if real in (None, "") else self._person(real)[1]


def build(source: Path) -> dict:
    conn = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row

    def rows(table: str, order: str = "") -> list[dict]:
        try:
            return [dict(r) for r in conn.execute(f"SELECT * FROM {table} {order}")]
        except sqlite3.OperationalError:
            return []

    markets = [m for m in rows("markets") if m["market_id"] not in TEST_MARKETS]
    owner = next((m["owner_id"] for m in markets if m["market_id"] == KEEP_MARKET and m["owner_id"]), "")
    igns = {r["ign"]: r["user_id"] for r in rows("ign_registry")}
    who = Names(igns, str(owner or "nobody"))

    shop_names = iter(SHOPS)
    mids, titles = {}, {}
    for m in markets:
        real = m["market_id"]
        if real == KEEP_MARKET:
            mids[real], titles[real] = KEEP_MARKET, "V Tech"
        else:
            title = next(shop_names)
            mids[real], titles[real] = re.sub(r"[^a-z]", "", title.lower()), title

    out: dict[str, list] = {}

    def add(table: str, source_rows: list, convert) -> None:
        got = [convert(r) for r in source_rows]
        out[table] = [g for g in got if g is not None]

    def shop(table: str, convert, order: str = "") -> None:
        add(table, rows(table, order), lambda r: convert(r, mids[r["market_id"]]) if r.get("market_id") in mids else None)

    def pick(r: dict, *cols: str) -> dict:
        return {c: r.get(c) for c in cols}

    add("markets", markets, lambda m: {"market_id": mids[m["market_id"]], "name": titles[m["market_id"]],
                                       "owner_id": who.uid(m["owner_id"]), "manager_ids": "[]",
                                       "active": m["active"], "created_at": m["created_at"]})
    add("balances", rows("balances"), lambda r: {"user_id": who.uid(r["user_id"]), **pick(r, "coins", "principal", "lp", "updated_at")})
    add("loyalty", rows("loyalty"), lambda r: {"user_id": who.uid(r["user_id"]), **pick(r, "points", "total_earned", "last_activity")})
    add("ign_registry", rows("ign_registry"), lambda r: {"ign": who.name(r["ign"]), "user_id": who.uid(r["user_id"])})
    shop("csn_transactions", lambda r, m: {"market_id": m, "actor": who.name(r["actor"]), "seller": who.name(r["seller"]),
                                           "item": clean_item(r["item"]), **pick(r, "verb", "qty", "coins", "sale_ts", "sale_day", "recorded_at")})
    shop("csn_history", lambda r, m: {"market_id": m, "label": r["month"], "source": "history",
                                      **pick(r, "month", "income", "spent", "net", "recorded_at")})
    shop("csn_history_items", lambda r, m: {"market_id": m, "item": clean_item(r["item"]),
                                            **pick(r, "month", "sold_qty", "bought_qty", "net_coins", "times_sold",
                                                   "times_bought", "income_coins", "expense_coins")})
    shop("market_stock", lambda r, m: {"market_id": m, "item": clean_item(r["item"]), "owner": who.name(r["owner"]),
                                       **pick(r, "stock", "capacity", "buy_price", "sell_price", "buy_qty", "sell_qty", "updated_at")})
    add("items", rows("items"), lambda r: {"name": clean_item(r["name"]), "market_id": mids.get(r["market_id"], KEEP_MARKET),
                                           **pick(r, "coin", "stock", "unit_type", "stackable", "stack_size", "barrel_slots")})
    add("orders", rows("orders"), lambda r: {"item": clean_item(r["item"]), "market_id": mids.get(r["market_id"], KEEP_MARKET),
                                             "shop": titles.get(r["market_id"], "V Tech"), "claimed_by": who.uid(r["claimed_by"]),
                                             **pick(r, "id", "requested", "produced", "status", "unit_type", "amount",
                                                    "stack_size", "coin_per_piece", "created_at", "updated_at")})
    add("order_claims", rows("order_claims"), lambda r: {"user_id": who.uid(r["user_id"]), "user_tag": who.name(r["user_id"]),
                                                         **pick(r, "order_id", "qty", "claimed_at")})
    shop("market_shares", lambda r, m: {"market_id": m, **pick(r, "active", "shares_outstanding", "pe_multiplier", "share_price",
                                                               "listed_at", "last_priced_at", "treasury_coins", "dividend_pct")})
    shop("stock_holdings", lambda r, m: {"market_id": m, "user_id": who.uid(r["user_id"]), **pick(r, "shares", "cost_basis", "updated_at")})
    shop("stock_price_log", lambda r, m: {"market_id": m, "reason": "history", **pick(r, "price", "logged_at")}, "ORDER BY id")
    shop("stock_trade_log", lambda r, m: {"market_id": m, "user_id": who.uid(r["user_id"]),
                                          **pick(r, "side", "shares", "price_per_share", "total_coins", "traded_at")}, "ORDER BY id")
    days: dict[str, dict] = {}
    for r in rows("market_index_log", "ORDER BY id"):
        days[str(r["ts"])[:10]] = pick(r, "ts", "total_mcap", "index_value", "markets")
    out["market_index_log"] = list(days.values())
    shop("hive_harvests", lambda r, m: {"market_id": m, "ign": who.name(r["ign"]), "user_id": who.uid(r["user_id"]),
                                        "item": clean_item(r["item"]),
                                        **pick(r, "qty", "unit_value", "recorded_at", "paid", "paid_at", "sale_ts", "wage_value")})
    shop("hive_ledger", lambda r, m: {"market_id": m, **pick(r, "month", "value", "harvester_pay", "owner_pay", "net", "updated_at")})
    add("investors", rows("investors"), lambda r: {"user_id": who.uid(r["user_id"]), "name": who.name(r["user_id"]),
                                                   **pick(r, "balance", "principal", "joined_at", "updated_at")})
    add("team_members", rows("team_members"), lambda r: {"worker_id": who.uid(r["worker_id"]), "manager_id": who.uid(r["manager_id"]),
                                                         "added_at": r["added_at"]})
    add("coin_ledger", rows("coin_ledger", "ORDER BY id"), lambda r: {"user_id": who.uid(r["user_id"]), "reason": reason_kind(r["reason"]),
                                                                      **pick(r, "delta", "balance_after", "created_at")})

    check(out, conn, markets, set(mids.values()) | {"V Tech"})
    conn.close()
    return out


def check(out: dict, conn, markets: list, allowed: set) -> None:
    """Every original name and ID must be gone. Raises, so nothing half-clean is written."""
    secret: set[str] = set()
    for table, col in (("ign_registry", "ign"), ("ign_registry", "user_id"), ("balances", "user_id"),
                       ("csn_transactions", "actor"), ("csn_transactions", "seller"), ("market_stock", "owner"),
                       ("order_claims", "user_tag"), ("order_claims", "user_id"), ("hive_harvests", "ign"),
                       ("hive_claims", "user_tag"), ("notes", "author_name"), ("investors", "name"),
                       ("web_orders", "discord_username"), ("futures_orders", "username"),
                       ("land_balances", "land"), ("markets", "owner_id")):
        try:
            secret |= {str(r[0]).strip() for r in conn.execute(f"SELECT DISTINCT {col} FROM {table}") if r[0]}
        except sqlite3.OperationalError:
            pass
    for m in markets:
        if m["market_id"] != KEEP_MARKET:
            secret |= {m["market_id"], m["name"]}
    strings = {str(v).lower() for table in out.values() for row in table for v in row.values() if isinstance(v, str)}
    words = set()
    for s in strings:
        words |= set(re.findall(r"[a-z0-9_]+", s))
    item_words = {w for t in out.values() for row in t for k in ("item", "name") if t is not out["investors"]
                  for w in re.findall(r"[a-z]+", str(row.get(k, "")).lower())}
    made_up = {s.lower() for s in FIRST + LAST + list(allowed) + SHOPS} | {"demoowner", "history", "other"}
    leaks = sorted(x for x in secret
                   if len(x) >= 3 and x.lower() not in made_up and x.lower() not in item_words
                   and (x.lower() in strings or x.lower() in words))
    if leaks:
        raise SystemExit(f"NOT written: {len(leaks)} original names or IDs are still in the data, e.g. {leaks[:5]}")
    print(f"checked {len(secret)} original names and IDs: none left")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    data = build(Path(sys.argv[1]).resolve())
    OUT.write_text(json.dumps(data, ensure_ascii=True, separators=(",", ":")), encoding="utf-8")
    print({k: len(v) for k, v in data.items()})
    print("item names:", sorted({r["item"] for r in data["csn_transactions"] + data["market_stock"]}
                                | {r["name"] for r in data["items"]}))
    print(OUT, OUT.stat().st_size // 1024, "KB")
