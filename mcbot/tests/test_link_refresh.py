"""Shop web link lifetime: an owner who keeps using the page keeps the link, up to a hard cap."""
import pytest  # noqa: F401
from mcbot import cities
from .test_cities_feed import store, webview, web_post, web_get, WEB_TOKEN, NOW  # noqa: F401

DAY = 86_400_000


def at(monkeypatch, ms):
    monkeypatch.setattr(cities.time, "time", lambda: ms / 1000)


def test_viewing_the_page_slides_the_expiry_forward(store, monkeypatch):
    assert web_post(body=webview()) == 200
    at(monkeypatch, NOW + 20 * 3_600_000)           # 20 h in: still valid
    assert web_get()[0] == 200
    at(monkeypatch, NOW + 40 * 3_600_000)           # 40 h after creation, 20 h after the last view
    assert web_get()[0] == 200


def test_a_link_nobody_uses_still_expires_after_24h(store, monkeypatch):
    assert web_post(body=webview()) == 200
    at(monkeypatch, NOW + DAY)
    assert web_get()[0] == 404


def test_the_link_dies_after_the_hard_cap_even_if_used_every_day(store, monkeypatch):
    assert web_post(body=webview()) == 200
    for step in range(1, 8):
        at(monkeypatch, NOW + step * 23 * 3_600_000)      # a visit every 23 h for ~6 days
        assert web_get()[0] == 200
    at(monkeypatch, NOW + cities.WEBVIEW_MAX_LIFE_MS - 1000)
    assert web_get()[0] == 200   # the last visit still lands inside the cap
    at(monkeypatch, NOW + cities.WEBVIEW_MAX_LIFE_MS + 1000)
    assert web_get()[0] == 404


def test_snapshot_pushes_after_expiry_do_not_resurrect_the_link(store, monkeypatch):
    assert web_post(body=webview()) == 200
    at(monkeypatch, NOW + 2 * DAY)
    assert web_get()[0] == 404
    snap = webview(time_ms=NOW + 2 * DAY)
    assert web_post(body=snap, timestamp=NOW + 2 * DAY) == 200   # the plugin keeps pushing for 7 days
    assert web_get()[0] == 404


def test_a_new_shop_web_command_makes_a_fresh_link_after_expiry(store, monkeypatch):
    assert web_post(body=webview()) == 200
    at(monkeypatch, NOW + 2 * DAY)
    new = "brand_new_private_token_0123456789"
    assert web_post(body=webview(token=new, time_ms=NOW + 2 * DAY), timestamp=NOW + 2 * DAY) == 200
    assert web_get(new)[0] == 200
