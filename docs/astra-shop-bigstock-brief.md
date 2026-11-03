# Job: shops on double chests and barrels; barrel shop holds 54 slots

Plugin: `C:\work\MInecraft Server\LandsGovernance` (shop module: ShopCommands, ShopService, Shop, ShopClick, ShopLog). Never run git. Claude runs `./gradlew build` (JAVA_HOME `C:\work\tools\jdk25\jdk-25.0.4.1+1`) after you; keep all tests green, add tests.
Run only after the `/c shop web` job has finished (same files).

John's requirement: shops must work on double chests too (today "Use a single chest" refuses them), and on barrels, and a barrel shop must have the same space as two chests (54 slots; a real barrel holds 27).
- Double chest: key the shop by one fixed half (e.g. the lower x/z half) so both halves resolve to the same shop; click on either half trades; breaking either half is protected like today; sign goes on top of the clicked/key half.
- Barrel 54 slots: a barrel cannot physically hold 54. Design it as virtual extra storage kept in the shop record (persisted with the shop, survives restart): the owner opens a 54-slot inventory GUI instead of the barrel's own 27; trades draw from / fill that store; breaking the barrel drops all stored items (never lose items). Mention in the final report any dupe/loss risk you found (hoppers, explosions, piston moves).
- Tutorial: first-time tip (existing `tip(...)` mechanism) explaining the barrel's 54-slot storage and that double chests work.
Report: files changed, tests added, risks, what you couldn't check.
