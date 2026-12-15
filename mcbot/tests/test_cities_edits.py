"""Exercise actual HTTP forms, signed poll/ack and durable replay/expiry."""
import asyncio
import json
import re
import uuid

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from mcbot import cities
from .test_cities_feed import store, wire, webview, web_post, web_get, WEB_TOKEN, NOW, KEY


def form(**changes):
    value = dict(csrf=cities.csrf_for(WEB_TOKEN), edit_id=str(uuid.uuid4()),
                 shop="world:1:2:3", item="diamond", qty="3", buy="12.50", sell="4")
    value.update(changes)
    return value


def request(method, path, **kwargs):
    async def send():
        app = web.Application()
        cities.register_cities_routes(app)
        async with TestClient(TestServer(app)) as client:
            response = await client.request(method, path, allow_redirects=False, **kwargs)
            return response.status, await response.text()
    return asyncio.run(send())


def edit(values=None, token=WEB_TOKEN):
    return request("POST", "/shops/" + token + "/edit", data=values or form())[0]


def poll(server="cities", **changes):
    raw, headers = wire(body=("pending\n" + server).encode(), **changes)
    return request("GET", "/api/cities/pending?server=" + server, headers=headers)


def ack(edit_id, **changes):
    body = dict(edit_id=edit_id, server="cities", ok=True, reason="Shop and sign updated.")
    body.update(changes)
    raw, headers = wire(body=body)
    return request("POST", "/api/cities/edit_ack", data=raw, headers=headers)[0]


def test_owner_csrf_and_token_boundaries(store):
    snapshot = webview()
    snapshot["shops"].append(dict(snapshot["shops"][0], shop="world:4:2:3", city="City",
                                   owner_uuid="00000000-0000-0000-0000-000000000002"))
    assert web_post(body=snapshot) == 200
    assert edit(token="missing_token_01234567890") == 404
    assert edit(form(csrf="bad")) == 403
    assert edit(form(csrf="é")) == 403
    assert edit(form(shop="world:99:2:3")) == 403
    assert edit(form(shop="world:4:2:3")) == 403
    assert edit() == 303
    pending = json.loads(poll()[1])["edits"]
    assert len(pending) == 1
    assert pending[0]["owner_uuid"] == snapshot["owner_uuid"]
    assert pending[0]["server"] == "cities"
    assert pending[0]["qty"] == 3
    assert json.loads(poll("other")[1])["edits"] == []
    assert poll(signature="0" * 64)[0] == 401
    # Server is part of the signed input, not merely a query filter.
    _, headers = wire(body=b"pending\ncities")
    assert request("GET", "/api/cities/pending?server=other", headers=headers)[0] == 401


@pytest.mark.parametrize("changes", [
    dict(qty="0"), dict(qty="65"), dict(qty="1.5"), dict(qty="true"), dict(qty="9" * 10000),
    dict(buy="NaN"), dict(buy="Infinity"), dict(buy="-2"), dict(buy="1000001"),
    dict(buy="0.001"), dict(sell="bad"), dict(buy="-", sell="-"), dict(edit_id="bad"),
])
def test_validation_has_no_side_effect(store, changes):
    assert web_post(body=webview()) == 200
    assert edit(form(**changes)) == 400
    assert json.loads(poll()[1])["edits"] == []


def test_http_lifecycle_form_replay_and_immutable_ack(store):
    assert web_post(body=webview()) == 200
    page = web_get()[1]
    assert 'method="post"' in page
    values = form(edit_id=re.search(r'name="edit_id" value="([^"]+)"', page)[1])
    assert edit(values) == 303
    assert edit(values) == 303
    assert edit(dict(values, buy="99")) == 409
    assert edit() == 409
    assert "pending" in web_get()[1]
    first = json.loads(poll()[1])["edits"]
    assert first == json.loads(poll()[1])["edits"]  # Delivery is not acknowledgement.
    assert ack(values["edit_id"], server="other") == 404
    raw, headers = wire(body=dict(edit_id=values["edit_id"], server="cities", ok=True, reason=""), signature="0"*64)
    assert request("POST", "/api/cities/edit_ack", data=raw, headers=headers)[0] == 401
    assert ack(values["edit_id"]) == 200
    assert ack(values["edit_id"], ok=False, reason="late replay") == 200
    assert json.loads(poll()[1])["edits"] == []
    assert "applied: Shop and sign updated." in web_get()[1]
    assert "12.50 per 3" in web_get()[1]
    assert "late replay" not in web_get()[1]
    assert edit(values) == 303  # A consumed form cannot enqueue again.
    values2 = form(buy="-", sell="0")
    assert edit(values2) == 303
    assert ack(values2["edit_id"], ok=False, reason="<b>Shop owner changed.</b>") == 200
    assert "refused: &lt;b&gt;Shop owner changed.&lt;/b&gt;" in web_get()[1]
    assert web_get()[1].count('<details open data-reopen="true">') == 1
    assert "12.50 per 3" in web_get()[1]  # A refused edit cannot revert the last confirmed price.


