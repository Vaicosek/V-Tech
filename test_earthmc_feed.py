"""earthmc_feed: SSE framing, event parsing, occ minting, shadow/ingest gating."""
import json
import sqlite3

import pytest

import earthmc_feed as emc


def frame(etype, payload, eid=None, envelope=False):
    if envelope:
        return {"event": "message", "data": json.dumps({"type": etype, "data": payload}),
                "id": eid}
    return {"event": etype, "data": json.dumps(payload), "id": eid}


# ── SSE framing ─────────────────────────────────────────────────────────────
def test_sse_split_across_chunks_and_comments():
    p = emc.SSEParser()
    assert p.feed(":keepalive\n\nevent: ShopSoldItem\nid: 7\nda") == []
    out = p.feed('ta: {"a":1}\n\n')
    assert out == [{"event": "ShopSoldItem", "data": '{"a":1}', "id": "7"}]
    assert p.last_id == "7"


def test_sse_multiline_data_and_crlf():
    out = emc.SSEParser().feed("data: a\r\ndata: b\r\n\r\n")
    assert out[0]["data"] == "a\nb" and out[0]["event"] == "message"


# ── parsing ─────────────────────────────────────────────────────────────────
def test_sold_item_is_customer_bought_income():
    r = emc.parse_shop_event(frame("ShopSoldItem",
        {"item": "DIAMOND", "amount": 64, "total": 320, "customer": "Steve"}), "Vaicos")
    assert (r["verb"], r["coins_str"], r["qty"], r["seller"], r["actor"]) == \
        ("bought", "320.00", 64, "Vaicos", "Steve")
    assert r["item"] == "Diamond" and r["_price_basis"] == "total"


def test_bought_item_is_negative_spend():
    r = emc.parse_shop_event(frame("ShopBoughtItem",
        {"material": "minecraft:oak_log", "quantity": 32, "price": 0.5,
         "player": {"name": "alex"}}, envelope=True), "Vaicos")
    assert r["verb"] == "sold" and r["coins_str"] == "-16.00"
    assert r["item"] == "Oak Log" and r["actor"] == "alex"
    assert "assumed per piece" in r["_price_basis"]


def test_non_sale_and_junk_are_ignored():
    assert emc.parse_shop_event(frame("ShopOutOfStock", {"item": "X"}), "o") is None
    assert emc.parse_shop_event({"event": "ShopSoldItem", "data": "not json"}, "o") is None
    assert emc.parse_shop_event(frame("ShopSoldItem", {"item": "X"}), "o") is None


def test_epoch_ms_timestamp_sets_sale_date():
    r = emc.parse_shop_event(frame("ShopSoldItem",
        {"item": "X", "amount": 1, "total": 1, "timestamp": 1788000000000}), "o")
    assert r["sale_date"] == "2026-08-29"


def test_mask_key_never_shows_middle():
    assert emc.mask_key("abcd1234efgh5678") == "abcd…78"
    assert emc.mask_key("short") == "••••"


# ── occ + replay ────────────────────────────────────────────────────────────
@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    emc.init_schema(c)
    return c


def test_identical_sales_get_distinct_occ(conn):
    import csn_sig
    f = frame("ShopSoldItem", {"item": "DIAMOND", "amount": 1, "total": 5, "customer": "S"})
    a = emc.assign_occ(conn, "m", emc.parse_shop_event(f, "O"))
    b = emc.assign_occ(conn, "m", emc.parse_shop_event(f, "O"))
    assert (a["occ"], b["occ"]) == (1, 2)
    assert csn_sig.sig_for_row(a) != csn_sig.sig_for_row(b)


def test_replayed_event_id_is_caught(conn):
    assert emc._already_seen(conn, "m", "e1") is False
    assert emc._already_seen(conn, "m", "e1") is True
    assert emc._already_seen(conn, "m", None) is False


# ── gating ──────────────────────────────────────────────────────────────────
def test_shadow_mode_does_not_book(monkeypatch, tmp_path):
    monkeypatch.setenv("EARTHMC_INGEST", "0")
    monkeypatch.setattr(emc, "CAPTURE_DIR", tmp_path)
    monkeypatch.setattr(emc, "_mark", lambda *a, **k: None)
    booked = []
    import types, sys
    monkeypatch.setitem(sys.modules, "Restocker_db", types.SimpleNamespace(
        add_csn_transactions_detailed=lambda m, rows: booked.append(rows) or (1, rows)))
    r = emc.handle_frame("m", "O", frame("ShopSoldItem",
                         {"item": "X", "amount": 1, "total": 2, "customer": "S"}))
    assert r is not None and booked == []
    assert len(list(tmp_path.glob("m-*.jsonl"))) == 1
