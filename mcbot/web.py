"""Standalone shop page and private ops proxy."""
import os
from aiohttp import web

import hashlib
import re
from pathlib import Path

_ITEM_ICON_DIR = Path(__file__).resolve().parent.parent / "static" / "items"


def render_cities_shops(snapshot, expires_ms, token=None, failed_form=None, error=None):
    """Standalone bearer-link page sharing the site theme, without navigation."""
    from html import escape
    from datetime import datetime, timezone
    from decimal import Decimal
    from abex_theme import THEME_CSS, FONTS_LINK

    def item(value):
        return escape(value.removeprefix("minecraft:").replace("_", " ").title())

    def item_cell(value, label=None, note=None):
        """Icon plus name for table cells: the real sprite from static/items/<id>.png when it exists, else a coloured tile with the initial."""
        ident = value.removeprefix("minecraft:")
        name = item(value)
        if re.fullmatch(r"[a-z0-9_]{1,64}", ident) and (_ITEM_ICON_DIR / (ident + ".png")).is_file():
            icon = f'<img class="ico" src="/static/items/{ident}.png" alt="" width="20" height="20">'
        else:
            hue = int(hashlib.sha1(ident.encode()).hexdigest()[:4], 16) % 360
            icon = f'<span class="ico" style="background:hsl({hue} 38% 42%)" aria-hidden="true" data-i="{escape(name[:1])}"></span>'
        if label or note:
            second = " · ".join(x for x in (name if label else "", escape(note) if note else "") if x)
            first = escape(label) if label else name
            return (f'<span class="item-cell">{icon}<span class="item-text">{first}'
                    f'{f"<span class=item-note>{second}</span>" if second else ""}</span></span>')
        return f'<span class="item-cell">{icon}{name}</span>'

    def date(value):
        return datetime.fromtimestamp(value / 1000, timezone.utc).strftime("%d %b %Y %H:%M UTC")

    def stamp(value):
        return datetime.fromtimestamp(value / 1000, timezone.utc).strftime("%H:%M:%S UTC")

    def money(value):
        return f"{Decimal(str(value)):,.2f}"

    def table(headers, rows, label):
        head = "".join(f'<th scope="col"{attrs}>{name}</th>' for name, attrs in headers)
        return (f'<div class="shop-scroll"><table aria-label="{label}"><thead><tr>{head}</tr></thead>'
                f'<tbody>{"".join(rows)}</tbody></table></div>')

    expiry = datetime.fromtimestamp(expires_ms / 1000, timezone.utc)
    phone_expiry = expiry.strftime("%H:%M UTC" if expiry.date() == datetime.now(timezone.utc).date()
                                   else "%d %b %Y %H:%M UTC")
    num = ' class="shop-number"'
    body = (f'<div class="cities-shops"><div class="pagehead"><h1>{escape(snapshot["owner_name"])}’s shops</h1></div>'
            f'<p><span class="shop-desktop">Snapshot: {date(snapshot["time_ms"])} · Link open until {date(expires_ms)}, longer while you use it</span>'
            f'<span class="shop-phone">Link expires {phone_expiry}</span>'
            f' · <span class="stock-updated">Stock updated {stamp(snapshot["time_ms"])}</span></p>')
    # The wire snapshot has one record per enabled trade side.
    shops = {}
    for offer in snapshot["shops"]:
        key = (offer["shop"], offer["item"])
        shops.setdefault(key, {})[offer["side"]] = offer

    def offer_price(offer, off):
        if offer is None:
            return f'<span class="shop-off">{off}</span>'
        unit = "each" if offer["qty"] == 1 else f'per {offer["qty"]}'
        return f'{money(offer["price"])} {unit}'

    from .cities import csrf_for
    import uuid
    latest = {}
    latest_remove = {}
    for edit in snapshot.get("edits", []):
        if edit["created_ms"] >= snapshot["time_ms"] or edit["status"] == "pending":
            bucket = latest_remove if edit.get("action") == "remove" else latest
            bucket.setdefault((edit["shop"], edit.get("item")), edit)

    def edit_form(shop, buy, sell):
        if not token:
            return ""
        if shop.get("owner_uuid") != snapshot["owner_uuid"]:
            return '<td><details><summary>Edit</summary>Only the shop owner can edit.</details></td>'
        current = latest.get((shop["shop"], shop["item"]))
        failed = (failed_form is not None and failed_form.get("shop") == shop["shop"]
                  and failed_form.get("item") == shop["item"])
        values = failed_form if failed else current or dict(
            qty=shop["qty"], buy=buy["price"] if buy else -1, sell=sell["price"] if sell else -1)
        status = error if failed else "" if current is None else current["status"] + (
            ": " + current["reason"] if current["reason"] else "")
        disabled = " disabled" if current and current["status"] == "pending" else ""
        fields = ""
        sentence_values = {}
        enabled_sides = {}
        labels = {"qty": "Items per trade", "buy": "Customer pays", "sell": "Customer gets"}
        for name in ("qty", "buy", "sell"):
            value = str(values.get(name, ""))
            if value.endswith(".0"):
                value = value[:-2]
            enabled = True
            if name != "qty":
                enabled = (name + "_enabled" in values if failed and "side_controls" in values
                           else value not in ("-", "-1", "-1.0"))
                if not enabled:
                    value = ""
                checked = " checked" if enabled else ""
                direction = "Customer buys" if name == "buy" else "Customer sells"
                fields += (f'<div class="shop-side"><label class="shop-switch">'
                           f'<input type="checkbox" name="{name}_enabled" value="1"{checked}{disabled}>'
                           f'{direction}</label>')
            sentence_values[name] = value
            enabled_sides[name] = enabled
            fields += (f'<label>{labels[name]}<input name="{name}" value="{escape(value, quote=True)}" '
                       f'inputmode="decimal"{disabled}></label>')
            if name != "qty":
                fields += '</div>'
        label_values = {k: str(failed_form.get(k, "")) if failed else (current or {}).get(k) if (current or {}).get(k) is not None
                        else shop.get(k) or "" for k in ("name", "description")}
        labels_html = "" if not shop.get("labels") else (f'<label class="shop-wide">Shop name<input name="name" maxlength="32" '
                       f'value="{escape(label_values["name"], quote=True)}"{disabled}></label>'
                       f'<label class="shop-wide">Description<input name="description" maxlength="120" '
                       f'value="{escape(label_values["description"], quote=True)}"{disabled}></label>')
        sentence_parts = []
        if enabled_sides["buy"]:
            sentence_parts.append(f'Customer pays {escape(sentence_values["buy"])} for '
                                  f'{escape(sentence_values["qty"])} {item(shop["item"])}.')
        if enabled_sides["sell"]:
            sentence_parts.append(f'Customer gets {escape(sentence_values["sell"])} for '
                                  f'{escape(sentence_values["qty"])}.')
        sentence = " ".join(sentence_parts) or "Nothing is for sale"
        reopen = failed or (current and current["status"] in ("refused", "expired"))
        opened = ' open data-reopen="true"' if reopen else ""
        edit_id = failed_form.get("edit_id", "") if failed else str(uuid.uuid4())
        removing = latest_remove.get((shop["shop"], shop["item"]))
        remove_pending = bool(removing and removing["status"] == "pending")
        remove_note = ""
        if remove_pending:
            remove_note = '<p role="status">Removing… waiting for the game.</p>'
        elif removing and removing["status"] in ("refused", "expired"):
            remove_note = f'<p role="status">Remove {escape(removing["status"])}: {escape(removing["reason"])}</p>'
        remove_open = ' open data-reopen="true"' if removing and removing["status"] in ("refused", "expired") else ""
        remove_disabled = " disabled" if remove_pending or disabled else ""
        remove_form = (f'<details class="shop-remove"{remove_open}><summary>Remove shop</summary>'
                       f'<form method="post" action="/shops/{escape(token, quote=True)}/remove">'
                       f'<input type="hidden" name="csrf" value="{csrf_for(token)}">'
                       f'<input type="hidden" name="edit_id" value="{uuid.uuid4()}">'
                       f'<input type="hidden" name="shop" value="{escape(shop["shop"], quote=True)}">'
                       f'<input type="hidden" name="item" value="{escape(shop["item"], quote=True)}">'
                       f'<p>This shop stops selling. The chest and the items in it stay where they are.</p>'
                       f'<label class="shop-switch"><input type="checkbox" name="confirm" value="remove" required'
                       f'{remove_disabled}>Yes, remove this shop</label>'
                       f'<div class="shop-actions"><button type="submit"{remove_disabled}>Remove shop</button></div>'
                       f'{remove_note}</form></details>')
        return (f'<td><details{opened}><summary>Edit</summary>'
                f'<form method="post" action="/shops/{escape(token, quote=True)}/edit">'
                f'<input type="hidden" name="csrf" value="{csrf_for(token)}">'
                f'<input type="hidden" name="side_controls" value="1">'
                f'<input type="hidden" name="edit_id" value="{escape(edit_id, quote=True)}">'
                f'<input type="hidden" name="shop" value="{escape(shop["shop"], quote=True)}">'
                f'<input type="hidden" name="item" value="{escape(shop["item"], quote=True)}">'
                f'{labels_html}{fields}<p class="shop-sentence" data-item="{item(shop["item"])}">{sentence}</p>'
                f'<div class="shop-actions"><button type="submit"{disabled}>Save changes</button>'
                f'<span role="status">{escape(status)}</span></div></form></details>{remove_form}</td>')

    if token:
        body += '<p>Prices change in the game within about 10 seconds. Uncheck Customer buys or Customer sells to turn that side off. Remove shop closes it (the chest and its items stay). Stock updates on this page by itself. <a href="">Reload page</a>.</p>'
    rows = []
    for sides in shops.values():
        buy, sell = sides.get("BUY"), sides.get("SELL")
        shop = buy if buy is not None else sell
        world, x, y, z = shop["shop"].rsplit(":", 3)
        location = escape(f"{world} {x}, {y}, {z}")
        stock = shop["stock"]
        low = buy is not None and stock is not None and stock < buy["qty"]
        stock_text = ("Unknown (unloaded)" if stock is None else f"{stock:,}"
                      + ("" if not low else " · Out of stock" if stock == 0 else " · Low stock"))
        if low and stock == 0:
            stock_text = ('<span class="shop-desktop">0 · Out of stock</span>'
                          '<span class="shop-phone">Out of stock</span>')
        stock_class = f' class="shop-number shop-low{" shop-out" if stock == 0 else ""}"' if low else num
        rows.append(f'<tr><td>{item_cell(shop["item"], shop.get("name"), shop.get("description"))}</td><td>{location}</td>'
                    f'<td>{escape(shop["city"] or "Personal")}</td>'
                    f'<td{num}>{offer_price(buy, "Not selling")}</td><td{num}>{offer_price(sell, "Not buying")}</td>'
                    f'<td{stock_class} data-stock-shop="{escape(shop["shop"], quote=True)}" data-qty="{buy["qty"] if buy else 0}">{stock_text}</td>{edit_form(shop, buy, sell)}</tr>')
    body += table([("Item", ""), ("Where", ""), ("City", ""), ("Customer pays", num),
                   ("Customer gets", num), ("Stock", num)] + ([("Edit", "")] if token else []), rows, "Shops") if rows else '<p>No shops yet.</p>'
    if token:
        # Live stock: poll a small JSON endpoint and rewrite the stock cells in place; open forms are left alone.
        body += ("<script>(() => {"
                 "const cells = document.querySelectorAll('[data-stock-shop]');"
                 "if (!cells.length) return;"
                 "const fmt = n => n.toLocaleString('en-US');"
                 "const clock = ms => new Date(ms).toISOString().slice(11, 19) + ' UTC';"
                 "const tick = async () => {"
                 "try {"
                 "const r = await fetch(location.pathname + '/stock', {cache: 'no-store'});"
                 "if (!r.ok) { if (r.status === 404) location.reload(); return; }"
                 "const d = await r.json();"
                 "const by = new Map(d.shops.map(x => [x.shop, x]));"
                 "cells.forEach(td => {"
                 "const x = by.get(td.dataset.stockShop); if (!x) return;"
                 "const qty = +td.dataset.qty, low = qty > 0 && x.stock !== null && x.stock < qty;"
                 "td.className = 'shop-number' + (low ? ' shop-low' + (x.stock === 0 ? ' shop-out' : '') : '');"
                 "td.textContent = x.stock === null ? 'Unknown (unloaded)' : fmt(x.stock) + "
                 "(low ? (x.stock === 0 ? ' · Out of stock' : ' · Low stock') : '');"
                 "});"
                 "const u = document.querySelector('.stock-updated'); if (u) u.textContent = 'Stock updated ' + clock(d.time_ms);"
                 "if (d.pending && !document.querySelector('form :focus')) location.reload();"
                 "} catch (e) {}};"
                 "setInterval(tick, 5000);"
                 "})();</script>")
    if any(e["status"] == "pending" for e in list(latest.values()) + list(latest_remove.values())):
        body += '<script>setInterval(() => { if (!document.querySelector("form :focus")) location.reload(); }, 10000);</script>'
    if token:
        body += """<script>
document.querySelectorAll('.shop-switch input').forEach(toggle => {
    const price = toggle.closest('.shop-side').querySelector('input:not([type=checkbox])');
    const update = () => {
        price.disabled = toggle.disabled || !toggle.checked;
        if (!toggle.checked) price.value = '';
    };
    toggle.addEventListener('change', update);
    update();
});
document.querySelectorAll('.cities-shops form').forEach(form => {
    const sentence = form.querySelector('.shop-sentence');
    const updateSentence = () => {
        const fields = form.elements;
        const parts = [];
        if (fields.buy_enabled.checked) {
            parts.push('Customer pays ' + fields.buy.value + ' for ' + fields.qty.value + ' ' + sentence.dataset.item + '.');
        }
        if (fields.sell_enabled.checked) {
            parts.push('Customer gets ' + fields.sell.value + ' for ' + fields.qty.value + '.');
        }
        sentence.textContent = parts.join(' ') || 'Nothing is for sale';
    };
    form.addEventListener('input', updateSentence);
    form.addEventListener('change', updateSentence);
    form.addEventListener('submit', () => {
        form.querySelector('[role=status]').textContent = 'Saving…';
    });
    updateSentence();
});
</script>"""
    depot = snapshot.get("depot")
    if depot is not None:
        body += '<h2>Depot</h2>'
        if not (depot["stock"] or depot["supplied"] or depot["payouts"]):
            body += '<p>Nothing in your depots.</p>'
        else:
            where = lambda row: escape(row["depot"].rsplit(":", 3)[-3:] and
                                       " ".join(row["depot"].replace(":", " ").split()))
            body += '<h3>Depot stock</h3>'
            body += table([("Depot", ""), ("City", ""), ("Item", ""), ("Count", num)], [
                f'<tr><td>{where(r)}</td><td>{escape(r["city"] or "Personal")}</td><td>{item_cell(r["item"])}</td>'
                f'<td{num}>{r["count"]:,}</td></tr>' for r in depot["stock"]], "Depot stock") \
                if depot["stock"] else '<p>No stock.</p>'
            body += '<h3>My supplies</h3>'
            body += table([("Depot", ""), ("Item", ""), ("Count", num)], [
                f'<tr><td>{where(r)}</td><td>{item_cell(r["item"])}</td><td{num}>{r["count"]:,}</td></tr>'
                for r in depot["supplied"]], "My supplies") if depot["supplied"] else '<p>None.</p>'
            body += '<h3>My payouts</h3>'
            body += table([("Time", ""), ("Depot", ""), ("Item", ""), ("Items", num), ("Coins", num), ("As", "")], [
                f'<tr><td>{date(r["time_ms"])}</td><td>{where(r)}</td><td>{item_cell(r["item"])}</td>'
                f'<td{num}>{r["qty"]:,}</td><td{num}>{money(r["coins"])}</td>'
                f'<td>{"Supplier" if r["role"] == "supplier" else "Owner"}</td></tr>'
                for r in depot["payouts"]], "My payouts") if depot["payouts"] else '<p>None.</p>'
    body += '<h2>Recent sales</h2>'
    rows = []
    for sale in snapshot["sales"]:
        direction = "Bought" if sale["side"] == "BUY" else "Sold"
        rows.append(f'<tr><td>{date(sale["time_ms"])}</td><td>{escape(sale["buyer"])}</td>'
                    f'<td>{direction}</td><td>{item_cell(sale["item"])}</td>'
                    f'<td{num}>{sale["qty"]:,}</td><td{num}>{money(sale["price"])}</td></tr>')
    body += table([("Time", ""), ("Player", ""), ("Player traded", ""), ("Item", ""),
                   ("Quantity (items)", num), ("Total (coins)", num)], rows, "Recent sales") if rows else '<p>No sales yet.</p>'
    body += '</div>'
    css = """
.cities-shops .shop-scroll{overflow-x:auto}
.cities-shops .item-cell{display:inline-flex;align-items:center;gap:8px}
.cities-shops span.ico::after{content:attr(data-i)}
.cities-shops .ico{width:20px;height:20px;flex:none;border-radius:3px;image-rendering:pixelated;display:inline-flex;align-items:center;justify-content:center;color:#fff;font-size:12px}
.cities-shops table{width:100%;border-collapse:collapse;font:inherit}
.cities-shops th,.cities-shops td{padding:6px 10px;font-size:17px;text-align:left;border-bottom:1px solid var(--line)}
.cities-shops th{font-weight:normal;color:var(--faint)}
.cities-shops .shop-number{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.cities-shops .shop-phone{display:none}
.cities-shops .shop-off{color:var(--faint)}
.cities-shops .shop-low{color:var(--loss);font-weight:bold}
.cities-shops h2{margin:20px 0 6px}
.cities-shops h3{margin:14px 0 4px;font-size:19px;font-weight:normal}
.cities-shops .shop-remove{margin-top:6px}
.cities-shops .item-text{display:inline-flex;flex-direction:column}
.cities-shops .item-note{font-size:14px;color:var(--faint)}
.cities-shops td form>label.shop-wide{max-width:none}
.cities-shops .shop-remove p{margin:6px 0}
.cities-shops .pagehead{margin:0 0 6px;padding:0}
.cities-shops h1{font-size:28px;margin:0}
.cities-shops p{font-size:15px;color:var(--faint);margin:0 0 14px}
.cities-shops td form{display:grid;grid-template-columns:repeat(2,minmax(124px,1fr));gap:8px 12px;align-items:end;min-width:260px}
.cities-shops td label{display:block;font-size:15px;color:var(--faint)}
.cities-shops td input{display:block;width:100%;box-sizing:border-box;margin-top:2px;font:inherit;font-size:16px;
  font-variant-numeric:tabular-nums;color:var(--text);background:none;border:1px solid var(--line-up);padding:5px 7px}
.cities-shops td input:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
.cities-shops td form>label{grid-column:1 / -1;max-width:calc(50% - 6px)}
.cities-shops .shop-sentence{grid-column:1 / -1;margin:0}
.cities-shops .shop-actions{grid-column:1 / -1;display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px}
.cities-shops td form button{font:inherit;font-size:16px;color:var(--text);border:1px solid var(--line-up);padding:5px 7px;background:none;box-shadow:none;cursor:pointer}
.cities-shops td [role=status]{font-size:15px;color:var(--faint)}
.cities-shops td input[type=hidden]{display:none}
.cities-shops td .shop-switch{display:flex;align-items:center;gap:6px;min-height:28px;white-space:nowrap}
.cities-shops td input[type=checkbox]{width:20px;height:20px;margin:0;padding:0;flex:none}
.cities-shops td input:disabled{opacity:.5}
.cities-shops summary{cursor:pointer;min-height:28px}
.cities-shops td [role=status]:empty{display:none}
@media (max-width:1200px){.cities-shops th,.cities-shops td{padding:6px 5px}}
/* Compact reading order: item/stock, location/city, the two prices, then editing. */
@media (max-width:599px){
  .cities-shops .shop-desktop{display:none}
  .cities-shops .shop-phone{display:inline}
  .cities-shops table[aria-label="Shops"] thead{display:none}
  .cities-shops table[aria-label="Shops"],.cities-shops table[aria-label="Shops"] tbody{display:block;width:100%}
  .cities-shops table[aria-label="Shops"] tr{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);column-gap:8px;padding:6px 0;border-bottom:1px solid var(--line)}
  .cities-shops table[aria-label="Shops"] td{display:block;min-width:0;padding:0;border:none;text-align:left;white-space:normal;overflow-wrap:anywhere;font-size:16px;line-height:1.25}
  .cities-shops table[aria-label="Shops"] td:first-child{grid-column:1;grid-row:1;font-weight:bold}
  .cities-shops table[aria-label="Shops"] td:nth-child(2){grid-column:1;grid-row:2;font-size:12px;color:var(--faint)}
  .cities-shops table[aria-label="Shops"] td:nth-child(3){grid-column:2;grid-row:2;font-size:12px;color:var(--faint);text-align:right}
  .cities-shops table[aria-label="Shops"] td:nth-child(4){grid-column:1;grid-row:3}
  .cities-shops table[aria-label="Shops"] td:nth-child(5){grid-column:2;grid-row:3}
  .cities-shops table[aria-label="Shops"] td:nth-child(6){grid-column:2;grid-row:1;text-align:right}
  .cities-shops table[aria-label="Shops"] td:nth-child(7){grid-column:1 / -1;grid-row:4}
  .cities-shops table[aria-label="Shops"] td:nth-child(4)::before{content:"Customer pays ";display:block;color:var(--faint);font-size:13px}
  .cities-shops table[aria-label="Shops"] td:nth-child(5)::before{content:"Customer gets ";display:block;color:var(--faint);font-size:13px}
  .cities-shops table[aria-label="Shops"] td:nth-child(6)::before{content:"Stock ";color:var(--faint);font-weight:normal}
  .cities-shops table[aria-label="Shops"] td:nth-child(6).shop-out::before{content:none}
  .cities-shops td form{margin-top:6px;min-width:0;grid-template-columns:repeat(2,minmax(0,1fr))}
  .cities-shops p{font-size:13px;margin-bottom:6px}
  .cities-shops h1{font-size:24px}
}

main{padding-top:20px;padding-bottom:24px}
.topbar{position:static}
"""
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>My shops · Abex Tech</title>{FONTS_LINK}'
            f'<style>{THEME_CSS}</style><style>{css}</style></head><body>'
            '<header class="topbar"><div class="topbar-inner">'
            '<span class="brand"><span class="wordmark">Abex Tech</span></span>'
            f'</div></header><main>{body}</main></body></html>')


