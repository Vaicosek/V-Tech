# Job: `/c shop web` — private tokenized page listing a player's shops, stock, recent sales

Never run git. Claude runs tests after you. Two repos:
- Plugin: `C:\work\MInecraft Server\LandsGovernance` (Java, shop module: ShopCommands, ShopService, ShopFeed, ShopLog). Tests: `./gradlew build` with JAVA_HOME `C:\work\tools\jdk25\jdk-25.0.4.1+1`; keep 128/128 green, add tests.
- Restocker: `C:\work\MInecraft Server\AbexTech` (Restocker_web.py, cities_feed.py, test_cities_feed.py). Tests: `python -m pytest -q test_cities_feed.py test_earthmc_feed.py test_csn_ingest.py`.

## Flow
1. Player runs `/c shop web`. Plugin makes a random token (>=128 bit, url-safe), builds a snapshot of the player's shops (own + city treasury shops they manage): per shop `{shop:"world:x:y:z", item, side, price, stock, city|null}` and their last 50 sales (from ShopLog: time_ms, item, qty, price, side, buyer name).
2. Plugin POSTs it signed (same market id/key/HMAC scheme as the sale feed, reuse ShopFeed's signer, same retry/queue is NOT needed: one try, tell the player on failure) to `POST /api/cities/webview` in cities_feed.py: `{"token":..,"owner_uuid":..,"owner_name":..,"server":..,"time_ms":..,"shops":[..],"sales":[..]}`. Same 401/400 rules as /api/cities/sale.
3. Restocker stores it (own table, token hashed, 24h expiry, newest snapshot per owner replaces the old one) and the plugin sends the player a clickable chat link `<feed.web_base>/shops/<token>` (new config key `feed.web_base`; Adventure click-open-url, no ID typing).
4. `GET /shops/<token>`: page listing shops, stock, recent sales. Unknown/expired token: plain 404, no hint. Token never logged. Page needs no login.

## UI
Use the existing Restocker web shell/theme (look at how other pages in Restocker_web.py render; reuse the same header/nav/CSS vars, do not invent a new look). Read `C:\AI Brain\_backup-2026-10-20\_synced-claude-ai-skills\human-ui\SKILL.md` first: no decorated empty states (empty = plain "No shops yet."), no AI-slick cards, plain table rows, low-stock rows readable at a glance. Must read well at 1280x720.

## Tutorial (required)
First time a player runs `/c shop web`, show a one-time tip (same mechanism the other shop tips use in ShopCommands) saying what the link is, that it's private to them, and that it expires in 24h.

## Tests
Plugin: snapshot builder + link text + signed body (same HMAC vector style as sale feed). Restocker: good post -> page renders shop names/stock/sales; bad sig, stale time, unknown token 404, expired token 404, second snapshot replaces first, token not stored in plaintext.

Report: files changed, tests added, what you couldn't check.
