"""/sales/<market> page (market_sales_web.py): totals, items, stock, buyer privacy, empty state.

Run: python test_market_sales_web.py   (scratch DB, no server, no Discord)
"""
import os, sys, tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import Restocker_db as db
import market_sales_web as msw

db.DB_PATH = Path(tempfile.mkdtemp(prefix="sales_web_")) / "t.db"
db.init_db()
FAILED, PASSED = [], 0


def check(label, ok):
    global PASSED
    if ok:
        PASSED += 1; print(f"  ok   {label}")
    else:
        FAILED.append(label); print(f"  FAIL {label}")


NOW = datetime(2026, 11, 14, 15, 0, tzinfo=timezone.utc)
db.upsert_market("vtech", "V Tech Hives")
with db.db() as _c:
    check("migration renames V Tech Hives to V Tech once", db._rename_markets(_c) == 1 and db._rename_markets(_c) == 0)
check("display name is V Tech", db.get_markets()["vtech"]["name"] == "V Tech")
with db.db() as _c:
    _c.execute("UPDATE markets SET name='Owner Pick' WHERE market_id='vtech'")
    check("a name set later is never overwritten", db._rename_markets(_c) == 0)
    _c.execute("UPDATE markets SET name='V Tech' WHERE market_id='vtech'")
rows = [
    {"actor": "Kestrel_UL", "seller": "", "verb": "bought", "item": "Raw Copper", "qty": 64, "coins": 16.0,
     "sale_ts": "2026-11-05T17:02", "sale_date": "2026-11-05", "sale_uid": "a"},
    {"actor": "Mira", "seller": "", "verb": "bought", "item": "Oak Log", "qty": 32, "coins": 8.0,
     "sale_ts": "2026-11-06T09:41", "sale_date": "2026-11-06", "sale_uid": "b"},
    # a purchase BY the shop is not income and must not show
    {"actor": "Odo", "seller": "", "verb": "sold", "item": "Glass", "qty": 64, "coins": 99.0,
     "sale_ts": "2026-11-06T10:00", "sale_date": "2026-11-06", "sale_uid": "c"},
]
db.add_csn_transactions_detailed("vtech", rows)
db.upsert_market_stock("vtech", "Raw Copper", owner="Vaicos", stock=1210, sell_price=0.25, sell_qty=1)

data = msw.load(db, "vtech", now=NOW)
check("totals count only bought rows", (data["tot"]["n"], data["tot"]["pcs"], round(data["tot"]["inc"], 2)) == (2, 96, 24.0))
check("items by income", [i["item"] for i in data["items"]] == ["Raw Copper", "Oak Log"])
public = msw.render("V Tech", data, is_owner=False)
owner = msw.render("V Tech", data, is_owner=True)
check("title names the market", "<h1>V Tech</h1>" in public)
check("income total shown exactly, plain like the server", "24.00" in public and "₵" not in public)
check("per-piece price labelled", "0.25 / piece" in public)
check("stock row shown", "1,210" in public)
check("public page hides buyer names", "Kestrel_UL" not in public and "Mira" not in public)
check("owner page shows buyer names", "Kestrel_UL" in owner and "<h2>By buyer</h2>" in owner)
check("shop's own purchase never shown", "Glass" not in owner)
check("day labels under the bars, a gap day included", "<div class='slabel'>5 Nov</div>" in public and "<div class='slabel'>6</div>" in public)
check("no 'United Lands' anywhere", "united" not in (public + owner).lower())
empty = msw.render("V Tech", msw.load(db, "nobody", now=NOW), is_owner=True)
check("empty market: one quiet line, no tables", "No sales in the last 30 days." in empty and "<table" not in empty)

print(f"\n{PASSED} passed, {len(FAILED)} failed" + (": " + ", ".join(FAILED) if FAILED else ""))
sys.exit(1 if FAILED else 0)