def render_city_page(snapshot):
    """Public city page: a statement-style list of facts, the members, and the shops. No navigation, no token."""
    from html import escape
    from datetime import datetime, timezone
    from decimal import Decimal
    from abex_theme import THEME_CSS, FONTS_LINK

    def money(value):
        return f"{Decimal(str(value)):,.2f}"

    def side(value):
        return money(value) if value >= 0 else '<span class="muted">not offered</span>'

    def pretty(value):
        return escape(value.removeprefix("minecraft:").replace("_", " ").title())

    facts = [("Type", escape(snapshot["type"].title())), ("Government", escape(snapshot["government"].title())),
             ("Members", f'{len(snapshot["members"]):,}'), ("Claimed chunks", f'{snapshot["claims"]:,}')]
    if snapshot.get("level"):
        facts.append(("Development level", f'{snapshot["level"]} of 5'))
    if snapshot.get("occupied_by"):
        facts.append(("Status", "Occupied by " + escape(snapshot["occupied_by"])))
    if snapshot.get("trade_capital"):
        facts.append(("Trade", "Biggest market on the server"))
    if snapshot.get("market"):
        facts.append(("Market", escape(snapshot["market"])))
    if snapshot.get("buildings"):
        facts.append(("Buildings", ", ".join(escape(b["name"]) + ("" if b["ok"] else " (broken)") for b in snapshot["buildings"])))
    if snapshot["treasury"] is not None:
        facts.append(("Treasury", money(snapshot["treasury"])))
    rows = "".join(f'<div><dt>{k}</dt><dd>{v}</dd></div>' for k, v in facts)
    members = ", ".join(escape(m) for m in snapshot["members"])
    shops = "".join(f'<tr><td>{pretty(x["item"])}</td><td class="num">{x["qty"]}</td><td class="num">{side(x["buy"])}</td>'
                    f'<td class="num">{side(x["sell"])}</td><td>{escape(x["owner"])}</td></tr>' for x in snapshot["shops"])
    shop_table = ('<h2>Shops</h2><table><thead><tr><th scope="col">Item</th><th scope="col" class="num">Per sale</th>'
                  '<th scope="col" class="num">Customer pays / piece</th><th scope="col" class="num">Customer gets / piece</th>'
                  f'<th scope="col">Owner</th></tr></thead><tbody>{shops}</tbody></table>') if shops else ""
    updated = datetime.fromtimestamp(snapshot["time_ms"] / 1000, timezone.utc).strftime("%a %d %b %H:%M UTC")
    name = escape(snapshot["name"])
    css = """
main{max-width:860px;margin:0 auto;padding:28px 16px 40px}
.topbar{position:static}
.city h1{font-size:32px;font-weight:normal;margin:0 0 18px}
.city h2{font-size:23px;font-weight:normal;margin:30px 0 8px}
.city dl{margin:0;max-width:420px}
.city dl div{display:flex;justify-content:space-between;padding:7px 0;border-bottom:1px solid var(--line)}
.city dt{color:var(--faint)}
.city dd{margin:0;font-variant-numeric:tabular-nums}
.city .members{margin:0;line-height:1.6}
.city table{width:100%;border-collapse:collapse}
.city th,.city td{padding:7px 10px 7px 0;text-align:left;border-bottom:1px solid var(--line);font-size:17px}
.city th{font-weight:normal;color:var(--faint)}
.city .num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.city .muted{color:var(--faint)}
.city .updated{margin-top:26px;color:var(--faint);font-size:15px}
@media (max-width:599px){.city h1{font-size:26px}.city th,.city td{font-size:15px;padding-right:6px}}
"""
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{name} · V Cities</title>{FONTS_LINK}'
            f'<style>{THEME_CSS}</style><style>{css}</style></head><body>'
            '<header class="topbar"><div class="topbar-inner"><span class="brand"><span class="wordmark">V Cities</span></span></div></header>'
            f'<main class="city"><h1>{name}</h1><dl>{rows}</dl>'
            f'<h2>Members</h2><p class="members">{members}</p>{shop_table}'
            f'<p class="updated">Updated {updated}</p></main></body></html>')


