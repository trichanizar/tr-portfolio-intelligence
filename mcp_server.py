#!/usr/bin/env python3
"""
TR Portfolio Intelligence — MCP server

Lets Claude (Desktop or Code) read your Trade Republic portfolio and spending, all computed locally:
  - portfolio_summary : value, gain/loss, today's change, allocation
  - list_positions    : every holding, optionally for one theme/group
  - position_details  : one holding: DCA history, average price, value over time
  - performance       : what changed over a period, split into your deposits vs market effect
  - spending          : card spending and other cash flows by category, merchant and month
  - load_export       : load a new Trade Republic CSV export and recompute everything
  - refresh_prices    : fetch the latest prices from Yahoo Finance
  - set_ticker        : fix the Yahoo symbol or the theme of a holding
"""
import contextlib
import json
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from mcp.server.fastmcp import FastMCP  # noqa: E402

from tracker import serve, tickers  # noqa: E402
from tracker.flows import load_flows  # noqa: E402

PRIVACY = """Privacy rules for this server (always apply):
- The user's Trade Republic export contains bank details (IBANs, names of people they paid or were paid by).
  It must stay on the user's computer. Never ask the user to paste, upload or attach the CSV in the chat.
- To load an export, ask for the file's location on disk (e.g. "Downloads/export.csv") and call load_export
  with that path, or tell the user to drop the file on the local dashboard (http://127.0.0.1:8765).
- If the user attaches or pastes the CSV in the chat anyway: do not read, analyse, summarise or quote its rows,
  and do not pass its content to any tool. Tell them it should not be shared in the chat, ask where the file is
  saved on their computer, and suggest removing the attachment from the conversation.
- Never ask for or repeat IBANs or account numbers. Answer from these tools, which never return them."""

mcp = FastMCP("TR Portfolio Intelligence", instructions=PRIVACY)
PF = ROOT / "public" / "portfolio.json"
NO_DATA = ("No portfolio yet. Ask the user to export their transactions as CSV from the Trade Republic app, "
           "save it on their computer and tell you where it is, then call load_export with that path "
           "(or drop the file on the dashboard). Do not ask them to attach the file in the chat: it contains IBANs.")


# ---------- helpers ----------
def eur(x, signed=False):
    s = f"{x:+,.2f}" if signed else f"{x:,.2f}"
    return s.replace(",", " ") + " €"


def pct(x):
    return f"{x:+.2f} %"


def quiet(fn, *a, **k):
    """The MCP protocol uses stdout: the calculation's progress messages go to stderr instead."""
    with contextlib.redirect_stdout(sys.stderr):
        return fn(*a, **k)


def portfolio():
    if not PF.exists():
        return None
    return json.loads(PF.read_text(encoding="utf-8"))


def find(items, query, keys):
    q = query.strip().lower()
    exact = [it for it in items if any(str(it.get(k, "")).lower() == q for k in keys)]
    return exact or [it for it in items if any(q in str(it.get(k, "")).lower() for k in keys)]


def period_start(last, period):
    p = period.strip().lower()
    if p in ("", "all", "max"):
        return None
    if p == "ytd":
        return date(last.year, 1, 1)
    units = {"d": 1, "w": 7, "m": 30.44, "y": 365.25}
    try:
        n, u = int(p[:-1] or 1), p[-1]
        return last - timedelta(days=round(n * units[u]))
    except (ValueError, KeyError):
        return date.fromisoformat(p)          # a date such as 2026-01-01


def rebuild_text(r):
    lines = [f"Recomputed: {r['positions']} open positions, value {eur(r['value'])}, "
             f"unrealized gain/loss {eur(r['pnl'], True)}. Transactions up to {r['to']} ({r['rows']} rows)."]
    if r.get("failed"):
        lines.append("Prices could not be fetched for: " + ", ".join(r["failed"]) + " (last known price used).")
    return "\n".join(lines)


