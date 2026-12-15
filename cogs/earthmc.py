"""/earthmc — register a market owner's EarthMC API key and run the shop-sale streams.

Each key only sees its owner's shops (same scope as /csn on Stoneworks), so a market
is fed by the key of the player whose shops it is. Keys are secrets: every reply is
ephemeral and shows the key masked. Pipeline and shadow mode: see earthmc_feed.
"""
import asyncio
import sys

import discord
from discord import app_commands
from discord.ext import commands

import earthmc_feed as emc

core = sys.modules.get("Restocker_main") or sys.modules["__main__"]
is_manager = core.is_manager
_market_autocomplete = core._market_autocomplete
log = core.log


class EarthMCCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._stop = asyncio.Event()
        self._tasks: dict = {}
        self._session = None
        self._startup_task = None

    async def cog_load(self):
        import aiohttp
        self._session = aiohttp.ClientSession()
        # Extensions load before bot.start(), while bot.loop is still unavailable.
        self._startup_task = asyncio.create_task(self._start_all())

    async def cog_unload(self):
        self._stop.set()
        # Stop startup first so it cannot add streams while we are unloading.
        if self._startup_task is not None:
            self._startup_task.cancel()
            await asyncio.gather(self._startup_task, return_exceptions=True)
        tasks = list(self._tasks.values())
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def _start_all(self):
        try:
            rows = await asyncio.to_thread(emc.list_keys)
        except Exception as exc:
            log.warning("[earthmc] could not read keys: %s", exc)
            return
        for r in rows:
            self._start(r)
        if rows:
            log.info("[earthmc] %d stream(s) started (%s)", len(rows),
                     "INGEST" if emc.ingest_enabled() else "shadow")

    def _start(self, r: dict):
        old = self._tasks.pop(r["market_id"], None)
        if old:
            old.cancel()
        self._tasks[r["market_id"]] = asyncio.create_task(emc.stream_market(
            self._session, r["market_id"], r["api_key"], r["owner_ign"], self._stop))

    group = app_commands.Group(name="earthmc", description="EarthMC shop feed")

    @group.command(name="key", description="Register the EarthMC API key that feeds a market")
    @app_commands.describe(market="Market id", api_key="From /api key create on EarthMC",
                           owner_ign="Your EarthMC name (the shop owner)")
    @app_commands.autocomplete(market=_market_autocomplete)
    async def key(self, interaction: discord.Interaction, market: str,
                  api_key: str, owner_ign: str):
        if not is_manager(interaction):
            await interaction.response.send_message("Managers only.", ephemeral=True)
            return
        await asyncio.to_thread(emc.set_key, market, api_key, owner_ign,
                                str(interaction.user.id))
        self._start({"market_id": market, "api_key": api_key.strip(),
                     "owner_ign": owner_ign.strip()})
        await interaction.response.send_message(
            f"`{market}` ← EarthMC key {emc.mask_key(api_key)} ({owner_ign}), stream started.",
            ephemeral=True)

    @group.command(name="remove", description="Stop a market's EarthMC feed and forget its key")
    @app_commands.autocomplete(market=_market_autocomplete)
    async def remove(self, interaction: discord.Interaction, market: str):
        if not is_manager(interaction):
            await interaction.response.send_message("Managers only.", ephemeral=True)
            return
        t = self._tasks.pop(market, None)
        if t:
            t.cancel()
        gone = await asyncio.to_thread(emc.remove_key, market)
        await interaction.response.send_message(
            f"`{market}` feed removed." if gone else f"`{market}` had no key.", ephemeral=True)

    @group.command(name="status", description="EarthMC feeds: last event and last error")
    async def status(self, interaction: discord.Interaction):
        if not is_manager(interaction):
            await interaction.response.send_message("Managers only.", ephemeral=True)
            return
        rows = await asyncio.to_thread(emc.list_keys)
        if not rows:
            await interaction.response.send_message("No EarthMC feeds.", ephemeral=True)
            return
        mode = "booking" if emc.ingest_enabled() else "shadow (captured, not booked)"
        lines = [f"Mode: {mode}"]
        for r in rows:
            live = r["market_id"] in self._tasks and not self._tasks[r["market_id"]].done()
            lines.append(f"`{r['market_id']}` {'●' if live else '○'} "
                         f"last sale {r['last_event_at'] or '—'}"
                         + (f" · {r['last_error']}" if r["last_error"] else ""))
        await interaction.response.send_message("\n".join(lines), ephemeral=True)


async def setup(bot):
    await bot.add_cog(EarthMCCog(bot))
