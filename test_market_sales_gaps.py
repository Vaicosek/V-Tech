"""V Tech site gaps (docs/vtech-site-gaps.md): mobile tables, item page with price per day, search, sold out.

Run: python test_market_sales_gaps.py   (scratch DB, no server, no Discord)
"""
import os, re, sys, tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import Restocker_db as db
import market_sales_web as msw

db.DB_PATH = Path(tempfile.mkdtemp(prefix="sales_gaps_")) / "t.db"
db.init_db()
FAILED, PASSED = [], 0


def check(label, ok):
    global PASSED
    if ok:
        PASSED += 1; print(f"  ok   {label}")
    else:
        FAILED.append(label); print(f"  FAIL {label}")


NOW = datetime(2026, 11, 14, 15, 0, tzinfo=timezone.utc)
db.upsert_market("vtech", "V Tech")


def sale(uid, day, item, qty, coins, who="Mira"):
    return {"actor": who, "seller": "", "verb": "bought", "item": item, "qty": qty, "coins": coins,
            "sale_ts": f"{day}T10:00", "sale_date": day, "sale_uid": uid}


db.add_csn_transactions_detailed("vtech", [
    sale("a", "2026-11-05", "Iron Ingot", 16, 24.0), sale("b", "2026-11-05", "Iron Ingot", 16, 32.0),
    sale("c", "2026-11-07", "Iron Ingot", 10, 20.0), sale("d", "2026-11-06", "Oak Log", 32, 8.0),
    sale("e", "2026-11-06", "Redstone Dust", 32, 9.6)])
db.upsert_market_stock("vtech", "Iron Ingot", owner="V", stock=96, sell_price=1.5, sell_qty=1)
db.upsert_market_stock("vtech", "Redstone Dust", owner="V", stock=0, sell_price=0.3, sell_qty=1)
db.upsert_market_stock("vtech", "Diamond", owner="V", stock=5, sell_price=9.0, sell_qty=1)   # never sold

data = msw.load(db, "vtech", now=NOW)
page = msw.render("V Tech", data, is_owner=False)

# 1 mobile: every table scrolls inside its own box, so the page itself never grows sideways
tables = len(re.findall(r"<table", page))
check("tables exist", tables >= 2)
check("each table sits in a scroll box", len(re.findall(r"<div class='tbl'><table", page)) == tables)
check("scroll box css", ".sales .tbl{overflow-x:auto" in msw.CSS)

# 2 find an item: names link to the item page, a search box filters
check("item names link to their page", "<a href='?item=Iron+Ingot'>Iron Ingot</a>" in page)
check("search box is a GET form", "<form method='get'" in page and "name='q'" in page)
filtered = msw.render("V Tech", msw.load(db, "vtech", now=NOW, query="iron"), is_owner=False)
check("search keeps matching items only", "Iron Ingot" in filtered and "Oak Log" not in filtered
      and "Redstone Dust" not in filtered)
check("search shows what it filtered by", "iron" in filtered.lower() and "Clear" in filtered)
none = msw.render("V Tech", msw.load(db, "vtech", now=NOW, query="zzz"), is_owner=False)
check("search with no match says so", "Nothing matches" in none)
check("search text is escaped", "<script>" not in msw.render(
    "V Tech", msw.load(db, "vtech", now=NOW, query="<script>"), is_owner=False))

# 3 price per day on the item page
item = msw.load_item(db, "vtech", "Iron Ingot", now=NOW)
check("price per day = coins / pieces that day", [(str(d["day"])[:10], round(d["price"], 3)) for d in item["daily"]]
      == [("2026-11-05", 1.75), ("2026-11-07", 2.0)])
ipage = msw.render_item("V Tech", item, is_owner=False)
check("item page title", "<h1>Iron Ingot</h1>" in ipage and "V Tech" in ipage)
check("item page lists price per day", "Thu 05 Nov" in ipage and "1.75 / piece" in ipage and "2.00 / piece" in ipage)
check("item page shows the shelf price and stock", "1.50 / piece" in ipage and "1.500" not in ipage and "96" in ipage)
check("item page links back", "href='/sales/vtech'" in ipage)
check("unknown item: quiet line", "No sales of Nothing" in msw.render_item(
    "V Tech", msw.load_item(db, "vtech", "Nothing", now=NOW), is_owner=False))

# 4 stock next to sales, sold out spelled out, items that never sold still listed in Stock
check("zero stock reads Sold out", "Sold out" in page)
check("an item that never sold is in Stock", "Diamond" in page)
check("item page: sold out", "Sold out" in msw.render_item(
    "V Tech", msw.load_item(db, "vtech", "Redstone Dust", now=NOW), is_owner=False))

check("price: 2 decimals, a third digit only when there is one", [msw._price(x) for x in (1.5, 0.25, 0.1875, 2, 0.047)]
      == ["1.50", "0.25", "0.188", "2.00", "0.047"])

# 5/6 who sells what, from the plugin's public shop list (owner names, city, prices, stock, where)
SHOPS = [dict(shop="world:10:64:10", owner_name="Mira", city="Nova", item="iron_ingot", qty=16, buy=24.0, sell=None,
              stock=96, unlimited=False, server="cities", time_ms=NOW.timestamp() * 1000),
         dict(shop="world:-5:70:3", owner_name="SERVER", city=None, item="iron_ingot", qty=1, buy=1.5, sell=0.5,
              stock=None, unlimited=True, server="cities", time_ms=NOW.timestamp() * 1000),
         dict(shop="world:1:2:3", owner_name="Odo", city=None, item="oak_log", qty=64, buy=None, sell=2.0,
              stock=10, unlimited=False, server="cities", time_ms=NOW.timestamp() * 1000)]