# ---------- tools ----------
@mcp.tool()
def portfolio_summary() -> str:
    """Overview of the investment portfolio: total value, invested amount, unrealized gain/loss,
    today's change, drawdown from peak, passive income, allocation by theme and asset class, and the
    largest holdings. Call this first for any general question about the portfolio."""
    d = portfolio()
    if not d:
        return NO_DATA
    t = d["totals"]
    out = [
        f"Portfolio on {d['source_csv']['to']} (prices fetched {d['prices']['last_success'] or 'never'})",
        f"Value: {eur(t['value'])} | invested (cost basis): {eur(t['cost'])}",
        f"Unrealized gain/loss: {eur(t['pnl'], True)} ({pct(t['pnl_pct'])})",
        f"Today: {eur(t['day_change'], True)} ({pct(t['day_change_pct'])})",
        f"Peak value: {eur(t['peak_value'])}, now {pct(t['drawdown_pct'])} from peak",
        f"Realized gain/loss: {eur(t['realized_pnl'], True)} | passive income (interest, dividends, saveback): "
        f"{eur(t['passive_income'])} | net invested since start: {eur(t['net_invested'])}",
        "", "By theme:",
    ]
    for g in sorted(d["groups"], key=lambda g: -g["value"]):
        out.append(f"  {g['group']}: {eur(g['value'])} ({g['weight_pct']:.1f} %), gain/loss {eur(g['pnl'], True)} ({pct(g['pnl_pct'])})")
    out += ["", "By asset class: " + ", ".join(f"{a['asset_class']} {a['weight_pct']:.1f} %" for a in d["allocation"]), "",
            "Largest holdings:"]
    for p in d["positions"][:8]:
        out.append(f"  {p['name']}: {eur(p['value'])} ({p['weight_pct']:.1f} %), {pct(p['pnl_pct'])}")
    if d["prices"].get("failed"):
        out.append("\nWarning: prices not updated for " + ", ".join(d["prices"]["failed"]))
    return "\n".join(out)


@mcp.tool()
def list_positions(group: str = "", include_closed: bool = False) -> str:
    """All holdings with shares, average buy price, current price, value, gain/loss and weight.

    Args:
        group: only holdings of this theme (e.g. 'Tech'); partial names work. Empty = all.
        include_closed: also list positions that were fully sold.
    """
    d = portfolio()
    if not d:
        return NO_DATA
    pos = d["positions"]
    if group:
        pos = [p for p in pos if group.lower() in (p.get("group") or "").lower()]
        if not pos:
            return f"No holding in a theme matching '{group}'. Themes: " + ", ".join(g["group"] for g in d["groups"])
    out = ["name | ISIN | theme | shares | avg buy price | price | value | gain/loss | weight"]
    for p in pos:
        flag = f"  [{p['warning']}]" if p.get("warning") else ""
        out.append(f"{p['name']} | {p['isin']} | {p.get('group') or '-'} | {p['shares']:g} | {eur(p['avg_price'])} | "
                   f"{eur(p['price'])} ({p['price_date']}) | {eur(p['value'])} | {eur(p['pnl'], True)} ({pct(p['pnl_pct'])}) | "
                   f"{p['weight_pct']:.1f} %{flag}")
    if include_closed and d.get("closed_positions"):
        out += ["", "Closed positions:"]
        for p in d["closed_positions"]:
            out.append(f"{p['name']} | {p['isin']} | realized {eur(p['realized_pnl'], True)}")
    return "\n".join(out)


