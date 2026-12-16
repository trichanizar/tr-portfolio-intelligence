"""Correspondance ISIN -> symbole Yahoo, écrite dans data/tickers.csv.

Une ligne marquée source=manuel n'est jamais modifiée par le script.
Usage : python -m tracker.tickers [--csv data/transactions.csv] [--tickers data/tickers.csv] [--recheck]
"""
import argparse
import csv
import io
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from tracker.positions import load

ROOT = Path(__file__).resolve().parent.parent
FIELDS = ["isin", "name", "yahoo_symbol", "currency", "source", "note", "groupe"]  # groupe : thème libre (Tech, Santé…), modifiable à la main
SUFFIX_ORDER = [".DE", ".F", ".AS", ".PA", ".MI"]   # places préférées (cotation en EUR)
CHECK_TOLERANCE = 0.25
UNLISTED = {"LU3170240538"}  # ELTIF Private Equity : non coté
CRYPTO = {"BTC": "BTC-EUR"}
SEARCH_URL = "https://query2.finance.yahoo.com/v1/finance/search?q={q}&quotesCount=20&newsCount=0"


def search(query, retries=3):
    url = SEARCH_URL.format(q=urllib.parse.quote(query))
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.load(r).get("quotes", [])
        except Exception:
            time.sleep(2 ** i)
    return []


def rank(symbol):
    for i, suf in enumerate(SUFFIX_ORDER):
        if symbol.upper().endswith(suf):
            return i
    return len(SUFFIX_ORDER)


def last_close(symbol):
    """(dernier cours, devise) via yfinance, ou (None, None)."""
    import yfinance as yf
    try:
        t = yf.Ticker(symbol)
        h = t.history(period="10d", interval="1d", auto_adjust=False)
        if h.empty:
            return None, None
        return float(h["Close"].dropna().iloc[-1]), t.fast_info.get("currency")
    except Exception:
        return None, None


def fx_to_eur(currency):
    """Combien d'EUR vaut 1 unité de `currency` (GBp = pence -> /100)."""
    if currency in (None, "EUR"):
        return 1.0
    if currency == "GBp":
        return fx_to_eur("GBP") / 100
    px, _ = last_close(f"EUR{currency}=X")
    return 1.0 / px if px else None


def candidates(isin, name):
    """Symboles candidats, meilleurs d'abord : places EUR préférées, puis cotation principale."""
    primary = search(isin)
    seen, quotes = set(), []
    names = [q.get("longname") or q.get("shortname") for q in primary[:1]] + [name]
    for q in primary + [x for n in names if n for x in search(n)]:
        s = q.get("symbol")
        if s and s not in seen and q.get("quoteType") in ("EQUITY", "ETF", "MUTUALFUND", "CRYPTOCURRENCY"):
            seen.add(s)
            quotes.append(q["symbol"])
    primary_sym = primary[0]["symbol"] if primary else None
    preferred = sorted([s for s in quotes if rank(s) < len(SUFFIX_ORDER)], key=rank)
    return preferred + ([primary_sym] if primary_sym and primary_sym not in preferred else [])


def check(symbol, csv_price):
    """Compare le dernier cours Yahoo (en EUR) au dernier prix du CSV. -> (ecart|None, devise, cours_eur|None)."""
    px, ccy = last_close(symbol)
    if px is None:
        return None, ccy, None
    rate = fx_to_eur(ccy)
    if rate is None:
        return None, ccy, None
    eur = px * rate
    return (eur / csv_price - 1 if csv_price else None), ccy, eur


def read_table(path):
    if not Path(path).exists():
        return {}
    # utf-8-sig et « ; » : le fichier a pu être réenregistré par Excel (Windows, réglages français)
    with open(path, encoding="utf-8-sig", newline="") as f:
        text = f.read()
    first = text.split("\n", 1)[0]
    delim = ";" if first.count(";") > first.count(",") else ","
    return {r["isin"]: r for r in csv.DictReader(io.StringIO(text), delimiter=delim) if r.get("isin")}


def write_table(path, table):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        for r in sorted(table.values(), key=lambda r: r["name"].lower()):
            w.writerow({k: r.get(k, "") for k in FIELDS})


def flag(gap):
    return gap is not None and abs(gap) > CHECK_TOLERANCE


def resolve(csv_path, tickers_path, recheck=False):
    res = load(csv_path)
    table = read_table(tickers_path)
    flagged = []
    for isin, p in sorted(res.positions.items(), key=lambda kv: kv[1].name):
        row = table.get(isin)
        if row and row["source"] == "manuel":
            continue                              # jamais écraser le manuel
        if row and row["yahoo_symbol"] and not recheck:
            continue
        row = {"isin": isin, "name": p.name, "yahoo_symbol": "", "currency": "", "source": "auto", "note": "",
               "groupe": (table.get(isin) or {}).get("groupe", "")}
        if isin in UNLISTED:
            row.update(source="manuel", note="Non coté (ELTIF) : valorisé au dernier prix du CSV")
        elif isin in CRYPTO:
            sym = CRYPTO[isin]
            gap, ccy, _ = check(sym, p.last_price)
            row.update(yahoo_symbol=sym, currency=ccy or "EUR")
            if flag(gap):
                row["note"] = f"ECART {gap:+.0%} vs dernier prix CSV"
        else:
            best = None
            for sym in candidates(isin, p.name):
                gap, ccy, _ = check(sym, p.last_price)
                if gap is None and ccy is None:
                    continue                      # aucune donnée Yahoo pour ce symbole
                if best is None:
                    best = (sym, ccy, gap)
                if not flag(gap):
                    best = (sym, ccy, gap)
                    break
            if best:
                sym, ccy, gap = best
                row.update(yahoo_symbol=sym, currency=ccy or "")
                if flag(gap):
                    row["note"] = f"ECART {gap:+.0%} vs dernier prix CSV : à vérifier"
            else:
                row["note"] = "Aucun symbole trouvé : à renseigner à la main"
        if row["note"].startswith(("ECART", "Aucun")):
            flagged.append(row)
        table[isin] = row
        write_table(tickers_path, table)          # sauvegarde au fil de l'eau
        print(f"{isin:14} {p.name[:34]:34} -> {row['yahoo_symbol'] or '-':12} {row['currency']:4} {row['note']}", flush=True)
        time.sleep(0.5)
    write_table(tickers_path, table)
    return table, flagged


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=ROOT / "data" / "transactions.csv")
    ap.add_argument("--tickers", default=ROOT / "data" / "tickers.csv")
    ap.add_argument("--recheck", action="store_true", help="refaire la recherche des lignes auto")
    a = ap.parse_args()
    _, flagged = resolve(a.csv, a.tickers, a.recheck)
    print(f"\n{len(flagged)} ligne(s) à vérifier.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
