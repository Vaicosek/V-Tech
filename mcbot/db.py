"""Independent SQLite store; legacy Cities state is read only during migration."""
from contextlib import contextmanager
import logging
from pathlib import Path
import sqlite3

DB_PATH = Path("mcbot.db")
LEGACY_PATH = Path("restocker.db")
TABLES = ("cities_keys", "cities_seen", "cities_occ", "cities_webviews", "cities_shadow_seen")

@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()

def init_db(legacy_path=None):
    from .cities import init_schema
    legacy = Path(legacy_path) if legacy_path is not None else LEGACY_PATH
    with db() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        init_schema(conn)
        conn.execute("""CREATE TABLE IF NOT EXISTS shop_sales (
            market_id TEXT NOT NULL, server_id TEXT NOT NULL, occ INTEGER NOT NULL,
            buyer TEXT NOT NULL, item TEXT NOT NULL, qty INTEGER NOT NULL,
            price REAL NOT NULL, ts TEXT NOT NULL)""")
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM cities_keys LIMIT 1").fetchone() or not legacy.is_file():
            return
        source = sqlite3.connect(legacy.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            source.execute("BEGIN")
            available = {r[0] for r in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            counts = {}
            for table in TABLES:
                if table not in available:
                    counts[table] = 0
                    continue
                columns = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
                rows = source.execute(f"SELECT {','.join(columns)} FROM {table}").fetchall()
                conn.executemany(f"INSERT OR REPLACE INTO {table} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})", rows)
                counts[table] = len(rows)
        finally:
            source.close()
    logging.getLogger("mcbot.db").info("Cities migration: %s", counts)

def book_sale(market_id, event_id, row, server_id):
    # Atomic ledger + replay marker: concurrent retries cannot double-book.
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT delivered FROM cities_seen WHERE market_id=? AND event_id=?",
                        (market_id, event_id)).fetchone()[0]:
            return 409
        conn.execute("INSERT INTO shop_sales VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (market_id, row.get("server_id", server_id), row["occ"], row["actor"],
                      row.get("wire_item", row["item"]), row["qty"], float(row["coins"]), row["sale_ts"]))
        conn.execute("UPDATE cities_seen SET delivered=1 WHERE market_id=? AND event_id=?",
                     (market_id, event_id))
    return 200