sp = msw.render("V Tech", msw.load(db, "vtech", now=NOW, shops=SHOPS), is_owner=False)
check("main page has a 'Who sells what' section with a count per item",
      "<h2>Who sells what</h2>" in sp and "<a href='?item=iron_ingot'>Iron Ingot</a>" in sp)
check("no shop list: no such section", "Who sells what" not in page)
si = msw.render_item("V Tech", msw.load_item(db, "vtech", "Iron Ingot", now=NOW, shops=SHOPS), is_owner=False)
check("item page: shops that sell it, owners by name", "<h2>Who sells it</h2>" in si and "Mira" in si and "Nova" in si)
check("item page: the shop's own price, 16 pieces for 24.00, and where", "24.00" in si and "16" in si
      and "world 10 64 10" in si)
sec = si[si.index("<h2>Who sells it</h2>"):si.index("<h2>Buys from you</h2>")]
check("every row shows the per-piece price, the bundle small after it", sec.count("1.50 / piece") == 2
      and "<small>24.00 for 16</small>" in sec and "<small>" not in sec.split("Server shop")[1].split("</tr>")[0])
cheap = msw.render_item("V Tech", msw.load_item(db, "vtech", "Iron Ingot", now=NOW, shops=SHOPS + [dict(
    SHOPS[0], owner_name="Cheapo", buy=8.0, qty=16, shop="world:7:7:7")]), is_owner=False)
check("cheapest per piece first", cheap.index("Cheapo") < cheap.index("Mira"))
check("item page: server shop labelled unlimited", "Server shop" in si and "Unlimited" in si)
check("item page: another item's shop is not listed", "Odo" not in si)
check("item page: shops buying from players listed apart", "Buys from you" in si or "Buys" in si)
check("shop list text is escaped", "<script>" not in msw.render_item(
    "V Tech", msw.load_item(db, "vtech", "Iron Ingot", now=NOW, shops=[dict(SHOPS[0], owner_name="<script>")]),
    is_owner=False))
check("an item sold only in the shop list still has a page", "Odo" in msw.render_item(
    "V Tech", msw.load_item(db, "vtech", "Oak Log", now=NOW, shops=SHOPS), is_owner=False))

nosales = msw.render("V Tech", msw.load(db, "nobody", now=NOW, shops=SHOPS), is_owner=False)
check("a market with shops but no sales still lists who sells what", "Who sells what" in nosales
      and "No sales in the last 30 days" in nosales)
check("an item named as in the shop list gets a proper title", "<h1>Diamond</h1>" in msw.render_item(
    "V Tech", msw.load_item(db, "vtech", "diamond", now=NOW, shops=[]), is_owner=False))

# columns that are empty on every row disappear; partial stock keeps the column plus one explaining line
bare = [dict(SHOPS[1], shop="world:1:1:1", owner_name="A", unlimited=False, city=None, stock=None, sell=None),
        dict(SHOPS[1], shop="world:2:2:2", owner_name="B", unlimited=False, city=None, stock=None, sell=None)]
nb = msw.render_item("V Tech", msw.load_item(db, "vtech", "Iron Ingot", now=NOW, shops=bare), is_owner=False)
check("no city and no stock anywhere: both columns dropped", "<th>City</th>" not in nb and "<th class='n'>In stock</th>" not in nb)
check("no stock anywhere: no explaining line", "Stock shows once" not in nb)
mixed = [dict(bare[0], stock=40), bare[1]]
mx = msw.render_item("V Tech", msw.load_item(db, "vtech", "Iron Ingot", now=NOW, shops=mixed), is_owner=False)
check("some stock known: column stays and one line explains the blanks",
      "<th class='n'>In stock</th>" in mx and mx.count("Stock shows once the shop&#x27;s area has been loaded") == 1
      or mx.count("Stock shows once the shop's area has been loaded") == 1)
check("city column stays when any row has a city", "<th>City</th>" in si)
check("the explaining line is not shown when every stock is known", "Stock shows once" not in msw.render_item(
    "V Tech", msw.load_item(db, "vtech", "Iron Ingot", now=NOW, shops=[dict(bare[0], stock=3)]), is_owner=False))

# 8 chart numbers readable without hover: a scale line and a day table behind "Show the numbers"
check("chart says what the tallest bar is", "Tallest bar" in page and "Thu 05 Nov" in page.split("Tallest bar")[1][:80])
check("day numbers are in a table anyone can open", "<details class='daynums'><summary>Show the numbers</summary>" in page
      and "<th>Day</th><th class='n'>Pieces</th><th class='n'>Income</th>" in page)

# 7 range chips: 7 / 30 / 90 days, the current one marked; the old default stays 30
check("range chips link to 7 and 90 days", "href='?days=7'" in page and "href='?days=90'" in page)
check("30 days is the marked chip by default", "<a href='?days=30' aria-current='true'>30 days</a>" in page)
wide = msw.render("V Tech", msw.load(db, "vtech", days=90, now=NOW), is_owner=False)
check("90 days: heading says 90", "Income, last 90 days" in wide and "<a href='?days=90' aria-current='true'>" in wide)
check("range keeps the search", "name='days' value='90'" in wide)
check("days outside 7/30/90 fall back to 30", msw.clean_days("9999") == 30 and msw.clean_days("7") == 7
      and msw.clean_days(None) == 30 and msw.clean_days("x") == 30)
check("item page honours the range", "last 7 days" in msw.render_item(
    "V Tech", msw.load_item(db, "vtech", "Nothing", days=7, now=NOW), is_owner=False))

print(f"\n{PASSED} passed, {len(FAILED)} failed" + (": " + ", ".join(FAILED) if FAILED else ""))
sys.exit(1 if FAILED else 0)
