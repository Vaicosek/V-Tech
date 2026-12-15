"""Offline Cities sale delivery tests; never import Restocker_main."""
import asyncio
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest

@pytest.fixture
def sales(tmp_path):
    path = tmp_path / "mcbot.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE shop_sales (buyer TEXT, qty INTEGER, item TEXT, price REAL, server_id TEXT)")
        conn.executemany("INSERT INTO shop_sales VALUES (?, ?, ?, ?, ?)",
                         [("buyer", 2, "minecraft:diamond", 12.5, "earth")] * 25)
    return path


def test_read_only_fetch_and_format(sales, tmp_path):
    from cogs.cities_sales import fetch_rows, latest_rowid, format_line
    before = sales.read_bytes()
    rows = fetch_rows(sales, 2)
    assert len(rows) == 20
    assert [r["rowid"] for r in rows] == list(range(3, 23))
    assert latest_rowid(sales) == 25
    assert format_line(rows[0]) == "buyer bought 2 diamond for 12.5 at earth"
    assert format_line(dict(rows[0], server_id="")) == "buyer bought 2 diamond for 12.5"
    assert "\\*" in format_line(dict(rows[0], buyer="*name*"))
    assert len(format_line(dict(rows[0], buyer="x" * 3000))) == 1900
    assert sales.read_bytes() == before
    missing = tmp_path / "missing.db"
    assert fetch_rows(missing, 0) == [] and latest_rowid(missing) == 0
    assert not missing.exists()
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    assert fetch_rows(empty, 0) == [] and latest_rowid(empty) == 0


def test_cursor_first_run_retry_and_channel_override(sales, monkeypatch):
    from cogs import cities_sales as mod
    config = {}
    monkeypatch.setattr(mod, "DB_PATH", sales)
    monkeypatch.setattr(mod.db, "get_config", lambda k, default=None: config.get(k, default))
    monkeypatch.setattr(mod.db, "set_config", lambda k, v: config.update({k: str(v)}))
    monkeypatch.setenv("SALES_CHANNEL_ID", "123")
    channel = SimpleNamespace(send=AsyncMock())
    bot = SimpleNamespace(get_channel=lambda ident: channel if ident == 123 else None)
    cog = mod.CitiesSales(bot)
    async def check():
        await cog.tick()
        assert config["CITIES_SALES_ROWID"] == "25"
        channel.send.assert_not_awaited()
        config["CITIES_SALES_ROWID"] = "0"
        channel.send.side_effect = [None, RuntimeError("offline")]
        await cog.tick()
        assert config["CITIES_SALES_ROWID"] == "1"
        channel.send.side_effect = None
        channel.send.reset_mock()
        await cog.tick()
        assert config["CITIES_SALES_ROWID"] == "21"
        assert channel.send.await_count == 20
        mentions = channel.send.call_args.kwargs["allowed_mentions"]
        assert not mentions.everyone and not mentions.users and not mentions.roles
        config["SALES_CHANNEL_ID"] = "0"
        channel.send.reset_mock()
        await cog.tick()
        channel.send.assert_not_awaited()
        assert config["CITIES_SALES_ROWID"] == "21"
    asyncio.run(check())


def test_cog_registered():
    from pathlib import Path
    assert '"cogs.cities_sales"' in Path("Restocker_main.py").read_text(encoding="utf-8")
