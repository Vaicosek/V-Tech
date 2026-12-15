"""Post new Cities sales from the web server's read-only ledger."""
import asyncio
from contextlib import closing
import logging
import os
from pathlib import Path
import sqlite3

import discord
from discord.ext import commands, tasks

import Restocker_db as db

log = logging.getLogger(__name__)
DB_PATH = Path(__file__).resolve().parents[1] / "mcbot.db"
CURSOR_KEY = "CITIES_SALES_ROWID"


def _query(path, sql, parameters=()):
    path = Path(path)
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in conn.execute(sql, parameters)]
        except sqlite3.OperationalError as exc:
            if "no such table: shop_sales" in str(exc):
                return []
            raise


def fetch_rows(path, cursor):
    """Read at most 20 new rows in delivery order; never create the database."""
    return _query(path, "SELECT rowid, buyer, qty, item, price, server_id FROM shop_sales "
                       "WHERE rowid > ? ORDER BY rowid LIMIT 20", (cursor,))


def latest_rowid(path):
    rows = _query(path, "SELECT COALESCE(MAX(rowid), 0) AS latest FROM shop_sales")
    return rows[0]["latest"] if rows else 0


def format_line(row):
    text = (f'{row["buyer"]} bought {row["qty"]} '
            f'{row["item"].removeprefix("minecraft:")} for {row["price"]:g}')
    if row.get("server_id"):
        text += f' at {row["server_id"]}'
    return discord.utils.escape_markdown(text)[:1900]


class CitiesSales(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.poll.start()

    def cog_unload(self):
        self.poll.cancel()

    async def tick(self):
        cursor = db.get_config(CURSOR_KEY)
        if cursor is None:
            latest = await asyncio.to_thread(latest_rowid, DB_PATH)
            db.set_config(CURSOR_KEY, str(latest))
            return
        channel_id = db.get_config("SALES_CHANNEL_ID", os.environ.get("SALES_CHANNEL_ID", "0"))
        try:
            channel_id = int(channel_id or 0)
        except (TypeError, ValueError):
            log.warning("Invalid SALES_CHANNEL_ID")
            return
        if not channel_id:
            return
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            return
        rows = await asyncio.to_thread(fetch_rows, DB_PATH, int(cursor))
        for row in rows:
            try:
                await channel.send(format_line(row), allowed_mentions=discord.AllowedMentions.none())
            except Exception:
                log.error("Cities sale delivery failed; will retry next tick")
                return
            db.set_config(CURSOR_KEY, str(row["rowid"]))

    @tasks.loop(seconds=30)
    async def poll(self):
        try:
            await self.tick()
        except Exception:
            log.error("Cities sale polling failed; will retry next tick")

    @poll.before_loop
    async def before_poll(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(CitiesSales(bot))