async def _handle_ops(request):
    if not os.environ.get("OPS_TOKEN"):
        return web.json_response({"error": "not found"}, status=404)
    from aiohttp import ClientSession, ClientTimeout, ClientError
    from yarl import URL
    try:
        body = bytearray()
        async for chunk in request.content.iter_chunked(1024 * 1024):
            body.extend(chunk)
            if len(body) > 64 * 1024 * 1024:
                raise web.HTTPRequestEntityTooLarge(max_size=64 * 1024 * 1024, actual_size=len(body))
        headers = {k: v for k, v in request.headers.items() if k.lower().startswith("x-ops-")}
        async with ClientSession(timeout=ClientTimeout(total=60)) as session:
            async with session.request(request.method,
                    URL("http://127.0.0.1:9402" + request.raw_path, encoded=True),
                    headers=headers, data=body, allow_redirects=False) as response:
                return web.Response(status=response.status, body=await response.read(),
                                    headers={"Content-Type": response.headers.get("Content-Type", "application/json"),
                                             "Cache-Control": "no-store"})
    except (ClientError, TimeoutError):
        return web.json_response({"error": "ops unavailable"}, status=503)



async def proxy_core(request):
    """Pass the remaining public routes to core, preserving auth and redirects."""
    import asyncio
    from aiohttp import ClientSession, ClientTimeout, ClientError
    from multidict import CIMultiDict
    from yarl import URL

    hop = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
           "te", "trailer", "transfer-encoding", "upgrade", "content-length"}

    def headers(source):
        excluded = hop | {part.strip().lower() for value in source.getall("Connection", [])
                          for part in value.split(",")}
        return CIMultiDict((key, value) for key, value in source.items() if key.lower() not in excluded)

    forwarded = headers(request.headers)
    forwarded["X-Forwarded-For"] = request.headers.get("X-Forwarded-For") or request.remote or "unknown"
    forwarded["X-Forwarded-Proto"] = request.headers.get("X-Forwarded-Proto") or request.scheme
    port = int(os.environ.get("CORE_WEB_PORT") or "9403")
    target = URL(f"http://127.0.0.1:{port}" + request.raw_path, encoded=True)
    response = None
    try:
        async with ClientSession(timeout=ClientTimeout(total=120), auto_decompress=False,
                                 skip_auto_headers={"Content-Type"}) as client:
            async with client.request(request.method, target, headers=forwarded,
                                      data=request.content.iter_chunked(65536),
                                      allow_redirects=False) as upstream:
                response = web.StreamResponse(status=upstream.status, reason=upstream.reason,
                                              headers=headers(upstream.headers))
                await response.prepare(request)
                async for chunk in upstream.content.iter_chunked(65536):
                    await response.write(chunk)
                await response.write_eof()
                return response
    except (ClientError, asyncio.TimeoutError):
        if response is not None and response.prepared:
            raise  # the response has begun; do not send a second HTTP status
        return web.Response(text="Core web unavailable", status=502)
