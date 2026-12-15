"""/sales/<market>: one market's shop sales, read from the per-sale CSN ledger (csn_transactions).

Built for V Tech's QuickShop history (the ULS mod's uls_quickshop_*.csv, ingested like any CSN export),
but works for any market. Served inside the hub shell through Restocker_web._legacy_page, styled
by the reskin (ledger-v2 tokens). Shop owner and buyer names are shown to the market's owner only, like
/report, EXCEPT while SITE_SECTIONS hides sign-in: nobody can sign in then, and John asked to see them.

Prices: QuickShop's "Amount" is booked as the sale price (amount_coins). Whether Amount or Total is
the real price is not settled until John's first real history page is checked (see the mod README).
"""
from __future__ import annotations

import html
import re
from urllib.parse import quote_plus
from datetime import datetime, timedelta, timezone

DAYS = 30


def _e(x) -> str:
    return html.escape(str(x if x is not None else ""))


def _money(x: float) -> str:
    return f"{float(x or 0):,.2f}"   # plain, as the server shows it ("Total 0.05")


_STORE = re.compile(r"^Shop in world '[^']*' at x: (-?\d+), y: (-?\d+), z: (-?\d+)$")


def _owner(row) -> str:
    """Who owns the shop: the CSV's seller, else its store line (QuickShop names a shop by where it is)."""
    seller = str(row.get("seller") or "").strip()
    if seller:
        return seller
    store = str(row.get("store") or row.get("shop") or "").strip()
    m = _STORE.match(store)
    return f"Shop at {m.group(1)}, {m.group(2)}, {m.group(3)}" if m else (store or "unknown")


def _names_visible(is_owner: bool) -> bool:
    import site_sections
    return bool(is_owner) or site_sections.nav_key_hidden("signin")


def _when(ts: str) -> str:
    try:
        d = datetime.fromisoformat(str(ts)[:16])
        return d.strftime("%a %d %b %H:%M")
    except Exception:
        return _e(ts)


def _day(day: str) -> str:
    try:
        return datetime.strptime(str(day)[:10], "%Y-%m-%d").strftime("%a %d %b")
    except Exception:
        return _e(day)


def _price(x) -> str:
    """Two decimals like all money here; a third only when the price really has one (0.1875 -> 0.188)."""
    x = float(x or 0)
    return f"{x:,.2f}" if round(x, 2) == round(x, 3) else f"{x:,.3f}"


RANGES = (7, 30, 90)


def clean_days(raw) -> int:
    try:
        d = int(raw)
    except (TypeError, ValueError):
        return DAYS
    return d if d in RANGES else DAYS


def _chips(days: int) -> str:
    return "<p class='chips'>" + " ".join(
        f"<a href='?days={d}'" + (" aria-current='true'" if d == days else "") + f">{d} days</a>" for d in RANGES) + "</p>"


def _link(item, label=None) -> str:
    return f"<a href='?item={quote_plus(str(item))}'>{_e(label if label is not None else item)}</a>"


def _title(material) -> str:
    return str(material).replace("_", " ").title()


def _where(shop) -> str:
    return _e(str(shop).replace(":", " "))


def _per_piece(price, qty) -> str:
    """Per-piece price first so rows compare; the bundle (24.00 for 16) is the smaller second part."""
    one = f"{_price(float(price) / max(1, int(qty)))} / piece"
    return one if int(qty) == 1 else f"{one}<br><small>{_money(price)} for {int(qty):,}</small>"


