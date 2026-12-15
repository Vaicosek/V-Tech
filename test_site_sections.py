"""Section trimming: pure policy, HTTP boundary, and the real sales shell."""
import asyncio
import re

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer, make_mocked_request

import site_sections as sections


@pytest.fixture(autouse=True)
def trim(monkeypatch):
    monkeypatch.setenv("SITE_SECTIONS", "sales")
    import abex_live
    monkeypatch.setattr(abex_live, "nav_counts", lambda *a: {})


def test_paths():
    assert sections.section_of("/ledger") == "ledger"
    assert sections.is_hidden("/ledger")
    assert sections.section_of("/ledgerx") is None
    assert sections.is_hidden("/hub")
    assert sections.section_of("/hub/") == "hub"
    assert sections.section_of("/hub/login") == "signin"
    assert sections.section_of("/hub/markets") == "markets"
    assert sections.section_of("/hub/unknown") is None
    assert sections.section_of("/sales/vtech") == "sales"
    assert sections.is_hidden("/terms")
    for path in ("/sales/vtech", "/static/x.css", "/ops/status", "/api/cities/feed", "/ledgerx"):
        assert not sections.is_hidden(path)


@pytest.mark.parametrize("value", [None, "", "   "])
def test_untrimmed(monkeypatch, tmp_path, value):
    monkeypatch.chdir(tmp_path)  # no channel_ids.json or file configuration
    if value is None:
        monkeypatch.delenv("SITE_SECTIONS", raising=False)
    else:
        monkeypatch.setenv("SITE_SECTIONS", value)
    assert sections.enabled() is None
    assert not sections.is_hidden("/ledger")
    assert not sections.nav_key_hidden("hub")


def test_parse_at_call_time(monkeypatch):
    monkeypatch.setenv("SITE_SECTIONS", " Sales , TERMS ")
    assert sections.enabled() == {"sales", "terms"}
    monkeypatch.setenv("SITE_SECTIONS", "ledger")
    assert not sections.is_hidden("/ledger")
    assert sections.is_hidden("/sales/vtech")


@pytest.mark.parametrize("key,section", [
    ("markets.inventory", "inventory"), ("exchange.stocks", "exchange"),
    ("stocks", "exchange"), ("orders", "orders"), ("mine.report", "mine"),
])
def test_child_keys(monkeypatch, key, section):
    assert sections.nav_key_hidden(key)
    monkeypatch.setenv("SITE_SECTIONS", section)
    assert not sections.nav_key_hidden(key)
    assert not sections.nav_key_hidden("unknown")


def test_middleware(monkeypatch):
    from Restocker_web import make_site_sections_mw

    async def proof():
        async def ok(request):
            return web.Response(text="ok")
        app = web.Application(middlewares=[make_site_sections_mw()])
        for path in ("/ledger", "/api/liabilities", "/sales/vtech", "/ops/status", "/"):
            app.router.add_route("*", path, ok)
        async with TestClient(TestServer(app)) as client:
            for path in ("/ledger", "/"):
                for method in ("GET", "HEAD"):
                    response = await client.request(method, path, allow_redirects=False)
                    assert response.status == 302
                    assert response.headers["Location"] == "/sales/vtech"
            for method, path in (("GET", "/api/liabilities"), ("POST", "/ledger"), ("POST", "/")):
                response = await client.request(method, path, allow_redirects=False)
                assert response.status == 404
                assert await response.json() == {"error": "not found"}
            for path in ("/sales/vtech", "/ops/status"):
                assert (await client.get(path)).status == 200
            monkeypatch.delenv("SITE_SECTIONS", raising=False)
            assert (await client.get("/ledger")).status == 200
    asyncio.run(proof())


def test_nav(monkeypatch):
    import abex_shell
    keys = {"hub", "banking", "exchange", "markets", "work", "auctions", "lands", "mine", "messages", "history"}
    row, strip = abex_shell.nav_parts("sales", False)
    assert 'data-k="sales"' in row and 'aria-current="page"' in row
    assert 'href="/sales/vtech"' in row and "V Tech sales" in row
    assert not keys.intersection(re.findall(r'data-k="([^"]+)"', row))
    assert not strip
    monkeypatch.delenv("SITE_SECTIONS", raising=False)
    row, _ = abex_shell.nav_parts("sales", False)
    assert keys <= set(re.findall(r'data-k="([^"]+)"', row))
    assert 'data-k="sales"' not in row


def test_tabs_and_signin():
    import hub_web
    assert hub_web.nav_subs("markets.ledger") is None
    html = hub_web.page("V Tech", "sales", None, None, "<p>Sales</p>")
    assert "Sign in" not in html
    assert 'class="strip-wrap"' not in html  # no empty band where the Sign in row was