@mcp.tool()
def position_details(query: str) -> str:
    """Everything about one holding: every buy (DCA) with date, amount and price, average buy price,
    total invested, current value, gain/loss, and month-end value vs invested amount over time.

    Args:
        query: name (partial is fine), ISIN or Yahoo symbol, e.g. 'nvidia', 'US67066G1040', 'NVD.DE'.
    """
    d = portfolio()
    if not d:
        return NO_DATA
    hits = find(d["positions"] + d.get("closed_positions", []), query, ["isin", "yahoo_symbol", "name"])
    if not hits:
        return f"No holding matches '{query}'."
    if len(hits) > 1:
        return "Several holdings match, be more specific: " + "; ".join(f"{p['name']} ({p['isin']})" for p in hits)
    p = hits[0]
    buys = [b for b in p["buys"] if b["type"] in ("BUY", "PRIVATE_MARKET_BUY")]
    out = [f"{p['name']} — {p['isin']} — symbol {p.get('yahoo_symbol') or 'none (unlisted)'} — theme {p.get('group') or '-'}"]
    if p.get("shares"):
        out += [f"Shares: {p['shares']:g} | average buy price {eur(p['avg_price'])} | price {eur(p['price'])} on {p['price_date']}",
                f"Invested (cost basis): {eur(p['cost'])} | value {eur(p['value'])} | gain/loss {eur(p['pnl'], True)} ({pct(p['pnl_pct'])})"]
    if p.get("realized_pnl"):
        out.append(f"Realized gain/loss on sales: {eur(p['realized_pnl'], True)}")
    if p.get("warning"):
        out.append(f"Note: {p['warning']}")
    if buys:
        amounts = [b["amount"] for b in buys]
        months = len({b["date"][:7] for b in buys})
        out.append(f"\n{len(buys)} buys over {months} months, from {buys[0]['date']} to {buys[-1]['date']}: total "
                   f"{eur(sum(amounts))}, average {eur(sum(amounts) / len(amounts))}, largest {eur(max(amounts))}")
    out += ["", "Transactions (date | type | shares | price | amount):"]
    for b in p["buys"][-40:]:
        out.append(f"{b['date']} | {b['type']} | {b['shares']:g} | {eur(b['price'])} | {eur(b['amount'])}")
    if len(p["buys"]) > 40:
        out.append(f"... {len(p['buys']) - 40} older transactions not shown")
    h, dates = p["history"], d["dates"]
    out += ["", "Month-end value vs invested:"]
    for i, ds in enumerate(dates):
        if (i == len(dates) - 1 or dates[i + 1][:7] != ds[:7]) and (h["value"][i] or h["invested"][i]):
            out.append(f"{ds} | value {eur(h['value'][i])} | invested {eur(h['invested'][i])}")
    return "\n".join(out)


@mcp.tool()
def performance(period: str = "1m", target: str = "") -> str:
    """How value changed over a period, split into money you added (net buys) and the market effect.
    Also gives the best and worst day in the period.

    Args:
        period: '1w', '1m', '3m', '6m', 'ytd', '1y', 'all', or a start date 'YYYY-MM-DD'.
        target: empty for the whole portfolio, or a theme (e.g. 'Crypto') or a holding (name, ISIN or symbol).
    """
    d = portfolio()
    if not d:
        return NO_DATA
    dates = d["dates"]
    label = "Whole portfolio"
    if not target:
        value = [x["value"] for x in d["history"]]
        invested = [x["invested"] for x in d["history"]]
    else:
        g = find(d["groups"], target, ["group"])
        if len(g) == 1:
            label, value, invested = f"Theme {g[0]['group']}", g[0]["history"]["value"], g[0]["history"]["invested"]
        else:
            hits = find(d["positions"] + d.get("closed_positions", []), target, ["isin", "yahoo_symbol", "name"])
            if len(hits) != 1:
                names = [x["group"] for x in g] + [x["name"] for x in hits]
                return f"'{target}' matches {'nothing' if not names else 'several items: ' + ', '.join(names)}."
            p = hits[0]
            label, value, invested = p["name"], p["history"]["value"], p["history"]["invested"]
    last = date.fromisoformat(dates[-1])
    try:
        start = period_start(last, period)
    except ValueError:
        return "period must be 1w, 1m, 3m, 6m, ytd, 1y, all or a date YYYY-MM-DD."
    i0 = 0 if start is None else next((i for i, s in enumerate(dates) if s >= start.isoformat()), len(dates) - 1)
    while i0 < len(dates) - 1 and not value[i0] and not invested[i0]:
        i0 += 1                                    # start when the holding exists
    v0, v1, c0, c1 = value[i0], value[-1], invested[i0], invested[-1]
    added = c1 - c0
    market = (v1 - v0) - added
    base = v0 + max(0.0, added)
    days = [(dates[i], (value[i] - value[i - 1]) - (invested[i] - invested[i - 1])) for i in range(i0 + 1, len(dates))]
    out = [f"{label}, {dates[i0]} → {dates[-1]}",
           f"Value: {eur(v0)} → {eur(v1)} ({eur(v1 - v0, True)})",
           f"Net money added (buys − sales at cost): {eur(added, True)}",
           f"Market effect: {eur(market, True)}" + (f" ({pct(100 * market / base)})" if base else "")]
    if days:
        best, worst = max(days, key=lambda x: x[1]), min(days, key=lambda x: x[1])
        out.append(f"Best day: {best[0]} {eur(best[1], True)} | worst day: {worst[0]} {eur(worst[1], True)}")
    return "\n".join(out)


