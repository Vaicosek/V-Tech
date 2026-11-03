# Job: fix the `/shops/<token>` page after Manager's review

Files: `C:\work\MInecraft Server\AbexTech` (cities_feed.py, Restocker_web.py `render_cities_shops`, test_cities_feed.py). Never run git. Claude runs `python -m pytest -q test_cities_feed.py test_earthmc_feed.py test_csn_ingest.py` after. Files are writable now; edit in place, no staging folder.
1. The page is its own bare page in the same theme (same CSS tokens, fonts, header wordmark "Abex Tech" only): remove the Inventory/Ledger/Orders/Teams/Liabilities/Investor tabs, the Hub/Markets nav and "Sign in". Do not reuse the inventory shell's navigation.
2. One row per shop: Item · Where (e.g. `world 10, -59, 4`) · City · Buy price · Sell price · Stock. Show `-` for a side that is off. Low-stock flag once per shop (on the stock cell).
3. Wording: "per 1 items" -> "each"; "per 2 items" -> "per 2". Buy price = what a player pays, Sell price = what the shop pays; label the columns plainly.
4. Keep Recent sales below, compact, so a 1280x720 full-page screenshot (or two) shows shops and sales.
5. Update tests to the new layout (one row per shop, no nav/sign-in text, wording).
Report: files changed, tests, what you couldn't check.