def _item_shops(item: dict) -> str:
    """Who sells / buys this item, from the plugin's public shop list."""
    mine = item.get("shops") or []
    if not mine:
        return ""

    def who(s):
        return "Server shop" if s.get("unlimited") else _e(s["owner_name"])
    out = []
    selling = sorted((s for s in mine if s.get("buy") is not None), key=lambda s: s["buy"] / max(1, s["qty"]))
    buying = [s for s in mine if s.get("sell") is not None]
    has_city = any(s.get("city") for s in mine)
    city_h, city_c = ("<th>City</th>", lambda s: f"<td>{_e(s.get('city') or '')}</td>") if has_city else ("", lambda s: "")
    if selling:
        known = [s for s in selling if s.get("unlimited") or s.get("stock") is not None]
        stock_h = "<th class='n'>In stock</th>" if known else ""

        def stock_c(s):
            if not known:
                return ""
            if s.get("unlimited"):
                return "<td class='n'>Unlimited</td>"
            return "<td class='n'>" + ("" if s.get("stock") is None else _stock_cell(s["stock"])) + "</td>"
        rows = "".join(
            f"<tr><td>{who(s)}</td>{city_c(s)}<td class='n'>{_per_piece(s['buy'], s['qty'])}</td>"
            f"{stock_c(s)}<td>{_where(s['shop'])}</td></tr>" for s in selling)
        note = ("<p class='quiet'>Stock shows once the shop&#x27;s area has been loaded.</p>"
                if known and len(known) < len(selling) else "")
        out.append(f"<h2>Who sells it</h2><table><thead><tr><th>Shop</th>{city_h}<th class='n'>Price</th>"
                   f"{stock_h}<th>Where</th></tr></thead><tbody>{rows}</tbody></table>{note}")
    if buying:
        rows = "".join(
            f"<tr><td>{who(s)}</td>{city_c(s)}<td class='n'>{_per_piece(s['sell'], s['qty'])}</td>"
            f"<td>{_where(s['shop'])}</td></tr>" for s in buying)
        out.append(f"<h2>Buys from you</h2><table><thead><tr><th>Shop</th>{city_h}<th class='n'>Pays you</th>"
                   f"<th>Where</th></tr></thead><tbody>{rows}</tbody></table>")
    return "".join(out)


def _who_sells(data: dict) -> str:
    """One row per item the shops carry: how many shops, and the cheapest price per piece."""
    by = {}
    for s in data.get("shops") or []:
        by.setdefault(s["item"], []).append(s)
    if not by:
        return ""
    rows = []
    for material, group in sorted(by.items(), key=lambda kv: _title(kv[0])):
        sell = [x["buy"] / max(1, x["qty"]) for x in group if x.get("buy") is not None]
        rows.append(f"<tr><td>{_link(material, _title(material))}</td><td class='n'>{len(group):,}</td>"
                    f"<td class='n'>{(_price(min(sell)) + ' / piece') if sell else ''}</td></tr>")
    return ("<h2>Who sells what</h2><table><thead><tr><th>Item</th><th class='n'>Shops</th>"
            f"<th class='n'>From</th></tr></thead><tbody>{''.join(rows)}</tbody></table>")


def fetch_shops(market_id: str) -> list:
    """The plugin's shop list: this process's table first, else the server bot's public read endpoint."""
    import json
    import os
    import urllib.request
    try:
        import cities_feed
        rows = cities_feed.get_shoplist(market_id)
        if rows:
            return rows
    except Exception:
        pass
    port = os.environ.get("MCBOT_PORT") or os.environ.get("WEB_PORT") or "9401"
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/cities/shoplist?market={quote_plus(market_id)}",
                                    timeout=2) as r:
            return list(json.loads(r.read()).get("shops") or [])
    except Exception:
        return []


def load(db, market_id: str, days: int = DAYS, now: datetime | None = None, query: str = "", shops=None) -> dict:
    """Everything the page shows, from csn_transactions + market_stock. Income rows are verb='bought'."""
    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(days=days)).strftime("%Y-%m-%d")
    q = "FROM csn_transactions WHERE market_id=? AND verb='bought' AND sale_day>=?"
    a = (str(market_id), since)
    with db.db() as conn:
        tot = conn.execute(f"SELECT COUNT(*) n, COALESCE(SUM(qty),0) pcs, COALESCE(SUM(coins),0) inc, "
                           f"COUNT(DISTINCT lower(actor)) buyers, MIN(sale_ts) first, MAX(sale_ts) last {q}", a).fetchone()
        daily = conn.execute(f"SELECT sale_day day, SUM(coins) inc, SUM(qty) pcs, COUNT(*) n {q} "
                             f"GROUP BY sale_day ORDER BY sale_day", a).fetchall()
        items = conn.execute(f"SELECT item, SUM(qty) pcs, COUNT(*) n, SUM(coins) inc {q} "
                             f"GROUP BY item ORDER BY inc DESC, item", a).fetchall()
        buyers = conn.execute(f"SELECT actor, SUM(qty) pcs, COUNT(*) n, SUM(coins) inc {q} "
                              f"GROUP BY lower(actor) ORDER BY inc DESC, actor LIMIT 15", a).fetchall()
        owners = conn.execute(f"SELECT COALESCE(NULLIF(seller,''), shop) shop, MAX(seller) seller, "
                              f"SUM(qty) pcs, COUNT(*) n, SUM(coins) inc {q} "
                              f"GROUP BY COALESCE(NULLIF(seller,''), shop) ORDER BY inc DESC LIMIT 15", a).fetchall()
        like = "%" + query.lower().replace("%", "").replace("_", "") + "%" if query else "%"
        recent = conn.execute(f"SELECT sale_ts, actor, seller, shop, item, qty, coins {q} AND lower(item) LIKE ? "
                              f"ORDER BY sale_ts DESC, id DESC LIMIT 25", a + (like,)).fetchall()
    stock = db.get_market_stock(market_id) or {}
    if query:
        items = [r for r in items if query.lower() in str(r["item"]).lower()]
        stock = {k: v for k, v in stock.items() if query.lower() in str(v.get("item") or k).lower()}
    test = db.get_csn_test_rows(market_id, 10) if hasattr(db, "get_csn_test_rows") else []
    if query:
        shops = [x for x in shops or [] if query.lower() in _title(x["item"]).lower()]
    return {"since": since, "days": days, "query": query, "shops": list(shops or []), "tot": dict(tot), "daily": [dict(r) for r in daily],
            "items": [dict(r) for r in items], "buyers": [dict(r) for r in buyers],
            "owners": [dict(r) for r in owners],
            "recent": [dict(r) for r in recent], "stock": list(stock.values()), "test": test}


