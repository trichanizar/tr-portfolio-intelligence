# TR Portfolio Intelligence

**Your Trade Republic portfolio, tracked properly. Local dashboard + Claude MCP server.**

Trade Republic shows you a total. It doesn't show what your DCA actually did, which themes carry your
portfolio, how much of last month's move was your deposits vs the market, or where your card money goes.
Export your transactions once, and this tool rebuilds everything from them.

```
You     →  "How did my tech stocks do over the last 3 months, excluding what I added?"

Claude  →  Tech, 1 Sep → 1 Dec
           Value: 4,200 € → 5,150 €  (+950 €)
           Net money added: +600 €
           Market effect: +350 € (+7.3 %)
           Worst day: 14 Oct (−120 €), best day: 6 Nov (+210 €)
```
*(illustrative figures)*

---

## What you get

**A local dashboard** (opens in your browser)
- Value vs invested amount over time, for the whole portfolio, one theme, or one stock
- Every DCA buy plotted on the chart, average buy price, gain/loss per holding
- Zoom on any period, daily/weekly/monthly market moves (deposits removed)
- Spending tab: card spending by category and merchant, drill-down to each transaction

**An MCP server for Claude** (Claude Desktop or Claude Code)

| Tool | What it answers |
|---|---|
| `portfolio_summary` | Value, gain/loss, today's change, drawdown, allocation by theme |
| `list_positions` | All holdings, or one theme: shares, average price, value, weight |
| `position_details` | One stock: every buy, DCA stats, month-end value vs invested |
| `performance` | Any period (1w … all, or a date): deposits vs market effect, best/worst day |
| `spending` | Card spending by category, merchant and month (e.g. "Uber Eats this year") |
| `load_export` | Load a new CSV export and recompute everything |
| `refresh_prices` | Fetch the latest prices |
| `set_ticker` | Fix a holding's Yahoo symbol or theme |

**100 % local.** Your export stays on your computer. The only outgoing requests are price lookups
to Yahoo Finance (symbols only, nothing personal).

### ⚠️ Never put your export in the Claude chat

Your Trade Republic CSV contains IBANs and the names of people you paid or were paid by.

- ✅ Tell Claude **where the file is**: *"Load my export, it's in Downloads, export.csv"*.
  The MCP server reads it locally; the file itself never goes to Claude.