def test_expiry_and_late_ack(store, monkeypatch):
    assert web_post(body=webview()) == 200
    values = form()
    assert edit(values) == 303
    monkeypatch.setattr(cities.time, "time", lambda: (NOW + cities.WEBVIEW_TTL_MS) / 1000)
    assert cities.pending_edits("market", "cities") == []
    assert cities.acknowledge_edit("market", dict(edit_id=values["edit_id"], server="cities", ok=True, reason="")) == 200
    with store() as conn:
        assert conn.execute("SELECT status FROM cities_edits").fetchone()[0] == "applied"
    assert edit(values) == 404


def test_edit_scope_survives_new_link_and_market_cannot_ack_other_market(store):
    assert web_post(body=webview()) == 200
    values = form()
    assert edit(values) == 303
    assert cities.acknowledge_edit("other", dict(edit_id=values["edit_id"], server="cities", ok=True, reason="")) == 404
    token2 = "replacement_token_01234567890"
    assert web_post(body=webview(token=token2, time_ms=NOW + 1)) == 200
    assert edit(values) == 404
    assert "pending" in web_get(token2)[1]


def test_python_http_to_java_shop_and_sign_round_trip(store, tmp_path):
    import os
    import shutil
    from pathlib import Path
    plugin = Path(__file__).resolve().parents[3] / "LandsGovernance"
    classpath_file = plugin / "build" / "shop-edit-classpath.txt"
    java_home = os.environ.get("JAVA_HOME", "C:/work/tools/jdk25/jdk-25.0.4.1+1")
    java = str(Path(java_home) / "bin" / ("java.exe" if os.name == "nt" else "java"))
    if not Path(java).exists():
        java = shutil.which("java")
    if not classpath_file.exists() or not java:
        pytest.skip("Run LandsGovernance ./gradlew build with Java 25 first (writes harness classpath)")
    import subprocess
    try:
        banner = subprocess.run([java, "-version"], capture_output=True, text=True, timeout=30).stderr
        major = int(re.search(r'version "(\d+)', banner).group(1))
    except Exception:
        major = 0
    if major < 25:   # the harness classes are compiled for Java 25; an older JRE cannot load them
        pytest.skip(f"needs Java 25 (set JAVA_HOME); found {major or 'none'}")
    snapshot = webview()
    snapshot["shops"][0]["shop"] = "world:3:64:10"
    assert web_post(body=snapshot) == 200

    async def run():
        app = web.Application()
        cities.register_cities_routes(app)
        async with TestClient(TestServer(app)) as client:
            page = await (await client.get("/shops/" + WEB_TOKEN)).text()
            values = form(shop="world:3:64:10", edit_id=re.search(r'name="edit_id" value="([^"]+)"',page)[1])
            response = await client.post("/shops/" + WEB_TOKEN + "/edit", data=values, allow_redirects=False)
            assert response.status == 303
            output = tmp_path / "java-shop-result.json"
            options = {"creationflags": 0x08000000} if os.name == "nt" else {}
            process = await asyncio.create_subprocess_exec(java, "-cp", classpath_file.read_text(),
                "dev.abex.gov.bukkit.ShopEditHarness", str(client.make_url("/api/cities/sale")),
                str(output), str(NOW), snapshot["owner_uuid"], cwd=plugin,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, **options)
            try:
                stdout, _ = await asyncio.wait_for(process.communicate(), timeout=60)
            except TimeoutError:
                process.kill()  # Only this owned process handle/PID.
                await process.wait()
                raise
            assert process.returncode == 0, stdout.decode(errors="replace")
            assert json.loads(output.read_text()) == dict(qty=3, buy=12.5, sell=4.0,
                sign_qty="3 diamond", sign_prices="B 12.5 S 4.0")
            assert cities.pending_edits("market", "cities") == []
            page = await (await client.get("/shops/" + WEB_TOKEN)).text()
            assert "applied: Shop and sign updated." in page
    asyncio.run(run())


