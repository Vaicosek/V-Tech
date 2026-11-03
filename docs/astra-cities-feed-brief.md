# Job: Restocker, receive Cities shop sales into the CSN ingest path

Work dir: `C:\work\MInecraft Server\AbexTech` (Restocker: Python bot + Restocker_web). Never run git. Claude runs the tests after you.
A second Astra job is building the sender inside the Cities plugin (`C:\work\MInecraft Server\LandsGovernance`) at the same time; don't touch it.

Model it on `earthmc_feed.py` (official EarthMC event stream → CSN rows) and its test `test_earthmc_feed.py`: same row mapping into the
CSN ingest path, same `csn_sig.py` signatures/occurrences, same replay guard by event id, same alerts. Read `test_csn_ingest.py` for how
ingest is tested. Write a new module `cities_feed.py` and its test `test_cities_feed.py`; touch existing files only to register the route.

## Wire contract (fixed; the plugin sends exactly this)
`POST /api/cities/sale`, JSON body:
`{"event_id":"<server-id>:<sale id>","time_ms":..,"server":..,"shop":"world:x:y:z","owner_uuid":..,"owner_name":..,
"city":null|"name","player_uuid":..,"player_name":..,"side":"BUY"|"SELL","item":"diamond","qty":2,"price":10.0}`
(BUY = the player bought from the shop, so the shop owner sold.)
Headers: `X-Cities-Market: <market id>`, `X-Cities-Time: <unix ms>`, `X-Cities-Signature: <hex HMAC-SHA256 of (time + "." + raw body) with that market's key>`.
- Keys per market, stored like earthmc's keys (`set_key` / `remove_key` / `list_keys`, masked in output), in their own table.
- Reject: unknown market or bad signature → 401; time more than 5 minutes off → 401; malformed body → 400. Compare signatures in
  constant time. Never log the key or the raw signature.
- New event → ingest, 200. Already-seen event id for that market → 409 (the plugin treats 409 as delivered).
- Behind the same ingest on/off switch as earthmc (shadow mode honoured the same way).
- The Discord notice comes from the existing CSN ingest/alert path, not from new code.

Tests: good signature lands one CSN row with the right mapping; replay → 409 and no second row; bad signature, unknown market,
stale time, malformed body each rejected; a known-answer HMAC vector (body `{"a":1}`, time `1700000000000`, key `k`) that the Java side
will use too; print that vector's expected hex in your report.

Report: files changed, tests added, the HMAC vector hex, what you could not check.
