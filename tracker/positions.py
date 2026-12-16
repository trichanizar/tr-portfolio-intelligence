"""Reconstitution des positions depuis un export CSV Trade Republic.

Règles identiques à celles validées dans l'ancien index.html (voir BRIEF).
"""
import csv
from dataclasses import dataclass, field

EPS = 1e-6
SHARE_TYPES = {"BUY", "SELL", "BONUS_ISSUE", "BONUS_ISSUE_CANCELLED", "MIGRATION"}
PASSIVE_TYPES = {"INTEREST_PAYMENT", "BENEFITS_SAVEBACK", "BONUS", "STOCKPERK"}


def num(s):
    """Convertit un champ CSV en float ; vide ou invalide -> 0.0."""
    if s is None or str(s).strip() == "":
        return 0.0
    try:
        return float(str(s).replace(",", "."))
    except ValueError:
        return 0.0


@dataclass
class Position:
    symbol: str
    name: str = ""
    asset_class: str = ""
    shares: float = 0.0
    cost: float = 0.0
    last_price: float = 0.0
    last_price_date: str = ""
    last_trade_date: str = ""
    fees: float = 0.0
    realized_pnl: float = 0.0

    @property
    def avg_price(self):
        return self.cost / self.shares if self.shares > EPS else 0.0


@dataclass
class Result:
    positions: dict = field(default_factory=dict)   # toutes les positions (même fermées)
    movements: list = field(default_factory=list)   # dicts date/symbol/type/shares/cost/cash/price (historique, DCA)
    net_invested: float = 0.0
    passive_income: float = 0.0
    realized_pnl: float = 0.0
    rows: int = 0
    date_from: str = ""
    date_to: str = ""

    @property
    def open_positions(self):
        return {s: p for s, p in self.positions.items() if p.shares > EPS}


def read_rows(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def reconstruct(rows):
    rows = [r for r in rows if r.get("date")]
    rows.sort(key=lambda r: r.get("datetime") or r["date"])
    res = Result(rows=len(rows))
    if rows:
        res.date_from, res.date_to = rows[0]["date"], rows[-1]["date"]

    for r in rows:
        t = r.get("type", "")
        amount, fee, tax = num(r.get("amount")), num(r.get("fee")), num(r.get("tax"))

        # --- indicateurs cash cumulés (règle 7)
        if t in ("BUY", "SELL", "PRIVATE_MARKET_BUY"):
            res.net_invested += -(amount + fee)
        if t in PASSIVE_TYPES:
            res.passive_income += amount
        elif t == "DIVIDEND":
            res.passive_income += amount + tax

        # --- mouvements de parts (règles 1 à 5)
        sym, shares_raw = (r.get("symbol") or "").strip(), (r.get("shares") or "").strip()
        if t == "DIVIDEND" or not sym or not shares_raw or t not in SHARE_TYPES:
            continue
        sh, px = num(shares_raw), num(r.get("price"))
        p = res.positions.setdefault(sym, Position(sym))
        p.name = r.get("name") or p.name
        p.asset_class = r.get("asset_class") or p.asset_class
        if px and (t in ("BUY", "SELL") or not p.last_trade_date):
            # le dernier prix suit les vrais achats/ventes ; un prix de MIGRATION/bonus n'est qu'un dernier recours
            p.last_price, p.last_price_date = px, r["date"]
            p.last_trade_date = r["date"] if t in ("BUY", "SELL") else ""

        if t == "BUY":
            cost = -amount if r.get("amount", "").strip() != "" else sh * px
            p.cost += cost
            p.shares += sh
            p.fees += -fee
            res.movements.append(dict(date=r["date"], symbol=sym, type=t, shares=sh, cost=cost,
                                      cash=cost - fee if r.get("amount", "").strip() != "" else cost, price=px))
        elif t == "SELL":
            s = abs(sh)
            removed = p.cost * min(1.0, s / p.shares) if p.shares > 0 else 0.0
            p.cost -= removed
            p.shares -= s
            p.fees += -fee
            gain = amount - removed
            p.realized_pnl += gain
            res.realized_pnl += gain
            res.movements.append(dict(date=r["date"], symbol=sym, type=t, shares=-s, cost=-removed,
                                      cash=-(amount + fee), price=px))
        else:  # BONUS_ISSUE, BONUS_ISSUE_CANCELLED, MIGRATION : parts à coût nul
            p.shares += sh
            res.movements.append(dict(date=r["date"], symbol=sym, type=t, shares=sh, cost=0.0, cash=0.0, price=px))
    return res


def load(path):
    return reconstruct(read_rows(path))