def load_item(db, market_id: str, item: str, days: int = DAYS, now: datetime | None = None, shops=None) -> dict:
    """One item: price per day (coins / pieces sold that day), its sales, and its shelf row."""
    now = now or datetime.now(timezone.utc)
    if "_" in item or item == item.lower():   # the shop list names materials (iron_ingot); sales name them Iron Ingot
        item = _title(item)
    since = (now - timedelta(days=days)).strftime("%Y-%m-%d")
    with db.db() as conn:
        daily = conn.execute("SELECT sale_day day, SUM(coins) inc, SUM(qty) pcs, COUNT(*) n FROM csn_transactions "
                             "WHERE market_id=? AND verb='bought' AND sale_day>=? AND lower(item)=lower(?) "
                             "GROUP BY sale_day ORDER BY sale_day", (str(market_id), since, item)).fetchall()
    rows = []
    for r in daily:
        d = dict(r)
        d["price"] = float(d["inc"] or 0) / max(1, int(d["pcs"] or 0))
        rows.append(d)
    shelf = next((v for k, v in (db.get_market_stock(market_id) or {}).items()
                  if str(v.get("item") or k).lower() == item.lower()), None)
    mine = [x for x in shops or [] if _title(x["item"]).lower() == item.lower()]
    return {"item": item, "days": days, "daily": rows, "shelf": shelf, "market": str(market_id), "shops": mine,
            "pcs": sum(int(d["pcs"] or 0) for d in rows), "inc": sum(float(d["inc"] or 0) for d in rows)}


def _stock_cell(n) -> str:
    n = int(n or 0)
    return "<span class='out'>Sold out</span>" if n <= 0 else f"{n:,}"


def render_item(name: str, item: dict, is_owner: bool) -> str:
    out = [f"<div class='sales'><p><a href='/sales/{_e(item.get('market') or 'vtech')}'>&larr; All of {_e(name)}</a></p>"
           f"<h1>{_e(item['item'])}</h1>"]
    shelf = item["shelf"]
    if shelf:
        price = f"{_price(shelf['sell_price'])} / piece" if shelf.get("sell_price") is not None else "no price"
        out.append(f"<dl><dt>Price now</dt><dd>{price}</dd><dt>In stock</dt><dd>{_stock_cell(shelf.get('stock'))}</dd>"
                   f"<dt>Counted</dt><dd>{_day(shelf.get('updated_at'))}</dd></dl>")
    out.append(_item_shops(item))
    if not item["daily"]:
        out.append(f"<p class='quiet'>No sales of {_e(item['item'])} in the last {item['days']} days.</p></div>")
        return _doc(name, "".join(out))
    rows = "".join(f"<tr><td>{_day(d['day'])}</td><td class='n'>{int(d['pcs']):,}</td><td class='n'>{d['n']:,}</td>"
                   f"<td class='n'>{_money(d['inc'])}</td><td class='n'>{_price(d['price'])} / piece</td></tr>"
                   for d in item["daily"])
    out.append(f"<h2>Price by day</h2><table><thead><tr><th>Day</th><th class='n'>Pieces</th><th class='n'>Sales</th>"
               f"<th class='n'>Income</th><th class='n'>Price</th></tr></thead><tbody>{rows}</tbody></table></div>")
    return _doc(name, "".join(out))