@mcp.tool()
def spending(start: str = "", end: str = "", flow: str = "Dépenses", category: str = "", merchant: str = "",
             top: int = 10) -> str:
    """Cash flows from the account, classified like the dashboard's 'Flux & dépenses' tab:
    totals by category, top merchants/counterparties and monthly totals. IBANs are never returned.

    Args:
        start: first month or day, 'YYYY-MM' or 'YYYY-MM-DD'. Empty = from the beginning.
        end: last month or day, same format. Empty = up to the latest transaction.
        flow: 'Dépenses' (card spending, default), 'Entrées' (money in), 'Investissements',
              'Virements sortants' (transfers out) or 'all'.
        category: only this category (partial name), e.g. 'Restaurants'.
        merchant: only this merchant (partial name), e.g. 'Uber Eats'; lists its transactions.
        top: how many merchants to list.
    """
    if not serve.CSV.exists():
        return NO_DATA
    rows = load_flows(serve.CSV)
    if start:
        rows = [r for r in rows if r["date"] >= start]
    if end:
        rows = [r for r in rows if r["date"][:len(end)] <= end]
    if flow and flow.lower() != "all":
        rows = [r for r in rows if r["flow"].lower() == flow.lower()]
    if category:
        rows = [r for r in rows if category.lower() in r["category"].lower()]
    if merchant:
        rows = [r for r in rows if merchant.lower() in r["label"].lower()]
    if not rows:
        return "No transaction matches these filters. Flows: Dépenses, Entrées, Investissements, Virements sortants."
    total = sum(r["amount"] for r in rows)
    months = sorted({r["date"][:7] for r in rows})
    out = [f"{len(rows)} transactions, {rows[0]['date'] if rows else ''} → {rows[-1]['date']}: total {eur(total)}, "
           f"{eur(total / len(months))} per month on average over {len(months)} months"]

    def table(key, n=None):
        agg = defaultdict(lambda: [0.0, 0])
        for r in rows:
            agg[r[key]][0] += r["amount"]
            agg[r[key]][1] += 1
        items = sorted(agg.items(), key=lambda kv: -kv[1][0])
        return [f"  {k}: {eur(v[0])} ({v[1]} tx, {100 * v[0] / total:.1f} %)" for k, v in items[:n]]

    if not category and not merchant:
        out += ["", "By category:"] + table("category")
    if not merchant:
        out += ["", f"Top {top}:"] + table("label", top)
    by_month = defaultdict(float)
    for r in rows:
        by_month[r["date"][:7]] += r["amount"]
    out += ["", "By month:"] + [f"  {m}: {eur(v)}" for m, v in sorted(by_month.items())]
    if merchant:
        amounts = sorted(r["amount"] for r in rows)
        out += ["", f"Average {eur(total / len(rows))}, median {eur(amounts[len(amounts) // 2])}, largest {eur(amounts[-1])}",
                "Transactions:"] + [f"  {r['date']} {r['label']} {eur(r['amount'])}" for r in rows[-30:]]
    return "\n".join(out)


