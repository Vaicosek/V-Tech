"""Start all three Abex bots inside one container.

Wisp runs a single startup command, but this deployment is three bots. This file is
that one command: it launches `run_core.py`, `run_bank.py` and `run_stakes.py` as
CHILD PROCESSES and supervises them.

## Why child processes and not one event loop

Three separate processes is a deliberate property, not an accident of how they grew
(`run_bank.py` says so in its own docstring): an unhandled exception in Stakes must
not be able to stall core's money loops. Running three `discord.Client`s in one
asyncio loop would put them back in each other's blast radius, and one bad `await`
in the least important bot could freeze the ledger. Separate processes keep the
isolation while still sharing ONE filesystem — which is the whole point of the move,
because it is what lets `bank.db` fold into `restocker.db` and turns `banking_web`'s
HTTP call into a `SELECT`.

## What it does

- Prefixes every child's output with `[core]` / `[bank]` / `[stakes]` so one console
  stays readable, unbuffered so it appears live.
- Restarts a bot that dies, with exponential backoff.
- GIVES UP on a bot that keeps dying fast (default: 5 failures inside 60s) instead of
  spinning forever — a missing token fails instantly and would otherwise flood the
  console. The other bots keep running.
- Forwards SIGTERM/SIGINT to the children so a panel Stop closes Discord connections
  cleanly rather than leaving them to time out.

## Panel settings

    APP PY FILE      run_all.py
    REQUIREMENTS     requirements.txt   (root; it is a superset of bank's and stakes')

## Env knobs (all optional)

    RUN_ALL_BOTS            core,bank,stakes   which to start — drop one until it is
                                               configured, e.g. "core,bank"
    RUN_ALL_MAX_RESTARTS    5                  rapid failures before giving up on a bot
    RUN_ALL_RESTART_WINDOW  60                 seconds that counts as "rapid"
"""
from __future__ import annotations

import os
import queue
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)

_loaded_env = set()
try:  # the panel has no shell env: read RUN_ALL_BOTS etc. from .env too
    from dotenv import load_dotenv
    before = set(os.environ)
    load_dotenv(ROOT / ".env")
    # .env.core: core's own settings (CORE_DISCORD_TOKEN, CORE_WEB_PORT, RUN_ALL_BOTS), uploaded by the
    # deploy on its own so turning core on never rewrites .env and its working Minecraft-bot token.
    load_dotenv(ROOT / ".env.core", override=True)
    _loaded_env = set(os.environ) - before
except ImportError:
    pass

BOTS = {
    "server": "run_server.py",
    "core":   "run_core.py",
    "bank":   "run_bank.py",
    "stakes": "run_stakes.py",
}


def child_env(name, wanted, environ):
    """Build isolated child settings; validate before any process is launched."""
    env = dict(environ, PYTHONUNBUFFERED="1")
    if "core" in wanted:
        core_token = env.get("CORE_DISCORD_TOKEN", "").strip()
        server_token = env.get("DISCORD_TOKEN", "").strip()
        if "server" in wanted:
            if not core_token:
                raise ValueError("core has no Discord token; set CORE_DISCORD_TOKEN")
            try:
                public = int(env.get("WEB_PORT") or "9401")
                internal = int(env.get("CORE_WEB_PORT") or "9403")
                if not (1 <= public <= 65535 and 1 <= internal <= 65535) or public == internal or internal == 9402 or public == 9402:
                    raise ValueError
            except ValueError:
                raise ValueError("WEB_PORT and CORE_WEB_PORT must be distinct valid ports") from None
            env["CORE_WEB_PORT"] = str(internal)
            if name == "core":
                env.update(WEB_PORT=str(internal), WEB_HOST="127.0.0.1", CLOUDFLARE_TUNNEL="0")
        if name == "core":
            token = core_token or (server_token if "server" not in wanted else "")
            if not token:
                raise ValueError("core has no Discord token; set CORE_DISCORD_TOKEN")
            env["DISCORD_TOKEN"] = token
    if name == "server":
        env.pop("DISCORD_TOKEN", None)
        env.pop("CORE_DISCORD_TOKEN", None)
    return env


