"""Owner management on the web: live stock ticks, Remove shop, read-only depot section."""
import json
import uuid

import pytest  # noqa: F401  (without it conftest treats a test that takes fixtures as a script)
from mcbot import cities
from .test_cities_feed import store, webview, web_post, web_get, WEB_TOKEN, NOW  # noqa: F401
from .test_cities_edits import form, edit, poll, ack, request


def remove_form(**changes):
    value = dict(csrf=cities.csrf_for(WEB_TOKEN), edit_id=str(uuid.uuid4()),
                 shop="world:1:2:3", item="diamond", confirm="remove")
    value.update(changes)
    return value


def remove(values=None, token=WEB_TOKEN):
    return request("POST", "/shops/" + token + "/remove", data=values or remove_form())


# ---- live stock ------------------------------------------------------------------------

def tick(stock, dt, **extra):
    snap = webview(time_ms=NOW + dt, **extra)
    snap["shops"][0]["stock"] = stock
    return snap


def test_same_link_tick_updates_stock_without_renewing_the_link(store):
    assert web_post(body=webview()) == 200
    with store() as conn:
        before = conn.execute("SELECT expires_ms FROM cities_webviews").fetchone()[0]
    assert web_post(body=tick(37, 30_000), timestamp=NOW + 30_000) == 200
    assert ">37<" in web_get()[1]
    with store() as conn:
        assert conn.execute("SELECT expires_ms FROM cities_webviews").fetchone()[0] == before


def test_tick_is_idempotent_and_an_older_tick_cannot_overwrite(store):
    assert web_post(body=tick(5, 0)) == 200
    assert web_post(body=tick(40, 60_000), timestamp=NOW + 60_000) == 200
    assert web_post(body=tick(9, 30_000), timestamp=NOW + 30_000) == 200   # late, ignored
    assert web_post(body=tick(40, 60_000), timestamp=NOW + 60_000) == 200  # exact replay
    page = web_get()[1]
    assert ">40<" in page and ">9<" not in page


def test_other_owner_cannot_take_over_a_link_by_reusing_its_token(store):
    assert web_post(body=webview()) == 200
    other = tick(1, 10_000)
    other["owner_uuid"] = "00000000-0000-0000-0000-000000000009"
    assert web_post(body=other, timestamp=NOW + 10_000) == 400
    assert "Vaicos" in web_get()[1]


def test_page_shows_when_stock_was_last_updated(store):
    from datetime import datetime, timezone
    assert web_post(body=tick(3, 90_000), timestamp=NOW + 90_000) == 200
    page = web_get()[1]
    assert "Stock updated" in page
    assert datetime.fromtimestamp((NOW + 90_000) / 1000, timezone.utc).strftime("%H:%M:%S") in page


def test_page_refreshes_itself_so_stock_stays_live(store):
    assert web_post(body=webview()) == 200
    assert "location.reload" in web_get()[1]


# ---- remove ---------------------------------------------------------------------------

def test_remove_button_asks_for_confirmation_on_the_page(store):
    assert web_post(body=webview()) == 200
    page = web_get()[1]
    assert f'action="/shops/{WEB_TOKEN}/remove"' in page
    assert "stops selling" in page and "chest" in page
    assert 'name="confirm"' in page
    assert "Yes, remove this shop" in page


def test_remove_needs_confirm_csrf_and_an_owned_shop(store):
    snap = webview()
    snap["shops"].append(dict(snap["shops"][0], shop="world:4:2:3", city="City",
                              owner_uuid="00000000-0000-0000-0000-000000000002"))
    assert web_post(body=snap) == 200
    status, text = remove(remove_form(confirm=""))
    assert status == 400 and "confirm" in text.lower()
    assert remove(remove_form(csrf="bad"))[0] == 403
    assert remove(remove_form(shop="world:99:2:3"))[0] == 403
    assert remove(remove_form(shop="world:4:2:3"))[0] == 403
    assert remove(token="missing_token_01234567890")[0] == 404
    assert json.loads(poll()[1])["edits"] == []


def test_confirmed_remove_reaches_the_plugin_and_can_never_look_like_a_price_edit(store):
    assert web_post(body=webview()) == 200
    values = remove_form()
    assert remove(values)[0] == 303
    assert remove(values)[0] == 303                       # same form twice: still one edit
    pending = json.loads(poll()[1])["edits"]
    assert len(pending) == 1
    e = pending[0]
    assert e["action"] == "remove" and e["shop"] == "world:1:2:3" and e["item"] == "diamond"
    # An older plugin that ignores `action` sees no enabled side and refuses it; it cannot reprice.
    assert e["buy"] < 0 and e["sell"] < 0
    assert "Removing" in web_get()[1]
    assert edit(form()) == 409                            # one pending change per shop


def test_normal_edits_carry_action_edit(store):
    assert web_post(body=webview()) == 200
    assert edit() == 303
    assert json.loads(poll()[1])["edits"][0]["action"] == "edit"


def test_applied_remove_hides_the_shop_and_blocks_further_edits(store):
    assert web_post(body=webview()) == 200
    values = remove_form()
    assert remove(values)[0] == 303
    assert ack(values["edit_id"], reason="Shop removed.") == 200
    assert "No shops yet" in web_get()[1]
    assert edit(form()) == 403


