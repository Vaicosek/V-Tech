"""Data for the public demo.

demo_snapshot.json is the system's real history with every person, shop and ID
replaced (see make_snapshot.py). Banking, bonds, auctions and the vote have no
history to use, so seed() makes those up.

seed() empties the tables it fills and writes them again. Each table's dates are
moved so its newest row is "now", so the "last 30 days" pages never run dry.
"""
from __future__ import annotations

import json
import random
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import Restocker_db as db
from demo_mode import DEMO_USER

ME = DEMO_USER["user_id"]
ROOT = Path(__file__).resolve().parent
SNAPSHOT = ROOT / "demo_snapshot.json"
DATE = re.compile(r"^(\d{4}-\d\d-\d\d)([T ].*)?$")
MONTH = re.compile(r"^(\d{4})-(\d\d)$")

INVENTED = ["bank_ledger", "bank_loans", "bank_bonds", "bank_savings", "bank_accounts",
            "vote_casts", "vote_proposals", "bond_holdings", "bonds", "land_bids", "land_listings"]


def _ensure_tables(c) -> None:
    """Tables the bot creates only when the matching feature is first used."""
    c.execute("CREATE TABLE IF NOT EXISTS share_gifts (key TEXT PRIMARY KEY, market_id TEXT, "
              "from_user TEXT, to_user TEXT, shares REAL, basis REAL, value_coins REAL, "
              "note TEXT, created_at TEXT)")


def _moved(rows: list[dict], now: datetime) -> list[dict]:
    """The same rows with dates and months shifted so the newest one is today / last month."""
    # Sales are anchored on the day of the sale: they were imported (recorded_at) much later.
    anchor = ("sale_day",) if any(row.get("sale_day") for row in rows) else None
    values = [v for row in rows for k, v in row.items() if isinstance(v, str) and (not anchor or k in anchor)]
    days =[m.group(1) for v in values if (m := DATE.match(v))]
    months = [v for v in values if MONTH.match(v)]
    by_days = (now.date() - datetime.strptime(max(days), "%Y-%m-%d").date()) if days else timedelta(0)
    by_months = 0
    if months:
        year, month = map(int, max(months).split("-"))
        by_months = (now.year * 12 + now.month - 2) - (year * 12 + month - 1)

    def move(value):
        if not isinstance(value, str):
            return value
        if m := DATE.match(value):
            day = datetime.strptime(m.group(1), "%Y-%m-%d") + by_days
            return min(day, datetime(now.year, now.month, now.day)).strftime("%Y-%m-%d") + (m.group(2) or "")
        if m := MONTH.match(value):
            total = int(m.group(1)) * 12 + int(m.group(2)) - 1 + by_months
            return f"{total // 12}-{total % 12 + 1:02d}"
        return value

    return [{k: move(v) for k, v in row.items()} for row in rows]


def _load_history(c, now: datetime) -> None:
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    present = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table in reversed(list(snapshot)):
        if table in present:
            c.execute(f"DELETE FROM {table}")
    for table, rows in snapshot.items():  # in file order: parents before children
        known = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        for row in _moved(rows, now):
            cols = [k for k, v in row.items() if k in known and v is not None]
            if cols:
                c.execute(f"INSERT OR IGNORE INTO {table} ({','.join(cols)}) "
                          f"VALUES ({','.join('?' * len(cols))})", [row[k] for k in cols])
    # The visitor owns V Tech and the shop with the most sales, so owner pages have something to show.
    c.execute("UPDATE markets SET owner_id=? WHERE market_id='vtech' OR market_id="
              "(SELECT market_id FROM csn_transactions GROUP BY market_id ORDER BY COUNT(*) DESC LIMIT 1)", (ME,))


def seed(now: datetime | None = None, rng_seed: int = 7) -> None:
    rng = random.Random(rng_seed)
    now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    ago = lambda **kw: now - timedelta(**kw)
    when = lambda t: t.strftime("%Y-%m-%d %H:%M:%S")

    sys.path.append(str(ROOT / "bank"))
    import bank_db
    bank_db.init_db()  # same file as the rest: it follows Restocker_db.DB_PATH

    with db.db() as c:
        def put(table: str, **row):
            c.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                      list(row.values()))

        _ensure_tables(c)
        for table in INVENTED:
            c.execute(f"DELETE FROM {table}")
        _load_history(c, now)

        people = [(ME, "DemoOwner")] + [
            (r[0], r[1]) for r in c.execute(
                "SELECT user_id, ign FROM ign_registry WHERE user_id<>? GROUP BY user_id LIMIT 9", (ME,))]

        for uid, name in people[:6]:
            put("bank_accounts", user_id=uid, name=name, created_at=ago(days=120).isoformat())
            put("bank_savings", user_id=uid, balance=rng.randrange(1000, 40_000, 100),
                last_accrued=now.isoformat())
        put("bank_loans", user_id=ME, principal=5000, balance=3200, apr=0.12, status="active",
            issued_at=ago(days=30).isoformat(), due_at=(now + timedelta(days=30)).isoformat())
        put("bank_bonds", user_id=ME, principal=2000, apr=0.08, term_days=90, payout=2039,
            issued_at=ago(days=20).isoformat(), matures_at=(now + timedelta(days=70)).isoformat())
        for n, kind in enumerate(["loan_repay", "withdraw", "interest_savings", "transfer_in", "deposit"]):
            put("bank_ledger", user_id=ME, kind=kind, amount=rng.randrange(50, 2000, 10),
                ts=ago(days=(5 - n) * 3).isoformat())

        put("bonds", id=1, market_id="vtech", name="V Tech 6-month note", face_total=20_000, unit_price=100,
            units_total=200, units_sold=80, coupon_pct=2.5, term_months=6,
            issued_at=when(ago(days=40)), matures_at=when(now + timedelta(days=140)))
        put("bond_holdings", bond_id=1, user_id=ME, units=10, invested=1000, name="DemoOwner")

        put("vote_proposals", id=1, market_id="vtech", question="Open a second warehouse next month?",
            options=json.dumps(["Yes", "No", "Later"]), created_by=ME,
            created_at=when(ago(days=2)), closes_at=when(now + timedelta(days=5)))
        for i, (uid, name) in enumerate(people[1:5]):
            put("vote_casts", proposal_id=1, user_id=uid, choice_idx=i % 3,
                weight=rng.randrange(10, 90), name=name)

        for n, (title, category, reserve, kind) in enumerate([
                ("Lakeside plot, 4 chunks", "Land Claims", 4200, "land"),
                ("Enchanted pickaxe", "Tools", 650, "item"),
                ("Market stall by the harbour", "Land Claims", 1800, "land"),
                ("Set of rare banners", "Decoration", 300, "item")], start=1):
            put("land_listings", id=n, seller_id=people[n][0], kind=kind, title=title, category=category,
                chunks=4 if kind == "land" else 0, description="Made-up listing for the demo.",
                mode="auction", reserve=reserve, current_bid=reserve + 150, current_bidder=people[n + 4][0],
                ends_at=when(now + timedelta(days=n + 1)), created_at=when(ago(days=3)))