def _test_section(data: dict, is_owner: bool) -> str:
    """TEST imports (uls_quickshop_TEST_*.csv) listed apart; they are in no total on this page."""
    rows = data.get("test") or []
    if not rows:
        return ""
    names = _names_visible(is_owner)
    who_h = "<th>Shop owner</th><th>Buyer</th>" if names else ""
    body = "".join(
        f"<tr><td>{_when(r.get('sale_ts'))}</td>"
        + (f"<td>{_e(_owner(r))}</td><td>{_e(r.get('actor'))}</td>" if names else "")
        + f"<td>{_side(r.get('verb'))}</td><td>{_e(r.get('item'))}</td><td class='n'>{int(r.get('qty') or 0):,}</td>"
          f"<td class='n'>{_money(r.get('coins'))}</td></tr>" for r in rows)
    return ("<h2>Test imports</h2><p class='quiet'>Not counted in any total above.</p>"
            f"<table><thead><tr><th>When</th>{who_h}<th>Side</th><th>Item</th><th class='n'>Pieces</th>"
            f"<th class='n'>Paid</th></tr></thead><tbody>{body}</tbody></table>")


def _side(verb) -> str:
    """The mod's verb is the PLAYER's: bought = the shop sold to them, sold = the shop bought from them."""
    v = str(verb or "").lower()
    return {"bought": "Sold to player", "sold": "Bought from player"}.get(v, _e(v or "unknown"))


CSS = """
.sales{max-width:980px;margin:0 auto;padding:8px 16px 40px}
.sales h1{font-size:28px;font-weight:normal;margin:0 0 18px}
.sales h2{font-size:21px;font-weight:normal;margin:30px 0 8px}
.sales dl{display:grid;grid-template-columns:1fr auto;max-width:460px;margin:0}
.sales dt,.sales dd{margin:0;padding:6px 0;border-bottom:1px solid var(--line)}
.sales dd{text-align:right;font-variant-numeric:tabular-nums}
.sales dt.total,.sales dd.total{border-bottom:0;border-top:2px solid var(--line);padding-top:8px}
.sales table{width:100%;border-collapse:collapse}
.sales th{text-align:left;color:var(--muted);font-weight:normal;padding:6px 10px 6px 0;border-bottom:1px solid var(--line)}
.sales td{padding:7px 10px 7px 0;border-bottom:1px solid var(--line)}
.sales .n{text-align:right;font-variant-numeric:tabular-nums}
.sales td.n+td,.sales th.n+th{padding-left:28px}
.sales .bars{display:flex;gap:3px}
.sales .bars .sday{flex:1;display:flex;flex-direction:column;align-items:stretch}
.sales .bars .strack{height:96px;display:flex;align-items:flex-end;background:none}
.sales .bars .strack div{width:100%;background:var(--green)}
.sales .bars .slabel{color:var(--muted);font-size:16px;text-align:center;margin-top:4px;white-space:nowrap}
.sales .quiet{color:var(--muted)}
.sales .tbl{overflow-x:auto;-webkit-overflow-scrolling:touch}
.sales .tbl table{min-width:480px}
.sales .chips{margin:0 0 18px;color:var(--muted)}
.sales .chips a{margin-right:16px;text-decoration:none;padding-bottom:2px}
.sales .chips a[aria-current]{color:var(--text,inherit);border-bottom:2px solid var(--line)}
.sales small{color:var(--muted);font-size:16px}
.sales .out{color:var(--muted);font-style:italic}
.sales .find{display:flex;gap:8px;align-items:center;margin:0 0 18px;flex-wrap:wrap}
.sales .find input{font:inherit;padding:7px 10px;min-width:0;flex:1 1 200px;max-width:320px;color:inherit;background:none;border:1px solid var(--line)}
.sales .find button{font:inherit;padding:7px 14px;color:inherit;background:none;border:1px solid var(--line);cursor:pointer}
.sales a{color:inherit;text-decoration:underline;text-decoration-color:var(--line)}
"""


