"""Reversible site visibility controlled by SITE_SECTIONS at request time."""
import os

LANDING = "/sales/vtech"

SECTIONS: dict[str, tuple[str, ...]] = {
    "hub": ("/hub", "/hub/filing"),
    "signin": ("/hub/login", "/hub/logout", "/hub/auth"),
    "banking": ("/banking", "/hub/banking"),
    "exchange": ("/exchange", "/hub/exchange", "/stocks", "/hub/stocks"),
    "markets": ("/markets", "/hub/markets"),
    "work": ("/work", "/hub/work", "/hub/orders"),
    "auctions": ("/auctions", "/hub/auctions"),
    "lands": ("/lands", "/hub/lands"),
    "mine": ("/my", "/hub/market", "/mymarket"),
    "messages": ("/messages", "/hub/messages", "/api/messages"),
    "history": ("/history", "/hub/history"),
    "inventory": ("/inventory", "/api/owner/inventory"),
    "ledger": ("/ledger",),
    "orders": ("/orders",),
    "teams": ("/teams",),
    "liabilities": ("/liabilities", "/api/liabilities"),
    "investor": ("/investor", "/api/investor", "/api/vote", "/api/bond"),
    "classic": ("/classic",),
    "sales": ("/sales/",),
    "terms": ("/terms",),
}


def enabled() -> set[str] | None:
    """Unset or blank preserves the full site; never reads channel_ids.json."""
    raw = os.environ.get("SITE_SECTIONS", "").strip()
    if not raw:
        return None
    return {key.strip().lower() for key in raw.split(",") if key.strip()}


def brand() -> str:
    """While the switch hides the hub (only the tracker is up) the site is V Tech's; the full site is Abex Tech."""
    return "V Tech" if nav_key_hidden("hub") else "Abex Tech"


def section_of(path: str) -> str | None:
    best, length = None, -1
    for section, prefixes in SECTIONS.items():
        for prefix in prefixes:
            base = prefix.rstrip("/")
            matches = (path in ("/hub", "/hub/") if base == "/hub" else
                       path == base or path.startswith(base + "/"))
            if matches and len(base) > length:
                best, length = section, len(base)
    return best


def is_hidden(path: str) -> bool:
    allowed = enabled()
    section = section_of(path)
    return allowed is not None and section is not None and section not in allowed


def nav_key_hidden(key: str) -> bool:
    section = key.rsplit(".", 1)[-1]
    if key == "mine.report":
        section = "mine"
    elif section == "stocks":
        section = "exchange"
    allowed = enabled()
    return allowed is not None and section in SECTIONS and section not in allowed