def test_item_is_required_and_carried_by_form_and_queue(store):
    assert web_post(body=webview()) == 200
    assert 'name="item" value="diamond"' in web_get()[1]
    missing = form()
    del missing["item"]
    assert edit(missing) == 403
    assert edit(form(item="dirt")) == 403
    values = form()
    assert edit(values) == 303
    assert json.loads(poll()[1])["edits"][0]["item"] == "diamond"


@pytest.mark.parametrize("ok", [True, False])
def test_first_late_ack_wins(store, monkeypatch, ok):
    assert web_post(body=webview()) == 200
    values = form()
    assert edit(values) == 303
    monkeypatch.setattr(cities.time, "time", lambda: (NOW + cities.WEBVIEW_TTL_MS) / 1000)
    assert cities.pending_edits("market", "cities") == []
    body = dict(edit_id=values["edit_id"], server="cities", ok=ok, reason="first answer")
    assert cities.acknowledge_edit("market", body) == 200
    assert cities.acknowledge_edit("market", dict(body, ok=not ok, reason="replay")) == 200
    with store() as conn:
        row = conn.execute("SELECT status, reason FROM cities_edits").fetchone()
    assert tuple(row) == ("applied" if ok else "refused", "first answer")


def test_rate_limit_per_link_and_hour_with_replay(store, monkeypatch):
    assert web_post(body=webview()) == 200
    for _ in range(30):
        values = form()
        assert edit(values) == 303
        assert ack(values["edit_id"]) == 200
    assert edit(values) == 303
    status, message = request("POST", "/shops/" + WEB_TOKEN + "/edit", data=form())
    assert status == 429
    assert "30" in message and "hour" in message
    token2 = "replacement_token_01234567890"
    assert web_post(body=webview(token=token2, time_ms=NOW + 1)) == 200
    assert edit(form(csrf=cities.csrf_for(token2)), token=token2) == 303


def test_rate_limit_resets_after_hour(store, monkeypatch):
    assert web_post(body=webview()) == 200
    for _ in range(30):
        values = form()
        assert edit(values) == 303
        assert ack(values["edit_id"]) == 200
    monkeypatch.setattr(cities.time, "time", lambda: (NOW + 3600000) / 1000)
    assert cities.queue_edit(WEB_TOKEN, form()) == 303


@pytest.mark.parametrize("answer", [True, False, None])
def test_purge_one_week_after_end(store, monkeypatch, answer):
    assert web_post(body=webview()) == 200
    values = form()
    assert edit(values) == 303
    end = NOW + (cities.WEBVIEW_TTL_MS if answer is None else 1000)
    monkeypatch.setattr(cities.time, "time", lambda: end / 1000)
    if answer is not None:
        assert cities.acknowledge_edit("market", dict(edit_id=values["edit_id"], server="cities", ok=answer, reason="")) == 200
    week = 7 * 24 * 60 * 60 * 1000
    monkeypatch.setattr(cities.time, "time", lambda: (end + week - 1) / 1000)
    cities.pending_edits("market", "cities")
    with store() as conn:
        assert conn.execute("SELECT COUNT(*) FROM cities_edits").fetchone()[0] == 1
    monkeypatch.setattr(cities.time, "time", lambda: (end + week) / 1000)
    cities.pending_edits("market", "cities")
    with store() as conn:
        assert conn.execute("SELECT COUNT(*) FROM cities_edits").fetchone()[0] == 0