def render(name: str, data: dict, is_owner: bool) -> str:
    """The page as a standalone document (the reskin hangs its body in the shell)."""
    t = data["tot"]
    q = data.get("query") or ""
    out = [f"<div class='sales'><h1>{_e(name)}</h1>"
           f"<form method='get' class='find'><input name='q' value='{_e(q)}' placeholder='Find an item' "
           f"aria-label='Find an item'><input type='hidden' name='days' value='{int(data['days'])}'>"
           f"<button type='submit'>Search</button>"
           + ("<a href='?'>Clear</a>" if q else "") + "</form>" + _chips(int(data["days"]))]
    if q and not data["items"] and not data["stock"]:
        out.append(f"<p class='quiet'>Nothing matches &ldquo;{_e(q)}&rdquo;.</p></div>")
        return _doc(name, "".join(out))
    if not t["n"]:
        out.append(f"<p class='quiet'>No sales in the last {data['days']} days.</p>")
        out.append(_who_sells(data))
        out.append(_test_section(data, is_owner) + "</div>")
        return _doc(name, "".join(out))
    out.append(
        "<dl>"
        f"<dt>Sales</dt><dd>{t['n']:,}</dd>"
        f"<dt>Pieces sold</dt><dd>{int(t['pcs']):,}</dd>"
        f"<dt>Buyers</dt><dd>{t['buyers']:,}</dd>"
        f"<dt>First sale</dt><dd>{_when(t['first'])}</dd>"
        f"<dt>Last sale</dt><dd>{_when(t['last'])}</dd>"
        f"<dt class='total'>Income, last {data['days']} days</dt><dd class='total'>{_money(t['inc'])}</dd>"
        "</dl>")

    # Every day from the first sale to the last gets a column, so a day without sales shows as a gap.
    by_day = {str(d["day"])[:10]: d for d in data["daily"]}
    first = datetime.strptime(min(by_day), "%Y-%m-%d")
    span = (datetime.strptime(max(by_day), "%Y-%m-%d") - first).days + 1
    daily = [by_day.get((first + timedelta(days=k)).strftime("%Y-%m-%d"),
                        {"day": (first + timedelta(days=k)).strftime("%Y-%m-%d"), "inc": 0, "pcs": 0})
             for k in range(span)]
    mx = max(float(d["inc"] or 0) for d in daily) or 1.0

    def label(i, d):   # day number under each bar; the month on the first bar and on each 1st
        dt = datetime.strptime(str(d["day"])[:10], "%Y-%m-%d")
        return f"{dt.day} {dt:%b}" if i == 0 or dt.day == 1 else str(dt.day)
    bars = "".join(f"<div class='sday' title='{_day(d['day'])}: {_money(d['inc'])}, {int(d['pcs']):,} pieces'>"
                   f"<div class='strack'><div style='height:{int(float(d['inc'] or 0) / mx * 100)}%'></div></div>"
                   f"<div class='slabel'>{label(i, d)}</div></div>" for i, d in enumerate(daily))
    top = max(daily, key=lambda d: float(d["inc"] or 0))
    nums = "".join(f"<tr><td>{_day(d['day'])}</td><td class='n'>{int(d['pcs']):,}</td>"
                   f"<td class='n'>{_money(d['inc'])}</td></tr>" for d in daily)
    out.append(f"<h2>Income by day</h2><div class='bars'>{bars}</div>"
               f"<p class='quiet'>Tallest bar: {_day(top['day'])}, {_money(top['inc'])}.</p>"
               "<details class='daynums'><summary>Show the numbers</summary>"
               "<table><thead><tr><th>Day</th><th class='n'>Pieces</th><th class='n'>Income</th></tr></thead>"
               f"<tbody>{nums}</tbody></table></details>")

    rows = "".join(
        f"<tr><td>{_link(i['item'])}</td><td class='n'>{int(i['pcs']):,}</td><td class='n'>{i['n']:,}</td>"
        f"<td class='n'>{_money(i['inc'])}</td><td class='n'>{_price(float(i['inc']) / max(1, int(i['pcs'])))} / piece</td></tr>"
        for i in data["items"])
    out.append("<h2>Items</h2><table><thead><tr><th>Item</th><th class='n'>Pieces</th><th class='n'>Sales</th>"
               f"<th class='n'>Income</th><th class='n'>Average price</th></tr></thead><tbody>{rows}</tbody></table>")

    out.append("<h2>Stock</h2>")
    if data["stock"]:
        srows = "".join(
            f"<tr><td>{_link(s.get('item'))}</td><td class='n'>{_stock_cell(s.get('stock'))}</td>"
            f"<td class='n'>{(f'{_price(s['sell_price'])} / piece') if s.get('sell_price') is not None else ''}</td>"
            f"<td>{_day(s.get('updated_at'))}</td></tr>" for s in data["stock"])
        out.append("<table><thead><tr><th>Item</th><th class='n'>In stock</th><th class='n'>Price</th>"
                   f"<th>Counted</th></tr></thead><tbody>{srows}</tbody></table>")
    else:
        out.append("<p class='quiet'>No stock count yet.</p>")

    out.append(_who_sells(data))

    names = _names_visible(is_owner)
    if names:
        brows = "".join(
            f"<tr><td>{_e(b['actor'])}</td><td class='n'>{b['n']:,}</td><td class='n'>{int(b['pcs']):,}</td>"
            f"<td class='n'>{_money(b['inc'])}</td></tr>" for b in data["buyers"])
        out.append("<h2>By buyer</h2><table><thead><tr><th>Player</th><th class='n'>Sales</th><th class='n'>Pieces</th>"
                   f"<th class='n'>Spent</th></tr></thead><tbody>{brows}</tbody></table>")
        orows = "".join(
            f"<tr><td>{_e(_owner(o))}</td><td class='n'>{o['n']:,}</td><td class='n'>{int(o['pcs']):,}</td>"
            f"<td class='n'>{_money(o['inc'])}</td></tr>" for o in data.get("owners") or [])
        out.append("<h2>By shop owner</h2><table><thead><tr><th>Shop owner</th><th class='n'>Sales</th>"
                   f"<th class='n'>Pieces</th><th class='n'>Income</th></tr></thead><tbody>{orows}</tbody></table>")

    who_h = "<th>Shop owner</th><th>Buyer</th>" if names else ""
    rrows = "".join(
        f"<tr><td>{_when(r['sale_ts'])}</td>"
        + (f"<td>{_e(_owner(r))}</td><td>{_e(r['actor'])}</td>" if names else "")
        + f"<td>{_link(r['item'])}</td><td class='n'>{int(r['qty']):,}</td><td class='n'>{_money(r['coins'])}</td></tr>"
        for r in data["recent"])
    out.append(f"<h2>Latest sales</h2><table><thead><tr><th>When</th>{who_h}<th>Item</th><th class='n'>Pieces</th>"
               f"<th class='n'>Paid</th></tr></thead><tbody>{rrows}</tbody></table>")
    out.append(_test_section(data, is_owner) + "</div>")
    return _doc(name, "".join(out))


