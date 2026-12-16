# V-Tech

A web platform and three Discord bots that run the virtual economy of an online community. The currency is virtual and has no real-world value.

| Part | What it does |
|---|---|
| Core bot and website | Shop orders, stock, a stock market, land sales, loyalty |
| `bank/` | Savings, loans, bonds and transfers |
| `stakes/` | Shows open shop orders in partner Discord servers and sends claims back |

Wallets and shares are in one SQLite database. When all three bots run on one server, the bank bot uses that database directly for savings, loans and bonds, and the `stakes/` bot reads land offers from it. Share trades, transfers between users, land bids and shop orders go to the core bot over HTTP.

## The website

![Stock exchange page with a price chart and a list of shareholders](docs/img/exchange.png)

The exchange simulates trading shares of community shops. A share price comes from the shop's real profit, read from the live server. The pictures show the running site with made-up shops and numbers.

<details>
<summary>More screens</summary>

![Exchange overview](docs/img/exchange-overview.png)
![List of shops with grade, share price and last profit](docs/img/markets.png)
![Income, costs and profit of one shop by month](docs/img/ledger.png)

</details>

<details>
<summary>First designs</summary>

![Design of the banking page](docs/img/mockup-banking.png)
![Design of the auctions page](docs/img/mockup-auctions.png)
![Design of the land page](docs/img/mockup-lands.png)

</details>

<details>
<summary>How a share price works</summary>

- A client extension records the sales. The bot imports them, removes duplicates and calculates the profit.
- The new price is 70% based on average profit and 30% on the current price. One report can move it by 40% at most.
- A purchase writes the money and the shares together or not at all. Sending the same order again doesn't buy twice.

</details>

## Demo

The website can run on its own, with no Discord bot and no keys:

```
pip install -r requirements.txt
python run_demo.py
```

Then open http://localhost:8080.

- `demo_snapshot.json` is anonymised history from real operation: player, shop and land names and Discord IDs are replaced, free text is left out. `make_snapshot.py` builds it from a copy of the database and refuses to write if an original name or ID is left.
- Dates are moved so the newest records are recent. Banking, bonds, auctions and the vote are made-up samples.
- You are signed in as an anonymous shop owner. Everything is read-only, and every page says it is a demo.
- It never logs in to Discord, never reads `.env`, and writes only to `demo_runtime/`.
- The bots are not part of the demo, they need a Discord server.

On a Python hosting panel set `run_demo.py` as the start file. It listens on `WEB_PORT`, or on `SERVER_PORT` if the panel sets that.

`python test_demo.py` checks all of this.

## Where things are

- `Restocker_main.py`, `Restocker_web.py`, `Restocker_db.py`: core bot, website and database
- `ledger_v2.py`: money movements. A payment either goes through completely or not at all, and a repeated request is not paid twice
- `cogs/` and `views/`: Discord commands and panels
- `docs/`: how each part works for the people who use it
- `tests/` and the `test_*.py` files: tests

## Run it

You need Python 3.11 or newer.

```
pip install -r requirements.txt
cp .env.example .env
python Restocker_main.py
```

Fill in `.env` before the first start. This starts the core bot and the website. `bank/` and `stakes/` have their own README. Server setup is in [docs/install.md](docs/install.md).

## Notes

`Restocker_main.py` is large because it is the original single-file core. Newer modules are in separate files.

Requirements, design decisions and testing are mine. The code was developed with AI agents.
