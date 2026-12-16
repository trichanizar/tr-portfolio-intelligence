"""Point d'entrée : construit public/portfolio.json.

Usage : python -m tracker.build [--force] [--crypto-only]
  --force        ignore la limite d'un passage Yahoo par heure
  --crypto-only  ne récupère que les cours crypto (passage du week-end) ; le JSON est reconstruit en entier
"""
import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from tracker import prices
from tracker.positions import EPS, load
from tracker.tickers import read_table

ROOT = Path(__file__).resolve().parent.parent
TZ = ZoneInfo("Europe/Brussels")
STALE_DAYS = 5


def r2(x):
    return round(float(x), 2)


def pct(a, b):
    return round(a / b * 100, 2) if b else 0.0


def daily_cumsum(df_col, idx):
    """Somme cumulée de mouvements datés, étalée sur l'index journalier."""
    if df_col.empty:
        return pd.Series(0.0, index=idx)
    s = df_col.groupby(level=0).sum().cumsum()
    return s.reindex(idx.union(s.index)).ffill().reindex(idx).fillna(0.0)


def unadjust(y, splits, moves):
    """Yahoo ajuste tout l'historique pour les divisions d'actions ; le CSV, lui, garde les parts d'avant
    jusqu'à la date où le courtier inscrit les nouvelles parts (BONUS_ISSUE / STOCK_SPLIT).
    On remet donc les cours à l'échelle d'avant la division jusqu'à cette date d'inscription."""
    if y.empty or splits.empty or moves.empty:
        return y
    y = y.copy()
    ca = moves[moves["type"].isin(["BONUS_ISSUE", "STOCK_SPLIT"])].index
    for d, ratio in splits.items():
        if d <= moves.index.min():
            continue                      # division avant votre premier achat : rien à corriger
        near = [c for c in ca if d - pd.Timedelta(days=5) <= c <= d + pd.Timedelta(days=120)]
        switch = min(near) if near else d
        y[y.index < switch] *= ratio
    return y


