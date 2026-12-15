# Install on a Python server panel

Target: a Pterodactyl-style Python server with 2 GB RAM, 12 GB disk and one
public port, **9401**. Use the Console, Files and SFTP tabs. Select Python 3.11+
in the panel. The panel installs dependencies from the root requirements.txt;
check its install log for successful completion before starting the bot.

1. Upload the repository code into the server working directory using Files/SFTP,
   or use the panel's repository installation feature if available. Keep
   Restocker_main.py and requirements.txt in that directory. Do not
   upload credentials, old backups or database copies as code.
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

## Persistent files and updates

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

Have the panel reinstall requirements.txt when dependencies change, then restart
and repeat the Console, /health, shop and login checks. Dependency ranges are not
a lockfile; inspect installation errors before restarting production.

bank/ and stakes/ are optional separate bots with their own configuration and
READMEs. The startup above runs the core bot and its web dashboard only.
