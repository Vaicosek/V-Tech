# Job: edit shops from the `/shops/<token>` web page; changes land on the chests in game

Repos: plugin `C:\work\MInecraft Server\LandsGovernance`, Restocker `C:\work\MInecraft Server\AbexTech` (cities_feed.py, Restocker_web.py). Never run git. Claude runs `./gradlew build` (JAVA_HOME `C:\work\tools\jdk25\jdk-25.0.4.1+1`) and `python -m pytest -q test_cities_feed.py test_earthmc_feed.py test_csn_ingest.py`. Run only after the web page, double-chest/barrel and sign jobs are finished; read their code first.

John: "update the signed shop chests on the website". Condition: it must really work, so build it testable end to end.

## Flow
1. On `/shops/<token>` each shop row gets an edit form: qty, buy price, sell price (item change optional; skip if risky). Submitting POSTs to `/shops/<token>/edit` (token-checked, CSRF-safe, only that owner's shops, input validated); Restocker queues `{edit_id, shop, qty, buy, sell}` per market; the page shows "pending" then "applied" or the plugin's refusal reason.
2. Plugin polls `GET /api/cities/pending` every ~10 s (signed like the sale feed: market id, time, HMAC; async, never blocks the main thread), applies each edit on the main thread after re-checking the shop exists and the owner matches, rewrites the chest sign, then acks `POST /api/cities/edit_ack {edit_id, ok, reason}` signed. Unacked edits stay pending; replay-safe by edit_id; edits expire after 24h.
3. Tutorial tip: when `/c shop web` is run, the one-time tip mentions you can edit prices on the page.

## Tests (must prove it works)
Restocker: edit queued only for the token's owner, bad token 404, validation rejects bad numbers, pending/ack lifecycle, replay and expiry. Plugin: applying an edit changes shop data and sign text, refuses a non-owner/missing shop, signed poll/ack bodies. One end-to-end test across the two (a harness is fine) if you can.

Report: files changed, tests added, what you couldn't check (Claude does the live check).