def _env(name: str, default: str = "") -> str:
    v = os.environ.get(name)
    return v if v not in (None, "") else default


WANTED = [b.strip().lower() for b in _env("RUN_ALL_BOTS", "core,bank,stakes").split(",") if b.strip()]
MAX_RESTARTS = max(1, int(_env("RUN_ALL_MAX_RESTARTS", "5") or "5"))
WINDOW = max(5.0, float(_env("RUN_ALL_RESTART_WINDOW", "60") or "60"))

_unknown = [b for b in WANTED if b not in BOTS]
if _unknown:
    raise SystemExit(f"RUN_ALL_BOTS names an unknown bot: {', '.join(_unknown)}. "
                     f"Valid: {', '.join(BOTS)}")
if not WANTED:
    raise SystemExit("RUN_ALL_BOTS is empty — nothing to start.")

_stopping = threading.Event()
_procs: dict[str, subprocess.Popen] = {}
_gave_up: set[str] = set()
_lock = threading.RLock()
_log_lock = threading.RLock()
_started = time.time()
_starts: dict[str, float] = {}
_restarts = queue.Queue()
_wake = {name: threading.Event() for name in BOTS}
_halt = {name: threading.Event() for name in BOTS}


def say(tag: str, msg: str) -> None:
    line = f"[{tag}] {msg}"
    with _log_lock:
        print(line, flush=True)
        try:
            path = ROOT / "logs/console.log"
            path.parent.mkdir(parents=True, exist_ok=True)
            data = (line + "\n").encode("utf-8", "replace")
            if path.exists() and path.stat().st_size + len(data) > 5 * 1024 * 1024:
                os.replace(path, path.with_name("console.log.1"))
            with path.open("ab") as stream:
                stream.write(data)
        except OSError:
            pass


def _pump(tag: str, stream) -> None:
    try:
        for raw in iter(stream.readline, b""):
            say(tag, raw.decode("utf-8", "replace").rstrip())
    except Exception:
        pass
    finally:
        stream.close()


def _give_up(name: str) -> None:
    with _lock:
        _gave_up.add(name)


def _supervise(name: str) -> None:
    script = BOTS[name]
    if not (ROOT / script).is_file():
        say(name, f"{script} not found — skipping this bot")
        _give_up(name)
        return

    fails: list[float] = []
    while not _stopping.is_set() and not _halt[name].is_set():
        say(name, f"starting {script}")
        started = time.monotonic()
        try:
            with _lock:
                if _stopping.is_set() or _halt[name].is_set():
                    return
                p = subprocess.Popen(
                    [sys.executable, "-u", script],
                    cwd=str(ROOT),
                    env=child_env(name, WANTED, os.environ),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                )
                _procs[name] = p
                _starts[name] = started
        except Exception as e:
            say(name, f"could not start: {e}")
            _give_up(name)
            return

        pump = threading.Thread(target=_pump, args=(name, p.stdout), daemon=True)
        pump.start()
        code = p.wait()
        pump.join(timeout=5)
        with _lock:
            _procs.pop(name, None)

        if _stopping.is_set() or _halt[name].is_set():
            say(name, f"stopped (exit {code})")
            return

        ran = time.monotonic() - started
        say(name, f"exited with code {code} after {ran:.0f}s")
        now = time.monotonic()
        fails = [t for t in fails if now - t < WINDOW]
        if ran < WINDOW:
            fails.append(now)
        if len(fails) >= MAX_RESTARTS:
            say(name, f"GIVING UP — {len(fails)} failures inside {WINDOW:.0f}s. "
                      "Fix the config and restart this bot.")
            _give_up(name)
            return

        delay = min(30, 2 ** len(fails))
        say(name, f"restarting in {delay}s")
        if _wake[name].wait(delay):
            _wake[name].clear()
            fails.clear()


