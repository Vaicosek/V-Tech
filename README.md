# AbexTech

Discord economy platform for a Minecraft server network: virtual currency, a stock
market, land/estate trading, banking, betting, loyalty, and shop order fulfilment.
Three Discord bots plus an aiohttp web dashboard, all backed by SQLite.

## Layout

- `Restocker_main.py`, `Restocker_web.py`, `Restocker_db.py` — the core bot: shop,
  stock exchange, land/estate trading, loyalty, and the web dashboard. `ledger_v2.py`
  is the money core; `core_profile.py` is the cross-surface profile/loyalty API.
- `abex_*.py` — the current dashboard UI layer (theme, shell, screens, per-domain
  pages) that sits on top of the core bot. `vt_web_shell.py` is an older shim kept
  around only for a few shared CSS token names other pages still use.
- `cogs/` — the core bot's Discord command modules (admin, land exchange, market,
  loyalty, valuation, voting, etc).
- `bank/` — standalone banking bot (accounts, savings, loans, bonds, transfers). Talks
  to the core bot over an authenticated HTTP API (`bank_api.py` on the core side) and
  never touches `restocker.db` directly. Has its own `README.md`, `.env`, and
  `requirements.txt` because it can run on a separate server.
- `stakes/` — satellite bot that relays shop orders into partner Discord servers and
  claims back to the core bot over HTTP. No database of its own. Also has its own
  `README.md`, `.env`, `requirements.txt`.
- `data/` — bot-managed state (`data/state`, `data/exports`, `data/csn_history`) plus
  a handful of hand-maintained YAML files (market tickers, brew aliases) that are
  config, not output, and are the exceptions carved out of the ignore rules below.
- `run_core.py`, `run_bank.py`, `run_stakes.py` — per-bot entry points.
- `run_all.py` — runs all three bots as supervised child processes in one container.
  Optional after configuring all three bots; the panel setup below runs the core.
- `main.py` — compatibility entry point for older panel configurations.

## Storage

SQLite. `restocker.db` is the core bot's database — wallets, stock, land, loyalty,
ledger — and the single source of truth for money and stock holdings. `bank/bank.db`
holds only savings/loans/bonds/ledger for the banking bot; it asks the core bot for
the wallet balance over HTTP instead of storing a copy. Stakes has no database at all.

## Running it

Use the panel setup below: `python Restocker_main.py` starts the core bot and web
dashboard together. For optional banking and satellite bots, see `bank/README.md`
and `stakes/README.md`; `run_all.py` requires all three bots to be configured.

## Secrets

Three bots means three Discord tokens, plus shared tokens between them
(`BANK_API_TOKEN`/`RESTOCKER_BANK_TOKEN`, `NETWORK_SHARED_SECRET`). All of it lives in
`.env` files (root, `bank/.env`, `stakes/.env`) that are gitignored and never
committed. `.env.example` lists variable names only, no values.

## Install on the Python panel

Target: a Pterodactyl-style Python server with 2 GB RAM, 12 GB disk and one
public port, **9401**. Use the Console, Files and SFTP tabs. Select Python 3.11+
in the panel. The panel installs dependencies from the root requirements.txt;
check its install log for successful completion before starting the bot.

1. Upload the repository code into the server working directory using Files/SFTP,
   or use the panel's repository installation feature if available. Keep
   Restocker_main.py and requirements.txt in that directory. Review the local
   DEPLOYMENT-PRIVATE-PATHS.txt before publishing or uploading: do not upload the
   whole PC working folder, credentials, old backups or database copies as code.
   John handles GitHub publication; no git commands need to run on his PC.
2. In **Files**, create .env by copying .env.example, only if .env does not already
   exist. Edit the new .env privately. Set DISCORD_TOKEN, HOME_GUILD_ID and your
   guild/channel/role IDs. Optional settings are commented out: uncomment only
   those you need, with valid values. Keep VTECH_ENV=production,
   VTECH_DEV_LOGIN=0 and CLOUDFLARE_TUNNEL=0. Leave ANTHROPIC_API_KEY and
   GITHUB_PR_TOKEN empty to leave optional AI/development integrations off.
3. Set the panel environment variable **WEB_PORT=9401**. The example also uses
   9401; the panel environment takes precedence over .env. No second port or
   separate web startup command is needed: Restocker_main.py starts the aiohttp
   web server inside the bot and binds to 0.0.0.0 on WEB_PORT.
4. Set the panel startup command, with the repository root as working directory:

~~~sh
python Restocker_main.py
~~~

5. For website login, configure DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET,
   DISCORD_REDIRECT_URI (exactly matching the registered Discord OAuth callback),
   VT_WEB_KEY_SECRET (a private random value), and VT_STAFF_IDS as needed.
   Set DASHBOARD_URL to the public HTTPS base URL. Use the hosting provider's
   HTTPS proxy/domain mapping to the allocated port 9401. Confirm that facility
   with the provider; the app itself serves HTTP and this setup does not install
   a proxy or tunnel. Keep HUB_INSECURE_COOKIES=0 for production login.
6. If migrating, transfer a consistent backup from the stopped old deployment
   using SFTP before first startup. Starting without restocker.db creates a new
   database. Preserve the files listed below in the panel's persistent storage.
7. Start from the panel and inspect **Console** for Discord connectivity and the
   web server listening on port 9401. Check the public /health endpoint, shop page
   and Discord OAuth login. Monitor panel RAM and disk usage; this setup has not
   been load-tested against the 2 GB / 12 GB limits. Keep backup retention within
   the disk allowance and retain private backups outside the container.

install.sh is an optional file-presence check with panel instructions. It does
not install packages, create .env, start processes or manage the host. The panel
owns dependency installation and startup.

### Persistent files and updates

Preserve **.env** and **restocker.db**, plus any SQLite sidecars
(restocker.db-wal, restocker.db-shm, restocker.db-journal) present in a consistent
backup. Also preserve runtime data under data/state/, data/csn_history/,
data/exports/, data/cities/, data/earthmc/ and any configured custom data paths.
Keep local backups private. If separately running the optional bots, preserve
bank/.env, bank/bank.db, stakes/.env and stakes/channels.json too.

Before an update, stop the application through the panel and take a consistent
private backup of its configuration, database and runtime data. Then either:

- Use the panel's repository update feature, or run git pull --ff-only on the
  host if the provider offers a shell and the directory is a checkout. The
  application Console may only accept application input, not shell commands.
- Upload changed source files using SFTP/Files, excluding .env, databases,
  backups and runtime state. Do not delete/recreate the server directory or
  overwrite customized data/state configuration files with template copies.

.env is host-only and ignored; a pull must never overwrite it. Before enabling
repository updates, ensure .env and runtime data were never tracked in the
published repository: ignore rules do not untrack existing files or erase
history. Never use an update/reset/clean option that wipes persistent files.
Keep DEPLOYMENT-PRIVATE-PATHS.txt locally for the publication review.

Have the panel reinstall requirements.txt when dependencies change, then restart
and repeat the Console, /health, shop and login checks. Dependency ranges are not
a lockfile; inspect installation errors before restarting production.

bank/ and stakes/ are optional separate bots with their own configuration and
READMEs. The startup above runs the core bot and its web dashboard only.
