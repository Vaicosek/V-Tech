# Job: make shops by hand-written sign, with per-player defaults and copy-to-more-chests

Plugin: `C:\work\MInecraft Server\LandsGovernance` (shop module). Never run git. Claude runs `./gradlew build` (JAVA_HOME `C:\work\tools\jdk25\jdk-25.0.4.1+1`) after you; keep all tests green, add tests. Run only after the `/c shop web` and double-chest/barrel jobs have finished (same files; read their results in the code first).

John's pain: he set up shops with `/c shop create <qty> <buy> <sell>` one by one for a day (brews at qty 1, 3, 5, 7, 9, always the same prices). Make setup nearly typing-free.

## A. Sign creates the shop
Place a sign on or above a single chest/double chest/barrel you own/can use, write `[shop]` on line 1 (city shops: `[shop city]`), optional line 2 = qty, line 3 = `buy:sell` (e.g. `10:4`, `-` = off), line 4 empty. Item = the item in hand when the sign is placed (or the one just before: pick one rule, say it in the tip). Blank lines take the player's defaults (B). On success rewrite the sign into the existing shop sign format. Same checks as `/c shop create` (ownership, protection, one shop per chest); wrong format = a one-line chat message saying what's wrong, sign left alone.

## B. Defaults per player
`/c shop default [qty N] [buy P|-] [sell P|-]` sets and shows the player's defaults (persisted; start: qty 1, buy -, sell -... pick sane start values, say which). With defaults set, a sign with just `[shop]` and an item in hand makes a full shop, so switching between runs = one command: `/c shop default qty 3`, then place signs. Also make `/c shop create` use defaults for omitted trailing numbers.

## C. Copy to more chests
`/c shop copy` while looking at one of your shops: copies its qty/prices/side/city flag (not the item); chat says "Copy on: right-click chests to make shops, hold the item to change it." Then each right-click on one of your empty chests with an item in hand makes a shop with the copied settings (item = hand item). `/c shop copy off` or logging out ends it. Don't break normal chest use: only act while copy mode is on.

## Tutorial (required)
One-time tips (existing `tip(...)` mechanism) for the sign, for defaults, and for copy mode, each saying what to do.

Report: files changed, tests added, start default values chosen, what you couldn't check.

## Priority (John, again: "I remember spending hours setting up shops")
Bulk setup is the main goal. Aim for zero typing per shop after the first: with copy mode on, one right-click per chest (item from hand) makes a shop; consider also letting copy mode take the item from the chest's first stack so no hand swapping is needed. Report steps-per-shop for each path.