def test_sales_handler_reskins(monkeypatch):
    import Restocker_db as db
    import Restocker_web as rw
    import hub_web
    import market_sales_web as sales
    monkeypatch.setattr(db, "get_market", lambda mid: {"name": "V Tech"}, raising=False)
    monkeypatch.setattr(rw, "_earnings_hidden", lambda mid: False)
    monkeypatch.setattr(rw, "_require_owner", lambda *a: False)
    monkeypatch.setattr(rw, "_ownerinfo", lambda request: {})
    monkeypatch.setattr(hub_web, "current_user", lambda request: None)
    monkeypatch.setattr(sales, "load", lambda *a, **k: {"tot": {"n": 0}, "days": 30})
    request = make_mocked_request("GET", "/sales/vtech", match_info={"market": "vtech"})
    html = asyncio.run(sales.handle(request)).text
    assert '__NAV__' not in html
    assert 'data-k="sales"' in html
    assert 'aria-current="page"' in html
    # While only the tracker is up the site is V Tech's: wordmark, tab title and footer say V Tech.
    assert '<title>V Tech</title>' in html
    assert '<span class="wordmark">V Tech</span>' in html
    foot = html[html.index('<footer class="sitefoot">'):]
    assert "V Tech neither sells nor redeems" in foot
    assert "Abex Tech" not in html
    assert "Sign in" not in html
    # The tracker links to nothing that is hidden: no nav, tab, sign-in or footer link to a hidden page.
    hrefs = set(re.findall(r'href="([^"#][^"]*)"', html))
    assert not [h for h in hrefs if h.startswith("/") and sections.is_hidden(h)], hrefs
    assert 'href="/terms"' not in html


def test_terms_link_comes_back(monkeypatch):
    import abex_shell
    assert 'href="/terms"' not in abex_shell._footer_html()
    monkeypatch.setenv("SITE_SECTIONS", "sales,terms")
    assert 'href="/terms"' in abex_shell._footer_html()


def test_full_site_keeps_abex_tech(monkeypatch):
    import abex_shell
    assert sections.brand() == "V Tech"
    monkeypatch.delenv("SITE_SECTIONS", raising=False)
    assert sections.brand() == "Abex Tech"
    html = abex_shell.render("ledger", "<p>x</p>", title="Ledger")
    assert "<title>Ledger &middot; Abex Tech</title>" in html
    assert '<span class="wordmark">Abex Tech</span>' in html
    assert "Abex Tech neither sells nor redeems" in abex_shell._footer_html()


def test_all_prefix_boundaries():
    for section, prefixes in sections.SECTIONS.items():
        for prefix in prefixes:
            base = prefix.rstrip("/")
            assert sections.section_of(base) == section
            assert sections.section_of(base + "/") == section
            assert sections.section_of(base + "/detail") == (None if base == "/hub" else section)
            assert sections.section_of(base + "x") is None


def test_partial_children(monkeypatch):
    import abex_shell
    import hub_web
    monkeypatch.setenv("SITE_SECTIONS", "markets,inventory")
    assert hub_web.nav_subs("markets.inventory") == {
        "markets": [("markets.inventory", "Inventory", "/inventory", "")]}
    _, strip = abex_shell.nav_parts("markets.inventory", False,
                                    subs=hub_web.nav_subs("markets.inventory"))
    assert 'data-k="markets.inventory"' in strip
    assert 'data-k="markets.ledger"' not in strip
    monkeypatch.setenv("SITE_SECTIONS", "terms")
    row, _ = abex_shell.nav_parts("sales", False)
    assert 'data-k="sales"' not in row


def test_unknown_market_is_a_page_inside_the_site(monkeypatch):
    import Restocker_db as db
    import Restocker_web as rw
    import hub_web
    import market_sales_web as sales
    monkeypatch.setattr(db, "get_market", lambda mid: None, raising=False)
    monkeypatch.setattr(db, "get_markets", lambda: {}, raising=False)
    monkeypatch.setattr(rw, "_ownerinfo", lambda request: {})
    monkeypatch.setattr(hub_web, "current_user", lambda request: None)
    request = make_mocked_request("GET", "/sales/nope", match_info={"market": "nope"})
    response = asyncio.run(sales.handle(request))
    assert response.status == 404
    assert response.content_type == "text/html"
    assert "No market &lsquo;nope&rsquo;" in response.text or "No market 'nope'" in response.text
    assert '<span class="wordmark">V Tech</span>' in response.text
    assert "href=\"/sales/vtech\"" in response.text or "href='/sales/vtech'" in response.text