- ✅ Or drop the file on the **dashboard** in your browser (http://127.0.0.1:8765), which runs on your computer only.
- ❌ Do **not** attach, drag or paste the CSV into the Claude chat: that uploads all of it, IBANs included.

The MCP server tells Claude these rules when it connects: Claude asks for the file's location, refuses
to load pasted CSV content, and the tools never return IBANs or account numbers. What the tools *do*
return (amounts, holdings, merchant and payee names) goes to Claude as part of your conversation,
like anything else you ask it.

This is a personal, open-source tool provided as is (see [License](#license)). You are responsible for
what you share with Claude or anyone else.

---

## Install

### 1. Get the code

With git:
```bash
git clone https://github.com/trichanizar/tr-portfolio-intelligence
```
Without git: on the GitHub page, **Code › Download ZIP**, then unzip.

### 2. Python

You need Python 3.10 or newer (3.9 works for the dashboard only).
- **Windows**: install from [python.org](https://www.python.org/downloads/) and tick **"Add python.exe to PATH"**.
- **Mac**: install from [python.org](https://www.python.org/downloads/) (the Python that ships with macOS is too old for the MCP server).

### 3. Start the dashboard

- **Mac**: double-click `start-mac.command`. If macOS blocks it: right-click › Open › Open.
- **Windows**: double-click `start-windows.bat`. If SmartScreen warns you: More info › Run anyway.

The first run installs everything (1–2 minutes, needs internet). The dashboard then opens at
http://127.0.0.1:8765. Keep the window open while you use it; closing it stops the dashboard.

### 4. Load your export

Export your transactions from Trade Republic as CSV ([how](#export-your-transactions-from-trade-republic)).
Save it on your computer, then drop it on the dashboard (or click "Nouvel export CSV"), or tell Claude
where it is saved. Never attach it in the Claude chat ([why](#️-never-put-your-export-in-the-claude-chat)).
Everything is computed: positions, prices, history.

Then open `data/tickers.csv` to check the symbols found automatically and fill in the `groupe` column
(your themes: Tech, Gold, Crypto…). See [Ticker table](#ticker-table).

### Export your transactions from Trade Republic

Trade Republic has offered a CSV transaction export since April 2026. It covers both your securities
account and your cash account (card payments, transfers, interest).

**In the mobile app**
1. Open the app and tap your **profile** (top right).
2. Go to **Account statements** (FR: *Relevés*, DE: *Kontoauszüge*).
3. Tap **Transaction export** (FR: *Export des transactions*, DE: *Transaktionsexport*).
4. Pick the **start and end dates**, then create the file and save it (Files on iPhone, Downloads on Android),
   or share it to your computer.

**In the web app** (app.traderepublic.com): same path, under your profile › account statements ›
transaction export. Downloading straight to your computer is the easiest route.

Menu names move a little between app versions and languages; if you don't see them, look for
"statements" or "export" in your profile settings.

**Tips**
- **Always export your full history**, from your account opening date to today. Each new export
  *replaces* the previous one (it is not merged), and holdings are rebuilt from every buy and sell:
  a partial export gives wrong share counts and average prices.
- Keep the file as it is: don't open and re-save it in Excel, which can change the separators and break the import.
- The file name depends on your language (e.g. `Exportation de transactions.csv`); any name works.
- The file contains IBANs and the names of people you paid: keep it on your computer only
  ([see above](#️-never-put-your-export-in-the-claude-chat)).

---

## Connect to Claude

Run the launcher once first (step 3), so the `.venv` folder exists.

### Claude Desktop

Open **Settings › Developer › Edit Config** and add, with your own folder path:

**Mac** (`~/Library/Application Support/Claude/claude_desktop_config.json`)
```json
{
  "mcpServers": {
    "tr-portfolio": {
      "command": "/Users/YOU/tr-portfolio-intelligence/.venv/bin/python",
      "args": ["/Users/YOU/tr-portfolio-intelligence/mcp_server.py"]
    }
  }
}
```

**Windows** (`%APPDATA%\Claude\claude_desktop_config.json`)
```json
{
  "mcpServers": {
    "tr-portfolio": {
      "command": "C:\\Users\\YOU\\tr-portfolio-intelligence\\.venv\\Scripts\\python.exe",
      "args": ["C:\\Users\\YOU\\tr-portfolio-intelligence\\mcp_server.py"]
    }
  }
}
```

Restart Claude Desktop. The tools appear in the tools menu of the chat box.

### Claude Code

```bash
claude mcp add tr-portfolio -- /Users/YOU/tr-portfolio-intelligence/.venv/bin/python /Users/YOU/tr-portfolio-intelligence/mcp_server.py
```

### Things to ask

- "Give me a summary of my portfolio."
- "Load my new export, it's in Downloads/export.csv." (the path, never the file itself)
- "How much have I put into NVIDIA, and what is it worth now?"
- "What did the market do to my portfolio this month, excluding my deposits?"
- "Which theme lost the most since June?"
- "How much did I spend on restaurants per month this year? Top 5 places?"

---

## Ticker table

`data/tickers.csv` maps each ISIN to a Yahoo Finance symbol. It is filled automatically for every new
ISIN, and you can correct it by hand (or ask Claude to, with `set_ticker`).

| Column | Meaning |
|---|---|
| `yahoo_symbol` | Prefer a EUR listing (`.DE`, `.F`, `.AS`, `.PA`, `.MI`). Empty = unlisted, valued at the last price in your export. |
| `source` | `manuel` = corrected by hand; the script never changes that row again. |
| `groupe` | Your theme (Tech, Health…), used to group holdings. Empty = "Autres". |
| `note` | Flags a Yahoo price more than 25 % away from your last buy price. Not always an error if the buy is old. |

You can edit it in Excel. Known fix: iShares Physical Gold (`IE00B4ND3602`) is matched to `PHYMF`
(US OTC); use `PPFB.DE`, currency `EUR`, source `manuel`.

## Updating

- New export: drop it on the dashboard or ask Claude to `load_export`. The previous one is kept as
  `data/transactions.previous.csv` (one backup only).
- New version of this tool: `git pull` (or download the ZIP again and copy your `data/` folder over).

## How the numbers are computed

- Positions rebuilt from the CSV: average cost method, bonus shares at zero cost, dividend rows are not share movements.
- Value = shares × last close in EUR. Non-EUR listings are converted with the day's `EURxxx=X` rate.
- Daily history: weekends reuse the last close; Bitcoin uses daily prices.
- Stock splits: Yahoo adjusts the whole history while Trade Republic books the new shares later; prices are re-scaled up to the booking date.
- Bad Yahoo prices (isolated spikes, frozen quotes) are filtered out.
- "Market effect" = change in value − net money added. Percent base = start value + money added.

## Limits

- `yfinance` is not an official API: Yahoo can rate-limit or return wrong prices. The tool retries 3 times, then keeps the last cached price, flagged in the dashboard.
- Prices are fetched at most once an hour (new holdings are always fetched).
- Unlisted funds (e.g. Private Equity ELTIF) are valued at the last unit price in your export.
- Prices only update when the dashboard or Claude runs it.
- The dashboard interface is in French.
- Built for Trade Republic CSV exports; other brokers' formats are not supported.

## Development

```bash
.venv/bin/python -m unittest discover -s tests -t .     # tests (Windows: .venv\Scripts\python)
.venv/bin/python -m tracker.build --force               # recompute, ignoring the 1-hour limit
.venv/bin/python -m tracker.tickers --recheck           # redo automatic symbol matching
```

Not affiliated with Trade Republic. Not financial advice.

## License

MIT
