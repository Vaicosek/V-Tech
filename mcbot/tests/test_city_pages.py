"""Public city page /cities/<name>, fed by signed snapshots from the plugin like the shop feed."""
import asyncio

import pytest  # noqa: F401
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from mcbot import cities
from .test_cities_feed import store, wire, NOW  # noqa: F401


def city(**changes):
    value = dict(server="cities", name="Goldgate", type="city", government="republic", time_ms=NOW,
                 members=["Vaicos", "Steve"], claims=14, treasury=None,
                 shops=[dict(item="diamond", qty=2, buy=10.0, sell=3.0, owner="Vaicos")])
    value.update(changes)
    return value


def send(method, path, body=None, **kwargs):
    async def run():
        app = web.Application()
        cities.register_cities_routes(app)
        async with TestClient(TestServer(app)) as client:
            if method == "POST":
                raw, headers = wire(body=body, **kwargs)
                response = await client.post(path, data=raw, headers=headers)
            else:
                response = await client.get(path)
            return response.status, await response.text(), dict(response.headers)
    return asyncio.run(run())


def push(body=None, **kwargs):
    return send("POST", "/api/cities/citypage", city() if body is None else body, **kwargs)[0]


def page(name="goldgate"):
    return send("GET", "/cities/" + name)


def test_page_shows_type_government_members_claims_and_shops(store):
    assert push() == 200
    status, html, headers = page()
    assert status == 200
    for text in ("Goldgate", "City", "Republic", "Vaicos", "Steve", "14", "Diamond", "10.00", "3.00"):
        assert text in html
    assert "Treasury" not in html
    assert headers["Cache-Control"] == "no-cache"
    assert "V Cities" in html and "Abex Tech" not in html


def test_treasury_shows_only_when_the_city_made_it_public(store):
    assert push(city(treasury=1234.5)) == 200
    html = page()[1]
    assert "Treasury" in html and "1,234.50" in html


def test_unknown_city_is_404_and_bad_signature_is_401(store):
    assert page("nowhere")[0] == 404
    assert push(signature="0" * 64) == 401


def test_a_newer_snapshot_replaces_and_an_older_one_does_not(store):
    assert push(city(claims=14, time_ms=NOW)) == 200
    assert push(city(claims=20, time_ms=NOW + 1000), timestamp=NOW + 1000) == 200
    assert push(city(claims=5, time_ms=NOW), timestamp=NOW) == 200       # late delivery
    assert ">20<" in page()[1].replace(" ", "")


def test_gone_removes_the_page(store):
    assert push() == 200
    assert push(dict(server="cities", name="Goldgate", gone=True, time_ms=NOW + 1000), timestamp=NOW + 1000) == 200
    assert page()[0] == 404


def test_names_are_escaped_and_the_url_slug_is_safe(store):
    assert push(city(name="<b>Evil</b>", members=["<i>x</i>"])) == 200
    status, html, _ = page("b-evil-b")
    assert status == 200 and "<b>Evil" not in html and "&lt;b&gt;Evil" in html and "<i>x" not in html


def test_malformed_body_is_400(store):
    assert push(b"{not json") == 400
    assert push(city(type=5)) == 400
    assert push(city(members="Vaicos")) == 400


def test_replayed_alive_push_cannot_bring_back_a_deleted_city(store):
    assert push(city(time_ms=NOW)) == 200
    assert push(dict(server="cities", name="Goldgate", gone=True, time_ms=NOW + 1000), timestamp=NOW + 1000) == 200
    assert push(city(time_ms=NOW), timestamp=NOW) == 200               # replay of the old alive push
    assert page()[0] == 404
    assert push(city(time_ms=NOW + 1000), timestamp=NOW + 1000) == 200  # same time as the removal: still gone
    assert page()[0] == 404


def test_a_city_founded_again_after_the_removal_shows_again(store):
    assert push(dict(server="cities", name="Goldgate", gone=True, time_ms=NOW), timestamp=NOW) == 200
    assert push(city(time_ms=NOW + 5000, claims=3), timestamp=NOW + 5000) == 200
    status, html, _ = page()
    assert status == 200 and "Goldgate" in html


def test_removal_replay_and_removal_of_an_unknown_city_leave_a_tombstone(store):
    assert push(dict(server="cities", name="Goldgate", gone=True, time_ms=NOW + 1000), timestamp=NOW + 1000) == 200
    assert push(city(time_ms=NOW), timestamp=NOW) == 200
    assert page()[0] == 404


def test_development_level_shows_on_the_page_and_is_optional(store):
    assert push(city(level=4)) == 200
    html = page()[1]
    assert "Development level" in html and "4 of 5" in html
    assert push(city(name="Oldtown", level=0)) == 200
    assert "Development level" not in page("oldtown")[1]
    assert push(city(name="Badtown", level=9)) == 400


def test_buildings_market_and_trade_capital_show_on_the_page(store):
    assert push(city(level=3, trade_capital=True, market="Citizen market, 5 citizens' shops",
                     buildings=[dict(name="Town Hall", ok=True), dict(name="Harbor", ok=False)])) == 200
    html = page()[1]
    for text in ("Biggest market on the server", "Citizen market, 5 citizens&#x27; shops", "Town Hall", "Harbor (broken)"):
        assert text in html, text
    assert push(city(name="Plain")) == 200
    assert "Biggest market" not in page("plain")[1] and "Buildings" not in page("plain")[1]