def build(csv_path, tickers_path, out_path, force=False, crypto_only=False):
    res = load(csv_path)
    table = read_table(tickers_path)
    mv = pd.DataFrame(res.movements)
    mv["date"] = pd.to_datetime(mv["date"])

    # ---- symboles Yahoo à récupérer, chacun depuis son premier mouvement
    first = mv.groupby("symbol")["date"].min()
    ysym, ccy = {}, {}
    for isin in res.positions:
        row = table.get(isin, {})
        if row.get("yahoo_symbol"):
            ysym[isin], ccy[isin] = row["yahoo_symbol"], row.get("currency") or "EUR"
    want = {}
    for isin, s in ysym.items():
        if crypto_only and not s.endswith("-EUR") and isin != "BTC":
            continue
        want[s] = min(want.get(s, first[isin].date()), first[isin].date())
        pair = prices.fx_symbol(ccy[isin])
        if pair and not crypto_only:
            want[pair] = min(want.get(pair, first[isin].date()), first[isin].date())
    cache, status = prices.update(want, force=force)

    # ---- index journalier : du premier mouvement jusqu'au dernier cours connu (au plus aujourd'hui)
    series = {isin: unadjust(prices.clean(prices.eur_series(cache, s, ccy[isin])),
                             prices.splits(cache, s), mv[mv["symbol"] == isin].set_index("date"))
              for isin, s in ysym.items()}
    cleaned = {isin: n for isin, s in ysym.items()
               if (n := len(prices.eur_series(cache, s, ccy[isin])) - len(series[isin]))}
    if cleaned:
        print("Cours aberrants écartés :", cleaned)
    last_quote = max([s.index.max() for s in series.values() if not s.empty] + [mv["date"].max()])
    end = min(pd.Timestamp(date.today()), last_quote)
    idx = pd.date_range(mv["date"].min(), end, freq="D")

    per = {}
    for isin, p in res.positions.items():
        m = mv[mv["symbol"] == isin].set_index("date")
        shares = daily_cumsum(m["shares"], idx)
        cost = daily_cumsum(m["cost"], idx)
        # prix CSV des vrais achats/ventes, sinon tout prix renseigné (dernier recours)
        trades = m[(m["price"] > 0) & m["type"].isin(["BUY", "SELL"])]
        csv_px = (trades if not trades.empty else m[m["price"] > 0])["price"].groupby(level=0).last()
        csv_daily = csv_px.reindex(idx.union(csv_px.index)).ffill().reindex(idx)
        y = series.get(isin, pd.Series(dtype=float))
        if not y.empty:
            px = y.reindex(idx.union(y.index)).ffill().reindex(idx).fillna(csv_daily)
        else:
            px = csv_daily
        px = px.bfill().fillna(0.0)   # avant le tout premier prix : parts = 0 de toute façon
        per[isin] = dict(p=p, shares=shares, cost=cost, px=px, value=shares * px, y=y, m=m)

    tot_value = sum(d["value"] for d in per.values())
    tot_cost = sum(d["cost"] for d in per.values())

    # ---- positions
    out_pos, closed = [], []
    for isin, d in per.items():
        p, y, row = d["p"], d["y"], table.get(isin, {})
        last_px = float(d["px"].iloc[-1])
        if isin not in ysym or y.empty:
            src, pdate = "csv", p.last_price_date
            prev = last_px
            warn = f"Valeur de part du dernier export ({p.last_price_date})"
        else:
            src = "cache" if status.get(ysym[isin]) == "fail" else "yahoo"
            pdate = y.index[-1].date().isoformat()
            prev = float(y.iloc[-2]) if len(y) > 1 else last_px
            last_px = float(y.iloc[-1])
            warn = None
            if src == "cache":
                warn = f"Cours du cache au {pdate} (échec Yahoo)"
            elif (pd.Timestamp(date.today()) - y.index[-1]).days > STALE_DAYS:
                warn = f"Dernier cours Yahoo ancien ({pdate})"
        hist = {"shares": [round(float(v), 6) for v in d["shares"]],
                "value": [r2(v) for v in d["value"]],
                "invested": [r2(v) for v in d["cost"]],
                "price": [round(float(v), 4) for v in d["px"]]}
        buys = [{"date": k.date().isoformat(), "type": r.type, "shares": round(float(r.shares), 6),
                 "price": round(float(r.price), 4), "amount": r2(r.cash)}
                for k, r in d["m"].iterrows() if r.type in ("BUY", "SELL")]
        base = {"isin": isin, "name": p.name, "asset_class": p.asset_class, "group": row.get("groupe") or "Autres",
                "yahoo_symbol": ysym.get(isin, ""), "realized_pnl": r2(p.realized_pnl), "fees": r2(p.fees),
                "buys": buys, "history": hist}
        if p.shares <= EPS:
            closed.append(base)
            continue
        value = p.shares * last_px
        out_pos.append({**base, "shares": round(p.shares, 6), "cost": r2(p.cost), "avg_price": round(p.avg_price, 4),
                        "price": round(last_px, 4), "price_date": pdate, "price_source": src,
                        "value": r2(value), "pnl": r2(value - p.cost), "pnl_pct": pct(value - p.cost, p.cost),
                        "day_change": r2(p.shares * (last_px - prev)), "day_change_pct": pct(last_px - prev, prev),
                        "weight_pct": 0.0, "warning": warn})

    value = sum(x["value"] for x in out_pos)
    cost = sum(x["cost"] for x in out_pos)
    for x in out_pos:
        x["weight_pct"] = pct(x["value"], value)
    out_pos.sort(key=lambda x: -x["value"])
    day = sum(x["day_change"] for x in out_pos)
    peak = float(tot_value.max()) if len(tot_value) else 0.0

    # ---- allocation par classe d'actif et par groupe
    def agg(key):
        g = {}
        for x in out_pos:
            a = g.setdefault(x[key], {"value": 0.0, "cost": 0.0, "isins": []})
            a["value"] += x["value"]; a["cost"] += x["cost"]; a["isins"].append(x["isin"])
        return g

    allocation = [{"asset_class": k, "value": r2(v["value"]), "weight_pct": pct(v["value"], value)}
                  for k, v in sorted(agg("asset_class").items(), key=lambda kv: -kv[1]["value"])]
    groups = []
    all_by_group = {}
    for x in out_pos + closed:
        all_by_group.setdefault(x["group"], []).append(x["isin"])
    open_groups = agg("group")
    for g, isins in all_by_group.items():
        v = open_groups.get(g, {"value": 0.0, "cost": 0.0})
        gv = sum(per[i]["value"] for i in isins)
        gc = sum(per[i]["cost"] for i in isins)
        groups.append({"group": g, "value": r2(v["value"]), "cost": r2(v["cost"]), "pnl": r2(v["value"] - v["cost"]),
                       "pnl_pct": pct(v["value"] - v["cost"], v["cost"]), "weight_pct": pct(v["value"], value),
                       "isins": isins, "history": {"value": [r2(a) for a in gv], "invested": [r2(a) for a in gc]}})
    groups.sort(key=lambda x: -x["value"])

    doc = {
        "generated_at": datetime.now(TZ).isoformat(timespec="seconds"),
        "source_csv": {"rows": res.rows, "from": res.date_from, "to": res.date_to},
        "prices": {"last_success": prices.read_meta().get("last_success"),
                   "failed": [s for s, v in status.items() if v == "fail"]},
        "totals": {"value": r2(value), "cost": r2(cost), "pnl": r2(value - cost), "pnl_pct": pct(value - cost, cost),
                   "realized_pnl": r2(res.realized_pnl), "passive_income": r2(res.passive_income),
                   "net_invested": r2(res.net_invested),
                   "day_change": r2(day), "day_change_pct": pct(day, value - day),
                   "peak_value": r2(peak), "drawdown_pct": pct(float(tot_value.iloc[-1]) - peak, peak) if peak else 0.0},
        "positions": out_pos,
        "closed_positions": closed,
        "allocation": allocation,
        "groups": groups,
        "history": [{"date": d.date().isoformat(), "value": r2(v), "invested": r2(c)}
                    for d, v, c in zip(idx, tot_value, tot_cost)],
        "dates": [d.date().isoformat() for d in idx],   # index commun des séries history des positions et groupes
    }
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return doc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=ROOT / "data" / "transactions.csv")
    ap.add_argument("--tickers", default=ROOT / "data" / "tickers.csv")
    ap.add_argument("--out", default=ROOT / "public" / "portfolio.json")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--crypto-only", action="store_true")
    a = ap.parse_args()
    doc = build(a.csv, a.tickers, a.out, a.force, a.crypto_only)
    t = doc["totals"]
    print(f"{datetime.now(TZ):%Y-%m-%d %H:%M} portfolio.json : {len(doc['positions'])} positions, "
          f"valeur {t['value']:.2f} €, coût {t['cost']:.2f} €, +/- {t['pnl']:.2f} € ({t['pnl_pct']} %), "
          f"échecs cours : {doc['prices']['failed'] or 'aucun'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