def _doc(name: str, body: str) -> str:
    body = re.sub(r"(<table.*?</table>)", r"<div class='tbl'>\1</div>", body, flags=re.S)
    return (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>{_e(name)}</title>"
            f"<style>{CSS}</style></head><body>{body}</body></html>")


async def handle(request):
    from aiohttp import web
    import Restocker_db as db
    import Restocker_web as RW
    mid = request.match_info.get("market", "")
    m = db.get_market(mid) if hasattr(db, "get_market") else (db.get_markets() or {}).get(mid)
    if not m:
        body = _doc("V Tech", f"<div class='sales'><h1>Not found</h1><p class='quiet'>No market &lsquo;{_e(mid)}&rsquo; here.</p>"
                              "<p><a href='/sales/vtech'>Go to V Tech sales</a></p></div>")
        try:
            import Restocker_web as RW
            page = RW._legacy_page(request, body, "sales", "V Tech")
            page.set_status(404)
            return page
        except Exception:
            return web.Response(text=body, status=404, content_type="text/html")
    if RW._earnings_hidden(mid) and not RW._require_owner(request, mid):
        return web.Response(text=f"The owner of '{mid}' has made this market's sales private.",
                            status=403, content_type="text/plain")
    name = (m.get("name") if isinstance(m, dict) else None) or mid
    import asyncio
    owner = bool(RW._require_owner(request, mid))
    item = (request.query.get("item") or "").strip()[:80]
    shops = await asyncio.to_thread(fetch_shops, mid)
    if item:
        page = render_item(name, load_item(db, mid, item, days=clean_days(request.query.get("days")), shops=shops), owner)
    else:
        page = render(name, load(db, mid, days=clean_days(request.query.get("days")),
                                 query=(request.query.get("q") or "").strip()[:60], shops=shops), owner)
    return RW._legacy_page(request, page, "sales", name)


def register(app) -> None:
    app.router.add_get("/sales/{market}", handle)
