# V-Tech

Three Discord bots and a website that run the economy of a Minecraft community. The money is made up and only exists in the game.

| Part | What it does |
|---|---|
| Core bot and website | Shop orders, stock, a stock market, land sales, loyalty |
| `bank/` | Savings, loans, bonds and transfers |
| `stakes/` | Shows open shop orders in partner Discord servers and sends claims back |

Wallets and shares are in one SQLite database. When all three bots run on one server, the bank bot uses that database directly for savings, loans and bonds, and the `stakes/` bot reads land offers from it. Share trades, transfers between players, land bids and shop orders go to the core bot over HTTP.

## The website

![Stock exchange page with a price chart and a list of shareholders](docs/img/exchange.png)

The exchange simulates trading shares of player shops. A share price comes from the shop's real profit, read from the live game server. The pictures show the running site with made-up shops and numbers.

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

- A game mod saves the sales. The bot reads them, drops duplicates and works out the profit.
- The new price is 70% based on average profit and 30% on the current price. One report can move it by 40% at most.
- A purchase writes the money and the shares together or not at all. Sending the same order again doesn't buy twice.

</details>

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

## Good to know

`Restocker_main.py` is very large because the project started as one file. Newer parts are in separate files.

I decided how it should work and tested it. AI helped me write the code.
