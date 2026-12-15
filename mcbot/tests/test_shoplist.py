"""mcbot side (the live receiver, owns /api/cities): public shop list pushed by the Cities plugin (POST /api/cities/shoplist) and read by the V Tech site.

Wire (fixed with Code): {server, time_ms, shops:[{shop, owner_name, city|null, item, qty, buy|null, sell|null,
stock|null, unlimited?:true}]}, full list each time, max 2000 rows, no uuid, no token.
"""
import asyncio

import pytest  # noqa: F401  (conftest treats a test that takes fixtures as a script without it)
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from mcbot import cities
from .test_cities_feed import store, wire, NOW  # noqa: F401


def shop(**changes):
    row = dict(shop="world:1:2:3", owner_name="Vaicos", city=None, item="oak_log", qty=16, buy=7.0, sell=4.0,
               stock=640)
    row.update(changes)
    return row


def body(shops=None, dt=0, **changes):
    value = dict(server="cities", time_ms=NOW + dt, shops=[shop()] if shops is None else shops)
    value.update(changes)
    return value


def push(payload, **kwargs):
    async def send():
        app = web.Application()
        cities.register_cities_routes(app)
        async with TestClient(TestServer(app)) as client:
            raw, headers = wire(payload, **kwargs)
            response = await client.post("/api/cities/shoplist", data=raw, headers=headers)
            await response.read()
            return response.status
    return asyncio.run(send())


def listed(market="market"):
    return cities.get_shoplist(market)


def test_signed_list_is_stored_and_readable(store):
    assert push(body()) == 200
    shops = listed()
    assert [(s["shop"], s["owner_name"], s["item"], s["buy"], s["sell"], s["stock"]) for s in shops] == [
        ("world:1:2:3", "Vaicos", "oak_log", 7.0, 4.0, 640)]


@pytest.mark.parametrize("kwargs", [dict(signature="0" * 64), dict(key="other"), dict(market="nobody"),
                                    dict(timestamp=NOW - 400_000)])
def test_unauthorized_pushes_store_nothing(store, kwargs):
    assert push(body(), **kwargs) == 401
    assert listed() == []


def test_newer_full_list_replaces_the_old_one(store):
    assert push(body([shop(), shop(shop="world:4:5:6", item="diamond")])) == 200
    assert push(body([shop(item="iron_ingot")], dt=60_000), timestamp=NOW + 60_000) == 200
    assert [s["item"] for s in listed()] == ["iron_ingot"]


def test_older_or_equal_push_changes_nothing(store):
    assert push(body([shop(item="iron_ingot")], dt=60_000), timestamp=NOW + 60_000) == 200
    assert push(body([shop(item="oak_log")], dt=0)) == 200
    assert push(body([shop(item="oak_log")], dt=60_000), timestamp=NOW + 60_000) == 200
    assert [s["item"] for s in listed()] == ["iron_ingot"]


def test_an_empty_list_clears_the_shops(store):
    assert push(body()) == 200
    assert push(body([], dt=1000), timestamp=NOW + 1000) == 200
    assert listed() == []


def test_two_servers_keep_separate_lists(store):
    assert push(body(server="a")) == 200
    assert push(body([shop(item="diamond")], server="b")) == 200
    assert sorted(s["item"] for s in listed()) == ["diamond", "oak_log"]
    assert push(body([], server="a", dt=1000), timestamp=NOW + 1000) == 200
    assert [s["item"] for s in listed()] == ["diamond"]


def test_other_markets_do_not_see_it(store):
    assert push(body()) == 200
    assert listed("someone-else") == []


def test_optional_sides_stock_and_unlimited(store):
    assert push(body([shop(buy=None, stock=None), shop(shop="world:9:9:9", owner_name="SERVER", unlimited=True,
                                                       sell=None, stock=None, city="Nova")])) == 200
    a, b = sorted(listed(), key=lambda s: s["shop"])
    assert a["buy"] is None and a["stock"] is None and a["unlimited"] is False
    assert b["unlimited"] is True and b["owner_name"] == "SERVER" and b["city"] == "Nova"


BAD = [
    b"not json", [], {}, body(shops={}), body(shops="x"), body(time_ms="now"), body(time_ms=NOW - 300_001),
    body([shop(shop="not a key")]), body([shop(item="Oak Log!")]), body([shop(owner_name="")]),
    body([shop(qty=0)]), body([shop(buy=-1.0)]), body([shop(buy=float("nan"))]), body([shop(stock=-1)]),
    body([shop(stock=True)]), body([shop(buy=None, sell=None)]), body([shop()] * 2001), body([shop(unlimited="yes")]),
    body([shop(owner_uuid="00000000-0000-0000-0000-000000000001")]),   # a uuid is never accepted
]


@pytest.mark.parametrize("payload", BAD)
def test_bad_lists_are_400_and_store_nothing(store, payload):
    assert push(payload) == 400
    assert listed() == []


def test_a_bad_push_does_not_wipe_the_good_list(store):
    assert push(body()) == 200
    assert push(body([shop(qty=0)], dt=1000), timestamp=NOW + 1000) == 400
    assert len(listed()) == 1


def test_public_read_endpoint_lists_shops_without_secrets(store):
    assert push(body([shop(), shop(shop="world:4:5:6", item="diamond", owner_name="Mira")])) == 200

    async def get(query):
        app = web.Application()
        cities.register_cities_routes(app)
        async with TestClient(TestServer(app)) as client:
            response = await client.get("/api/cities/shoplist" + query)
            return response.status, await response.text()
    import json
    status, text = asyncio.run(get("?market=market"))
    data = json.loads(text)
    assert status == 200 and sorted(s["item"] for s in data["shops"]) == ["diamond", "oak_log"]
    assert "uuid" not in text and "token" not in text
    assert json.loads(asyncio.run(get("?market=other"))[1])["shops"] == []
    assert asyncio.run(get("?market=bad%20id"))[0] == 400
