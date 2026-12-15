"""Cities HTTP server and local error notifications."""
import asyncio
import logging
import os
import time
from aiohttp import web
from . import cities, db
from .web import _handle_ops, proxy_core

log = logging.getLogger("mcbot")


class Notifier:
    def __init__(self):
        self.alert_times = {}

    async def alert(self, kind):
        now = time.monotonic()
        if now - self.alert_times.get(kind, -float("inf")) < 60:
            return
        self.alert_times[kind] = now
        log.error("%s", kind)

    async def sale(self, body):
        return


def create_app(bot=None):
    @web.middleware
    async def errors(request, handler):
        try:
            response = await handler(request)
        except web.HTTPException:
            raise
        except Exception:
            if bot:
                await bot.alert("HTTP handler failed")
            return web.Response(text="Unavailable", status=500)
        if bot and response.status >= 400 and response.status != 409 and request.path.startswith("/api/cities/"):
            await bot.alert(f"Cities feed failure ({response.status})")
        elif bot and response.status >= 500:
            await bot.alert("HTTP handler failed")
        return response
    app = web.Application(middlewares=[errors])
    if bot:
        app["sale_callback"] = bot.sale
    cities.register_cities_routes(app)
    app.router.add_route("*", "/ops/{tail:.*}", _handle_ops)
    async def health(request):
        return web.Response(text="ok")
    async def home(request):
        return web.Response(text="Cities server bot")
    app.router.add_get("/health", health)
    if "core" in {b.strip().lower() for b in os.environ.get("RUN_ALL_BOTS", "").split(",")}:
        # Reserve whole namespaces, including unknown paths/methods, for mcbot.
        async def not_found(request):
            raise web.HTTPNotFound()
        for prefix in ("/shops", "/api/cities", "/health"):
            app.router.add_route("*", prefix, not_found)
            app.router.add_route("*", prefix + "/{tail:.*}", not_found)
        app.router.add_route("*", "/ops", not_found)
        app.router.add_route("*", "/{tail:.*}", proxy_core)
    else:
        app.router.add_get("/", home)
    return app

async def main():
    log.info("server is web-only; Discord runs in core (V Tech bot)")
    db.init_db()
    bot = Notifier()
    loop = asyncio.get_running_loop()
    previous_handler = loop.get_exception_handler()
    def task_error(loop, context):
        loop.create_task(bot.alert("Background task failed"))
    loop.set_exception_handler(task_error)
    runner = web.AppRunner(create_app(bot), access_log=None)
    try:
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(os.environ.get("WEB_PORT", "9401"))).start()
        log.info("Cities web ready")
        await asyncio.Event().wait()
    finally:
        loop.set_exception_handler(previous_handler)
        await runner.cleanup()
