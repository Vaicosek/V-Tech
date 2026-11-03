"""Cities wire authentication and the real CSN ingest path; no live DB or network services."""
import asyncio
from contextlib import contextmanager
import hashlib
import hmac
import json
import re
import sqlite3

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import cities_feed as cities
import csn_sig
import Restocker_db as db

NOW = 1700000000000
KEY = "test-market-secret"
VECTOR = "4284e27cb13c82554d08fc92e741b8ae1c126aa41c93a3060481666c36909b51"


@pytest.fixture
def store(monkeypatch, tmp_path):
    db_path = tmp_path / "cities-test.db"

    @contextmanager
    def isolated_db():
        conn = sqlite3.connect(db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    monkeypatch.setattr(db, "db", isolated_db)
    monkeypatch.setattr(db, "DB_PATH", db_path)
    monkeypatch.setattr(cities.time, "time", lambda: NOW / 1000)
    monkeypatch.setattr(cities, "CAPTURE_DIR", tmp_path / "captures")
    monkeypatch.setenv("EARTHMC_INGEST", "1")
    db.init_db()
    cities.set_key("market", KEY, "Vaicos", "test")
    return isolated_db


def sale(**changes):
    result = dict(event_id="server:1", time_ms=NOW, server="server", shop="world:1:2:3",
                  owner_uuid="00000000-0000-0000-0000-000000000001", owner_name="Vaicos",
                  city=None, player_uuid="00000000-0000-0000-0000-000000000002",
                  player_name="Steve", side="BUY", item="diamond", qty=2, price=10.0)
    result.update(changes)
    return result


def wire(body=None, market="market", timestamp=NOW, key=KEY, signature=None):
    raw = body if isinstance(body, bytes) else json.dumps(sale() if body is None else body).encode()
    timestamp = str(timestamp)
    # Independent signing implementation, as a sender would use.
    signed = hmac.new(key.encode(), timestamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return raw, {"X-Cities-Market": market, "X-Cities-Time": timestamp,
                 "X-Cities-Signature": signed if signature is None else signature,
                 "Content-Type": "application/json"}


def post(**kwargs):
    async def send():
        app = web.Application()
        cities.register_cities_routes(app)
        async with TestClient(TestServer(app)) as client:
            raw, headers = wire(**kwargs)
            async with client.post("/api/cities/sale", data=raw, headers=headers) as response:
                await response.read()
                return response.status
    return asyncio.run(send())


def rows(store, table="csn_ingest"):
    assert table in ("csn_ingest", "csn_transactions", "cities_seen", "cities_occ")
    with store() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM " + table)]


def test_known_answer_hmac():
    assert cities.signature("k", "1700000000000", b'{"a":1}') == VECTOR


def test_good_signature_books_correct_row_and_replay_is_409(store):
    assert post() == 200
    assert post() == 409
    landed = rows(store)
    assert len(landed) == 1
    row = landed[0]
    assert (row["seller"], row["actor"], row["verb"], row["qty"], row["coins_centi"]) == (
        "vaicos", "steve", "bought", 2, 1000)
    assert row["sale_date"] == "2023-11-14"
    expected = cities.parse_sale(sale())
    expected["occ"] = 1
    assert row["sig"] == csn_sig.sig_for_row(expected)
    assert row["txn_state"] == "done"
    assert row["feed_state"] == "pending"  # Existing alert consumer owns notification.
    ledger = rows(store, "csn_transactions")
    assert len(ledger) == 1
    assert (ledger[0]["seller"], ledger[0]["actor"], ledger[0]["item"], ledger[0]["coins"]) == (
        "Vaicos", "Steve", "Diamond", 10.0)


def test_sell_is_negative_owner_spend(store):
    assert post(body=sale(side="SELL")) == 200
    row = rows(store)[0]
    assert (row["verb"], row["coins_centi"]) == ("sold", -1000)


def test_identical_distinct_events_keep_occurrences(store):
    assert post() == 200
    assert post(body=sale(event_id="server:2")) == 200
    landed = rows(store)
    assert sorted(r["occ"] for r in landed) == [1, 2]
    assert len({r["sig"] for r in landed}) == 2
    assert len(rows(store, "csn_transactions")) == 2


@pytest.mark.parametrize("kwargs", [
    {"signature": "0" * 64}, {"signature": "not-hex"}, {"signature": "é" * 64},
    {"market": "unknown"}, {"timestamp": NOW - 300001},
    {"timestamp": NOW + 300001}, {"timestamp": "nonsense"},
])
def test_unauthorized_requests_do_not_ingest(store, kwargs):
    assert post(**kwargs) == 401
    assert rows(store) == []
    assert rows(store, "cities_seen") == []


@pytest.mark.parametrize("body", [
    b"not JSON", b"[]", b"{}", b"null", b"\xff",
    sale(side="INVALID"), sale(qty=0), sale(qty=True), sale(qty=1.5),
    sale(price=-1), sale(price=True), sale(price=float("nan")),
    sale(price=float("inf")), sale(time_ms="bad"), sale(time_ms=10**30),
    sale(owner_name=""), sale(city=42), sale(item=None),
])
def test_malformed_signed_body_is_400(store, body):
    assert post(body=body) == 400
    assert rows(store) == []
    assert rows(store, "cities_seen") == []


def test_signature_covers_exact_raw_bytes(store):
    raw, headers = wire()
    assert cities.receive_sale("market", str(NOW), headers["X-Cities-Signature"], raw + b" ") == 401
    assert rows(store) == []


def test_replay_scope_is_per_market(store):
    cities.set_key("other", "other-secret")
    assert post() == 200
    assert post(market="other", key="other-secret") == 200
    assert len(rows(store)) == 2


def test_shadow_captures_without_booking_and_live_can_replay(store, monkeypatch):
    monkeypatch.delenv("EARTHMC_INGEST")  # Defaults to shadow, just like EarthMC.
    assert post() == 200
    assert post() == 409
    assert rows(store) == []
    assert rows(store, "cities_occ") == []
    captures = list(cities.CAPTURE_DIR.glob("*.jsonl"))
    assert len(captures) == 1
    assert json.loads(captures[0].read_text(encoding="utf-8")) == sale()
    monkeypatch.setenv("EARTHMC_INGEST", "1")
    assert post() == 200
    assert rows(store)[0]["occ"] == 1


def test_key_management_masks_rotates_and_removes(store):
    assert cities.list_keys()[0]["api_key"] == cities.mask_key(KEY)
    assert KEY not in repr(cities.list_keys())
    cities.set_key("market", "replacement-secret")
    assert post() == 401
    assert post(key="replacement-secret") == 200
    assert cities.remove_key("market") is True
    assert cities.remove_key("market") is False
    assert cities.list_keys() == []
    assert post(key="replacement-secret", body=sale(event_id="server:2")) == 401


@pytest.mark.parametrize("after_ingest", [False, True])
def test_retry_after_failure_reuses_reserved_signature(store, monkeypatch, after_ingest):
    real_ingest = db.add_csn_transactions_detailed

    def failing(market, batch):
        if after_ingest:
            real_ingest(market, batch)
        raise RuntimeError("simulated interruption")

    monkeypatch.setattr(db, "add_csn_transactions_detailed", failing)
    assert post() == 500
    assert rows(store, "cities_seen")[0]["delivered"] == 0
    monkeypatch.setattr(db, "add_csn_transactions_detailed", real_ingest)
    assert post() == 200
    assert post() == 409
    assert len(rows(store)) == len(rows(store, "csn_transactions")) == 1
    assert rows(store)[0]["occ"] == 1


@pytest.mark.parametrize("offset", [-300000, 300000])
def test_five_minute_boundary_is_accepted(store, offset):
    assert post(timestamp=NOW + offset) == 200
    assert len(rows(store)) == 1


def test_authentication_failure_does_not_log_credentials(store, caplog):
    bad_signature = "a" * 64
    assert post(signature=bad_signature) == 401
    assert KEY not in caplog.text
    assert bad_signature not in caplog.text


WEB_TOKEN = "abcdefghijklmnopqrstuvwxyz0123456789ABCDE_FG"


def webview(**changes):
    value = dict(token=WEB_TOKEN, owner_uuid=sale()["owner_uuid"], owner_name="Vaicos",
                 server="cities", time_ms=NOW,
                 shops=[dict(shop="world:1:2:3", item="diamond", side="BUY", price=10.0,
                             stock=1, city=None, qty=2)],
                 sales=[dict(time_ms=NOW, item="diamond", qty=2, price=10.0,
                             side="BUY", buyer="Steve")])
    value.update(changes)
    return value


def web_post(**kwargs):
    async def send():
        app = web.Application()
        cities.register_cities_routes(app)
        async with TestClient(TestServer(app)) as client:
            raw, headers = wire(**kwargs)
            response = await client.post("/api/cities/webview", data=raw, headers=headers)
            await response.read()
            return response.status
    return asyncio.run(send())


def web_get(token=WEB_TOKEN):
    async def get():
        app = web.Application()
        cities.register_cities_routes(app)
        async with TestClient(TestServer(app)) as client:
            response = await client.get("/shops/" + token)
            return response.status, await response.text(), dict(response.headers)
    return asyncio.run(get())


def test_webview_known_answer_hmac():
    raw = (b'{"token":"abcdefghijklmnopqrstuvwxyz0123456789ABCDE_FG",'
           b'"owner_uuid":"00000000-0000-0000-0000-000000000001",'
           b'"owner_name":"Vaicos","server":"cities","time_ms":1700000000000,"shops":[],"sales":[]}')
    assert cities.signature("k", str(NOW), raw) == "450325e9298f1d0fd4bddb5cf4c50ced0e969999aa8937b4599414a050b2b969"


def test_webview_post_renders_stock_sales_and_bare_page(store, caplog):
    assert web_post(body=webview()) == 200
    status, html, headers = web_get()
    assert status == 200
    for text in ("Vaicos", "Diamond", "1 · Low stock", "Steve", "10.00 per 2", "Recent sales",
                 'class="topbar"', 'class="wordmark">Abex Tech'):
        assert text in html
    markup = html.split("<body>", 1)[1]
    for forbidden in ("Inventory", "Ledger", "Orders", "Teams", "Liabilities", "Investor",
                      "Hub", "Markets", "Sign in", "<nav", 'id="navtree"'):
        assert forbidden not in markup
    assert "per 1 items" not in html and "per 2 items" not in html
    assert WEB_TOKEN not in html
    assert WEB_TOKEN not in caplog.text
    assert headers["Cache-Control"] == "no-store"
    assert headers["Referrer-Policy"] == "no-referrer"
    with store() as conn:
        row = dict(conn.execute("SELECT * FROM cities_webviews").fetchone())
        assert WEB_TOKEN not in repr(row)
        assert row["token_hash"] == hashlib.sha256(WEB_TOKEN.encode()).hexdigest()
        assert row["expires_ms"] == NOW + 86_400_000
        assert "token" not in json.loads(row["snapshot_json"])
    assert rows(store) == []  # Snapshots never book trades.


@pytest.mark.parametrize("kwargs", [
    {"signature": "0" * 64}, {"signature": "bad"}, {"market": "unknown"},
    {"timestamp": NOW - 300001}, {"timestamp": NOW + 300001},
])
def test_webview_auth_failure(store, kwargs):
    assert web_post(body=webview(), **kwargs) == 401
    assert web_get()[0] == 404


@pytest.mark.parametrize("body", [
    b"bad JSON", [], {}, webview(token="short"), webview(owner_uuid="bad"),
    webview(time_ms=NOW - 300001), webview(shops={}), webview(sales=[{}]),
    webview(shops=[dict(shop="world:1:2:3", item="diamond", side="BUY", price=float("nan"), stock=1, city=None)]),
    webview(shops=[dict(shop="world:1:2:3", item="diamond", side="BUY", price=1, stock=True, city=None)]),
    webview(sales=webview()["sales"] * 51),
])
def test_webview_bad_body_is_400(store, body):
    assert web_post(body=body) == 400
    assert web_get()[0] == 404


def test_webview_unknown_and_expired_are_identical_plain_404(store, monkeypatch):
    missing = web_get("unknown_token_01234567890")
    assert missing[0:2] == (404, "Not found")
    assert web_post(body=webview()) == 200
    monkeypatch.setattr(cities.time, "time", lambda: (NOW + 86_400_000) / 1000)
    expired = web_get()
    assert expired[0:2] == missing[0:2]
    assert expired[2]["Content-Type"].startswith("text/plain")


def test_webview_second_snapshot_revokes_first_and_older_delivery_cannot_replace(store):
    assert web_post(body=webview()) == 200
    token2 = "second_private_token_0123456789"
    assert web_post(body=webview(token=token2, time_ms=NOW + 1, shops=[], sales=[])) == 200
    assert web_get()[0] == 404
    status, html, _ = web_get(token2)
    assert status == 200
    assert "No shops yet." in html and "No sales yet." in html
    assert "<tbody>" not in html
    assert web_post(body=webview()) == 400
    with store() as conn:
        assert conn.execute("SELECT count(*) FROM cities_webviews").fetchone()[0] == 1


def test_webview_replay_does_not_extend_expiry(store, monkeypatch):
    assert web_post(body=webview()) == 200
    monkeypatch.setattr(cities.time, "time", lambda: (NOW + 1000) / 1000)
    assert web_post(body=webview()) == 200
    with store() as conn:
        assert conn.execute("SELECT expires_ms FROM cities_webviews").fetchone()[0] == NOW + 86_400_000


def test_webview_escapes_names_and_shows_unknown_stock(store):
    body = webview(owner_name="<script>alert(1)</script>")
    body["shops"][0].update(stock=None, city="<b>City</b>")
    body["sales"][0]["buyer"] = "<img src=x onerror=alert(1)>"
    assert web_post(body=body) == 200
    status, html, _ = web_get()
    assert status == 200
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "&lt;b&gt;City&lt;/b&gt;" in html
    assert "<img src=x" not in html
    assert "Unknown (unloaded)" in html


def test_webview_replacement_is_scoped_to_owner(store):
    assert web_post(body=webview()) == 200
    token2 = "other_owner_private_token_0123456789"
    assert web_post(body=webview(token=token2, owner_uuid=sale()["player_uuid"], owner_name="Alex")) == 200
    assert web_get()[0] == 200
    assert "Alex" in web_get(token2)[1]
    with store() as conn:
        assert conn.execute("SELECT count(*) FROM cities_webviews").fetchone()[0] == 2


@pytest.mark.parametrize("reverse", [False, True])
def test_webview_combines_sides_and_keeps_distinct_shops(store, reverse):
    offers = [
        dict(shop="world:10:-59:4", item="diamond", city="Spawn", stock=1,
             side="BUY", price=10, qty=2),
        dict(shop="world:10:-59:4", item="diamond", city="Spawn", stock=1,
             side="SELL", price=3, qty=1),
        dict(shop="world:11:-59:4", item="diamond", city=None, stock=0,
             side="SELL", price=0, qty=2),
        dict(shop="world:12:-59:4", item="iron_ingot", city=None, stock=None,
             side="BUY", price=5, qty=1),
    ]
    if reverse:
        offers.reverse()
    assert web_post(body=webview(shops=offers)) == 200
    status, html, _ = web_get()
    assert status == 200
    shop_table = html.split('<table aria-label="Shops">', 1)[1].split('</table>', 1)[0]
    assert re.findall(r'<th\b[^>]*>(.*?)</th>', shop_table) == [
        "Item", "Where", "City", "Buy price", "Sell price", "Stock"]
    table_body = shop_table.split('<tbody>', 1)[1].split('</tbody>', 1)[0]
    cells = [re.findall(r'<td[^>]*>(.*?)</td>', row)
             for row in re.findall(r'<tr>(.*?)</tr>', table_body)]
    assert len(cells) == 3
    by_location = {row[1]: row for row in cells}
    assert by_location["world 10, -59, 4"] == [
        "Diamond", "world 10, -59, 4", "Spawn", "10.00 per 2", "3.00 each", "1 · Low stock"]
    assert by_location["world 11, -59, 4"][3:] == ["-", "0.00 per 2", "0"]
    assert by_location["world 12, -59, 4"][3:] == ["5.00 each", "-", "Unknown (unloaded)"]
    assert shop_table.count("Low stock") == 1
    assert html.index('</table>') < html.index('<h2>Recent sales</h2>')