def _stop_children(children) -> None:
    for name, p in children:
        try:
            p.terminate()
        except OSError:
            pass
    deadline = time.monotonic() + 15
    for name, p in children:
        try:
            p.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            say(name, "did not stop in time — killing")
            p.kill()
            p.wait()


def _shutdown(signum, _frame) -> None:
    if _stopping.is_set():
        return
    _stopping.set()
    for wake in _wake.values():
        wake.set()
    with _lock:
        children = list(_procs.items())
    say("run_all", f"signal {signum} — stopping {len(children)} bot(s)")
    _stop_children(children)


def _status() -> dict:
    with _lock:
        bots = {}
        for name in BOTS:
            p = _procs.get(name)
            running = p is not None and p.poll() is None
            bots[name] = {"running": running, "pid": p.pid if running else None,
                          "uptime": time.monotonic() - _starts[name] if running else 0,
                          "gave_up": name in _gave_up}
    return {"started": _started, "bots": bots}


def _close_server(server) -> None:
    if server is not None:
        server.shutdown()
        server.server_close()


def main() -> None:
    try:
        for name in WANTED:
            child_env(name, WANTED, os.environ)
    except ValueError as exc:
        print(f"[run_all] refusing: {exc}", flush=True)
        raise SystemExit(1)

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _shutdown)
        except (ValueError, OSError, AttributeError):
            pass

    ops = private = fallback = None
    if os.environ.get("OPS_TOKEN"):
        from ops_server import Ops
        ops = Ops(ROOT, _status, _restarts.put)
        private = ops.listen()

    say("run_all", f"starting: {', '.join(WANTED)}  (python {sys.version.split()[0]})")
    threads = {}

    def start(name):
        threads[name] = threading.Thread(target=_supervise, args=(name,), name=name, daemon=True)
        threads[name].start()

    for name in WANTED:
        start(name)
    primary = "server" if "server" in WANTED else "core"
    reexec = False
    retry_fallback = 0.0
    try:
        while not _stopping.is_set():
            try:
                request = _restarts.get(timeout=0.2)
            except queue.Empty:
                request = None
            if request is not None:
                _stopping.wait(0.5)  # let core forward the restart response before it exits
            if _stopping.is_set():
                break
            if request == "all":
                reexec = True
                _shutdown("ops restart", None)
                break
            if request == "core":
                _close_server(fallback)
                fallback = None
                _halt[primary].set()
                _wake[primary].set()
                with _lock:
                    child = _procs.get(primary)
                if child is not None:
                    _stop_children([(primary, child)])
                old = threads.get(primary)
                if old:
                    old.join()
                with _lock:
                    _gave_up.discard(primary)
                _halt[primary].clear()
                _wake[primary].clear()
                start(primary)
            with _lock:
                core_down = primary in _gave_up
            if ops and core_down and fallback is None and time.monotonic() >= retry_fallback:
                try:
                    fallback = ops.listen("0.0.0.0", int(_env("WEB_PORT", "9401")))
                    say("run_all", "core gave up — ops recovery listener ready")
                except OSError:
                    say("run_all", "ops recovery port busy — retrying in 2s")
                    retry_fallback = time.monotonic() + 2
            if ops is None and not any(t.is_alive() for t in threads.values()):
                break
    except KeyboardInterrupt:
        _shutdown(signal.SIGINT, None)
    finally:
        _close_server(fallback)
        _close_server(private)

    for t in threads.values():
        t.join(timeout=20)
    if reexec:
        for key in _loaded_env:
            os.environ.pop(key, None)
        os.execv(sys.executable, [sys.executable, *sys.argv])
    if _stopping.is_set():
        say("run_all", "all bots stopped")
        return
    say("run_all", "every bot gave up — see the reasons above")
    raise SystemExit(1)


if __name__ == "__main__":
    main()
