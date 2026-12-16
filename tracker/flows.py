"""Flux d'argent (dépenses, entrées, virements) classés comme dans l'onglet « Flux & dépenses » du dashboard.

Même règles que classify() dans public/index.html : à garder synchronisées.
Les IBAN ne sont jamais lus ni renvoyés.
"""
import re

from tracker.positions import num, read_rows

MCC = [
    ("Restaurants & bars", [5811, 5812, 5813, 5814, 5462, 763, 7399, 5441]),
    ("Courses & quotidien", [5411, 5499, 5422, 5451, 5921, 5331, 5310, 5992, 5193]),
    ("Transport", [4111, 4112, 4121, 4131, 4784, 4789, 5541, 5542, 5552, 7523, 7512, 7519, 9222, 8062, 7372, 4011]),
    ("Voyages & hôtels", [7011, 4511, 4722, 4411, 7033]),
    ("Sorties & loisirs", [7922, 7929, 7932, 7933, 7941, 7991, 7992, 7994, 7996, 7997, 7998, 7999, 7832, 7841, 5816,
                           5945, 5947, 3425, 5045, 7299]),
    ("Shopping", [5311, 5309, 5611, 5621, 5631, 5641, 5651, 5655, 5661, 5691, 5699, 5941, 5942, 5943, 5944, 5945, 5948,
                  5965, 5964, 5999, 5732, 5722, 5719, 5712, 5251, 5200, 5994, 5996, 5192, 5977]),
    ("Tech & abonnements", [5734, 5817, 5818, 4816, 4814, 4812, 4899, 5968, 5815]),
    ("Santé & soins", [5912, 5122, 8011, 8021, 8031, 8041, 8042, 8043, 8049, 8050, 8071, 8099, 7230, 7298]),
    ("Finance & trading", [6211, 6012, 6051, 6540, 8999]),
    ("Administratif & dons", [9399, 9405, 9311, 9211, 8398, 8699, 8661]),
]
MMAP = {}
for _name, _codes in MCC:
    for _c in _codes:
        MMAP.setdefault(_c, _name)

AC = {"STOCK": "Actions", "FUND": "ETF & fonds", "CRYPTO": "Crypto", "PRIVATE_FUND": "Private markets",
      "BOND": "Obligations", "DERIVATIVE": "Dérivés"}
PASSIF = {"INTEREST_PAYMENT": "Intérêts", "DIVIDEND": "Dividendes", "BENEFITS_SAVEBACK": "Saveback",
          "BONUS": "Bonus", "STOCKPERK": "Stockperk"}
KNOWN = [(r"UBER.*EATS", "Uber Eats"), (r"UBER|UBR\*", "Uber"), (r"CLAUDE|ANTHROPIC", "Anthropic (Claude)"),
         (r"AMAZON|AMZ\*", "Amazon"), (r"RYANAIR", "Ryanair"), (r"TICKETSWAP", "TicketSwap"), (r"PLAYTOMIC", "Playtomic")]


def title(s):
    return re.sub(r"(^|[\s'&\-.])(\w)", lambda m: m.group(1) + m.group(2).upper(), s.lower())


def mcc_category(code):
    try:
        c = int(float(code))
    except (TypeError, ValueError):
        c = 0
    if not c:
        return "Remboursements & divers"
    if c in MMAP:
        return MMAP[c]
    if 3000 <= c <= 3350 or 3501 <= c <= 3999:
        return "Voyages & hôtels"
    if 3351 <= c <= 3500:
        return "Transport"
    return "Autres dépenses"


def merchant(name):
    if not name:
        return "Inconnu"
    u = name.upper()
    for pattern, label in KNOWN:
        if re.search(pattern, u):
            return label
    s = re.sub(r"^(SUMUP|ZETTLE_|MOLLIE|PAY|SQ|SP|G|HPY|WWW\.)\s*\*\s*", "", u)
    s = re.sub(r"\*.*$", "", s)
    s = " ".join(w for w in s.split() if not re.search(r"\d", w)).strip()
    return title(s or u)


def classify(r):
    """(flux, catégorie, libellé, montant positif) ou None. Flux : Dépenses, Investissements, Entrées, Virements sortants."""
    if r.get("amount", "") == "" and r.get("fee", "") == "" and r.get("tax", "") == "":
        return None
    v = num(r.get("amount")) + num(r.get("fee")) + num(r.get("tax"))
    if not v:
        return None
    t = r.get("type", "")
    if t.startswith("CARD_TRANSACTION"):
        return "Dépenses", mcc_category(r.get("mcc_code")), merchant(r.get("name")), -v
    if t in ("BUY", "SELL", "PRIVATE_MARKET_BUY") or r.get("category") == "TRADING":
        return "Investissements", AC.get(r.get("asset_class"), "Autres placements"), r.get("name") or r.get("symbol") or "Inconnu", -v
    if t in PASSIF:
        return "Entrées", "Revenus passifs & bonus", PASSIF[t], v
    who = title(r.get("counterparty_name") or r.get("name") or "Inconnu")
    if v > 0:
        return "Entrées", "Virements reçus", who, v
    return "Virements sortants", "Virements & retraits", who, -v


def load_flows(path):
    out = []
    for r in read_rows(path):
        c = classify(r)
        if c and r.get("date"):
            out.append({"date": r["date"], "flow": c[0], "category": c[1], "label": c[2], "amount": round(c[3], 2),
                        "_t": r.get("datetime") or r["date"]})
    out.sort(key=lambda f: f.pop("_t"))
    return out