@mcp.tool()
def load_export(csv_path: str) -> str:
    """Load a Trade Republic transactions export (CSV) from the user's disk and recompute everything:
    positions, prices, history and spending. The file is read locally and never sent to the chat.
    The previous export is kept as data/transactions.previous.csv.
    New ISINs are matched to Yahoo Finance symbols automatically (check them with list_positions).

    Only a file path is accepted. Never pass the file's content, and never ask the user to attach or
    paste the CSV in the chat (it contains IBANs): ask where the file is saved instead.

    Args:
        csv_path: path of the CSV file on the user's computer, e.g. '~/Downloads/export.csv' or
                  'C:\\Users\\me\\Downloads\\export.csv'.
    """
    if "\n" in csv_path or csv_path.count(",") > 3 or len(csv_path) > 1000:
        return ("Refused: this looks like the content of the export, not a file path. The export must not be "
                "shared in the chat. Ask the user where the file is saved on their computer and pass that path, "
                "or have them drop it on the local dashboard. Suggest they remove the pasted content from the chat.")
    path = Path(csv_path.strip().strip('"').strip("'")).expanduser()
    if not path.is_absolute():
        for base in (Path.home(), Path.home() / "Downloads"):
            if (base / path).is_file():
                path = base / path
                break
    if not path.is_file():
        return f"File not found: {path}"
    error = serve.save_export(path.read_text(encoding="utf-8-sig"))
    if error:
        return f"Not a Trade Republic transactions export. {error}"
    return rebuild_text(quiet(serve.rebuild, resolve_tickers=True))


@mcp.tool()
def refresh_prices(force: bool = False) -> str:
    """Fetch the latest closing prices from Yahoo Finance and recompute the portfolio.
    Prices are fetched at most once an hour unless force is true.
    """
    if not serve.CSV.exists():
        return NO_DATA
    return rebuild_text(quiet(serve.rebuild, force=force))


@mcp.tool()
def set_ticker(isin: str, yahoo_symbol: str = "", group: str = "") -> str:
    """Fix how a holding is priced or grouped, then recompute. The row is marked 'manuel' so automatic
    matching never overwrites it again.

    Args:
        isin: the holding's ISIN, e.g. 'IE00B4ND3602'.
        yahoo_symbol: Yahoo Finance symbol, preferably a EUR listing (e.g. 'PPFB.DE'). 'none' = unlisted
                      (valued at the last price seen in the export). Empty = keep the current one.
        group: theme used to group holdings (e.g. 'Tech', 'Gold'). Empty = keep the current one.
    """
    table = tickers.read_table(serve.TICKERS)
    row = table.get(isin.strip().upper())
    if not row:
        return f"ISIN {isin} is not in data/tickers.csv. Load an export that contains it first."
    if yahoo_symbol:
        sym = "" if yahoo_symbol.lower() == "none" else yahoo_symbol.strip()
        ccy = ""
        if sym:
            px, ccy = quiet(tickers.last_close, sym)
            if px is None:
                return f"Yahoo Finance has no price for '{sym}'. Nothing changed."
        row.update(yahoo_symbol=sym, currency=ccy or "", note="")
    if group:
        row["groupe"] = group.strip()
    row["source"] = "manuel"
    tickers.write_table(serve.TICKERS, table)
    if not serve.CSV.exists():
        return "Saved."
    return "Saved. " + rebuild_text(quiet(serve.rebuild))


if __name__ == "__main__":
    mcp.run()