def test_refused_remove_keeps_the_shop_and_shows_why(store):
    assert web_post(body=webview()) == 200
    values = remove_form()
    assert remove(values)[0] == 303
    assert ack(values["edit_id"], ok=False, reason="Chunk not loaded.") == 200
    page = web_get()[1]
    assert "Chunk not loaded." in page and "Diamond" in page
    assert remove()[0] == 303                             # can try again


def test_a_fresh_snapshot_after_the_removal_is_the_truth_again(store):
    assert web_post(body=webview()) == 200
    values = remove_form()
    assert remove(values)[0] == 303
    assert ack(values["edit_id"]) == 200
    assert web_post(body=tick(8, 120_000), timestamp=NOW + 120_000) == 200
    assert "Diamond" in web_get()[1]


# ---- depot ----------------------------------------------------------------------------

DEPOT = dict(
    stock=[dict(depot="world:10:64:10", city="Nova", item="oak_log", count=640),
           dict(depot="world:10:64:10", city="Nova", item="iron_ingot", count=12)],
    supplied=[dict(depot="world:10:64:10", item="oak_log", count=128)],
    payouts=[dict(time_ms=NOW - 5000, depot="world:10:64:10", item="oak_log", qty=16,
                  coins=24.5, role="supplier")])


def test_depot_section_is_read_only_and_lists_stock_supplies_and_payouts(store):
    assert web_post(body=webview(depot=DEPOT)) == 200
    page = web_get()[1]
    assert "<h2>Depot</h2>" in page
    for text in ("Oak Log", "640", "Iron Ingot", "128", "24.50", "Nova"):
        assert text in page
    assert "Depot stock" in page and "My supplies" in page and "My payouts" in page
    section = page[page.index("<h2>Depot</h2>"):page.index("<h2>Recent sales</h2>")]
    assert "<form" not in section and "<input" not in section


def test_no_depot_data_means_no_depot_section(store):
    assert web_post(body=webview()) == 200
    assert "Depot" not in web_get()[1]


def test_empty_depot_lists_say_so(store):
    assert web_post(body=webview(depot=dict(stock=[], supplied=[], payouts=[]))) == 200
    page = web_get()[1]
    assert "<h2>Depot</h2>" in page and "Nothing in your depots." in page


def test_depot_values_are_escaped(store):
    d = json.loads(json.dumps(DEPOT))
    d["stock"][0]["city"] = "<script>alert(1)</script>"
    assert web_post(body=webview(depot=d)) == 200
    page = web_get()[1]
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page


def test_bad_depot_data_is_refused_and_stores_nothing(store):
    stock_row = dict(depot="d", city=None, item="x", count=1)
    for bad in (dict(stock=[dict(stock_row, count=-1)], supplied=[], payouts=[]),
                dict(stock=[], supplied=[], payouts=[dict(time_ms=NOW, depot="d", item="x", qty=1,
                                                          coins=1, role="boss")]),
                dict(stock="no", supplied=[], payouts=[]),
                dict(stock=[stock_row] * 501, supplied=[], payouts=[]),
                dict(supplied=[], payouts=[])):
        assert web_post(body=webview(depot=bad)) == 400
    assert web_get()[0] == 404


# ---- stock endpoint and shop name/description -------------------------------------------

def test_stock_endpoint_returns_current_stock_and_404_for_unknown_link(store):
    assert web_post(body=tick(37, 0)) == 200
    status, text = request("GET", "/shops/" + WEB_TOKEN + "/stock")
    data = json.loads(text)
    assert status == 200 and data["time_ms"] == NOW
    assert data["shops"] == [dict(shop="world:1:2:3", stock=37, qty=2, buys=True)]
    assert request("GET", "/shops/unknown_token_0123456789/stock")[0] == 404
    assert 'data-stock-shop="world:1:2:3"' in web_get()[1]


def labelled(**extra):
    snap = webview()
    snap["shops"][0].update(owner_uuid=snap["owner_uuid"], **extra)
    return snap


def test_name_fields_only_when_the_plugin_sends_names(store):
    assert web_post(body=labelled()) == 200
    assert 'name="name"' not in web_get()[1]


def test_name_and_description_shown_edited_and_sent_to_the_plugin(store):
    assert web_post(body=labelled(name="Gem shop", description="Open daily")) == 200
    page = web_get()[1]
    assert 'name="name" maxlength="32" value="Gem shop"' in page and "Open daily" in page
    assert edit(form(name=" New   name ", description="Two  words")) == 303
    sent = json.loads(poll()[1])["edits"][0]
    assert sent["name"] == "New name" and sent["description"] == "Two words"


def test_label_limits_and_form_without_labels_leaves_them_alone(store):
    assert web_post(body=labelled(name="a")) == 200
    for bad in (dict(name="x" * 33), dict(description="y" * 121), dict(name="§4red"), dict(name="<b>")):
        assert edit(form(**bad)) == 400
    assert edit(form()) == 303
    sent = json.loads(poll()[1])["edits"][0]
    assert sent["name"] is None and sent["description"] is None