def test_legacy_schema_migrates_and_refuses_itemless_edit(store):
    with store() as conn:
        conn.execute("DROP TABLE cities_edits")
        conn.executescript(cities.SCHEMA)
        conn.execute("INSERT INTO cities_edits (edit_id, market_id, server, owner_uuid, shop, qty, buy, sell, created_ms, expires_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     ("legacy", "market", "cities", "owner", "world:1:2:3", 1, 1, -1, NOW, NOW + cities.WEBVIEW_TTL_MS))
    assert cities.pending_edits("market", "cities") == []
    with store() as conn:
        row = conn.execute("SELECT status, reason FROM cities_edits").fetchone()
    assert row[0] == "refused"
    assert "item" in row[1]


def test_other_item_edit_does_not_change_display(store):
    snapshot = webview()
    assert web_post(body=snapshot) == 200
    values = form()
    assert edit(values) == 303
    with store() as conn:
        conn.execute("UPDATE cities_edits SET item='dirt'")
    assert ack(values["edit_id"]) == 200
    saved, expires = cities.get_webview(WEB_TOKEN)
    assert len(saved["shops"]) == 1
    assert saved["shops"][0]["item"] == "diamond"
    assert saved["shops"][0]["price"] == 10.0
    assert saved["shops"][0]["qty"] == 2
    from mcbot.web import render_cities_shops
    page = render_cities_shops(saved, expires, WEB_TOKEN)
    assert 'name="buy" value="12.5"' not in page
    assert "applied: Shop and sign updated." not in page


def test_late_ack_retention_starts_at_answer(store, monkeypatch):
    assert web_post(body=webview()) == 200
    values = form()
    assert edit(values) == 303
    end = NOW + cities.WEBVIEW_TTL_MS + 1000
    monkeypatch.setattr(cities.time, "time", lambda: end / 1000)
    assert cities.acknowledge_edit("market", dict(edit_id=values["edit_id"], server="cities", ok=True, reason="late")) == 200
    monkeypatch.setattr(cities.time, "time", lambda: (end + 7 * cities.WEBVIEW_TTL_MS - 1) / 1000)
    cities.pending_edits("market", "cities")
    with store() as conn:
        assert conn.execute("SELECT COUNT(*) FROM cities_edits").fetchone()[0] == 1


@pytest.mark.parametrize("off", ["buy", "sell"])
@pytest.mark.parametrize("posted_price", ["99", "bad", None])
def test_unchecked_side_overrides_price_without_javascript(store, off, posted_price):
    assert web_post(body=webview()) == 200
    on = "sell" if off == "buy" else "buy"
    values = form(side_controls="1", **{on + "_enabled": "1"})
    if posted_price is None:
        del values[off]
    else:
        values[off] = posted_price
    assert edit(values) == 303
    queued = json.loads(poll()[1])["edits"][0]
    assert queued[off] == -1
    assert queued[on] == float(values[on])


@pytest.mark.parametrize("modern", [False, True])
def test_dash_and_legacy_forms_remain_supported(store, modern):
    assert web_post(body=webview()) == 200
    values = form(buy="-", sell="0")
    if modern:
        values.update(side_controls="1", buy_enabled="1", sell_enabled="1")
    assert edit(values) == 303
    queued = json.loads(poll()[1])["edits"][0]
    assert queued["buy"] == -1 and queued["sell"] == 0


def test_both_unchecked_refused_and_form_reopened(store):
    assert web_post(body=webview()) == 200
    status, page = request("POST", "/shops/" + WEB_TOKEN + "/edit",
                           data=form(side_controls="1"))
    assert status == 400
    assert "Keep at least one side on." in page
    assert 'data-item="Diamond">Nothing is for sale</p>' in page
    assert '<details open data-reopen="true">' in page
    assert 'name="buy" value=""' in page and 'name="sell" value=""' in page
    assert json.loads(poll()[1])["edits"] == []


@pytest.mark.parametrize("empty", ["buy", "sell"])
def test_checked_empty_price_keeps_form_and_message(store, empty):
    assert web_post(body=webview()) == 200
    values = form(side_controls="1", buy_enabled="1", sell_enabled="1", qty="17",
                  **{empty: ""})
    status, page = request("POST", "/shops/" + WEB_TOKEN + "/edit", data=values)
    assert status == 400
    assert "Enter a price for Customer" in page
    assert '<details open data-reopen="true">' in page
    for name in ("qty", "buy", "sell", "edit_id", "item"):
        assert f'name="{name}" value="{values[name]}"' in page
    for name in ("buy", "sell"):
        assert f'name="{name}_enabled" value="1" checked' in page
    assert json.loads(poll()[1])["edits"] == []


def test_shop_details_group_both_sides_and_explain_switches(store):
    snapshot = webview()
    first = snapshot["shops"][0]
    snapshot["shops"].append(dict(first, side="SELL", price=4))
    snapshot["shops"].append(dict(first, shop="world:4:2:3"))
    assert web_post(body=snapshot) == 200
    page = web_get()[1]
    assert page.count('<details>') == 2
    assert '<details open' not in page
    assert 'details.open = true' not in page
    assert 'details::details-content' not in page
    assert 'summary{display:none}' not in page
    assert page.count('</details>') == 4  # per shop: Edit + Remove shop
    assert page.count('name="side_controls" value="1"') == 2
    assert "Uncheck Customer buys or Customer sells to turn that side off." in page
    assert "Type -" not in page


def test_failed_form_escapes_typed_prices(store):
    assert web_post(body=webview()) == 200
    status, page = request("POST", "/shops/" + WEB_TOKEN + "/edit",
                           data=form(buy='"<img src=x>'))
    assert status == 400
    assert '<img src=x>' not in page
    assert 'value="&quot;&lt;img src=x&gt;"' in page


@pytest.mark.parametrize("side, off", [("BUY", "Not buying"), ("SELL", "Not selling")])
def test_off_side_readout_and_saved_sentence(store, side, off):
    snapshot = webview()
    snapshot["shops"][0]["side"] = side
    assert web_post(body=snapshot) == 200
    page = web_get()[1]
    cells = re.search(r'<table aria-label="Shops">.*?<tbody><tr>(.*?)</tr>', page, re.S)[1]
    cells = re.findall(r'<td[^>]*>(.*?)</td>', cells, re.S)
    assert cells[4 if side == "BUY" else 3] == f'<span class="shop-off">{off}</span>'
    sentence = re.search(r'<p class="shop-sentence"[^>]*>(.*?)</p>', page)[1]
    assert sentence == ("Customer pays 10 for 2 Diamond." if side == "BUY"
                        else "Customer gets 10 for 2.")


def test_sentence_has_both_sides_and_escapes_item_data():
    from html import escape
    from mcbot.web import render_cities_shops
    snapshot = webview()
    first = snapshot["shops"][0]
    first.update(item='minecraft:oak_log"<img src=x>&', qty=16, price=10, owner_uuid=snapshot["owner_uuid"])
    snapshot["shops"].append(dict(first, side="SELL", price=4))
    page = render_cities_shops(snapshot, NOW + 10000, WEB_TOKEN)
    name = escape(first["item"].removeprefix("minecraft:").replace("_", " ").title(), quote=True)
    assert f'data-item="{name}">Customer pays 10 for 16 {name}. Customer gets 4 for 16.</p>' in page
    assert '<Img Src=X>' not in page
    assert 'sentence.textContent =' in page
    assert 'innerHTML' not in page


def test_only_failed_shop_reopens(store):
    snapshot = webview()
    snapshot["shops"].append(dict(snapshot["shops"][0], shop="world:4:2:3"))
    assert web_post(body=snapshot) == 200
    status, page = request("POST", "/shops/" + WEB_TOKEN + "/edit", data=form(qty="0"))
    assert status == 400
    assert page.count('<details open data-reopen="true">') == 1
    assert page.count('<details>') == 1
    assert page.count('</details>') == 4  # per shop: Edit + Remove shop


def test_queued_edit_is_dropped_when_a_newer_snapshot_shows_the_owner_lost_the_shop(store):
    assert web_post(body=webview()) == 200
    assert edit() == 303
    lost = webview(time_ms=NOW + 1000, shops=[])
    assert web_post(body=lost, timestamp=NOW + 1000) == 200
    assert json.loads(poll()[1])["edits"] == []
    with cities._db() as conn:
        row = conn.execute("SELECT status, reason FROM cities_edits").fetchone()
    assert row[0] == "refused" and "no longer" in row[1]


def test_queued_edit_still_ships_while_the_newer_snapshot_keeps_the_shop(store):
    assert web_post(body=webview()) == 200
    assert edit() == 303
    assert web_post(body=webview(time_ms=NOW + 1000), timestamp=NOW + 1000) == 200
    assert len(json.loads(poll()[1])["edits"]) == 1


def test_an_older_snapshot_does_not_cancel_an_edit(store):
    assert web_post(body=webview(time_ms=NOW - 5000), timestamp=NOW) == 200
    assert edit() == 303
    assert len(json.loads(poll()[1])["edits"]) == 1
