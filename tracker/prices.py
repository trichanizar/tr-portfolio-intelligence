"""Cours de clôture journaliers via yfinance, avec cache parquet et conversion en EUR.

- Un seul appel groupé yf.download pour tous les symboles manquants.
- Le cache (data/prices_cache.parquet) garde les clôtures en devise d'origine,
  une colonne par symbole Yahoo (y compris les paires de change EURxxx=X).
- Pas plus d'un passage Yahoo par heure (data/prices_meta.json).
"""
import json
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "prices_cache.parquet"
META = ROOT / "data" / "prices_meta.json"
MIN_INTERVAL = timedelta(hours=1)
RETRIES = 3
SPLIT = "SPLIT:"   # préfixe des colonnes du cache qui gardent les divisions d'actions
TZ = ZoneInfo("Europe/Brussels")


def fx_symbol(currency):
    """Paire de change Yahoo donnant « combien de <devise> pour 1 EUR »."""
    if currency in (None, "", "EUR"):
        return None
    if currency == "GBp":
        currency = "GBP"
    return f"EUR{currency}=X"


def read_cache():
    if CACHE.exists():
        df = pd.read_parquet(CACHE)
        df.index = pd.to_datetime(df.index)
        return df
    return pd.DataFrame()


def write_cache(df):
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    df.sort_index().to_parquet(CACHE)


def read_meta():
    try:
        return json.loads(META.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_meta(meta):
    META.parent.mkdir(parents=True, exist_ok=True)
    META.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")


def _download(symbols, start):
    """yf.download groupé avec 3 tentatives.

    Renvoie {symbole: clôtures} et, pour les titres, {"SPLIT:symbole": ratios de division (0 = aucun)}.
    """
    import yfinance as yf

    out = {}
    todo = list(symbols)
    for attempt in range(RETRIES):
        if not todo:
            break
        try:
            df = yf.download(todo, start=start, interval="1d", auto_adjust=False,
                             group_by="ticker", progress=False, threads=True, actions=True)
        except Exception:
            df = pd.DataFrame()
        for s in list(todo):
            try:
                sub = df[s] if isinstance(df.columns, pd.MultiIndex) else df
                col = sub["Close"].dropna()
            except Exception:
                continue
            if not col.empty:
                col.index = pd.to_datetime(col.index).tz_localize(None).normalize()
                out[s] = col.astype(float)
                if not s.endswith("=X") and "Stock Splits" in sub:
                    sp = sub["Stock Splits"].fillna(0.0)
                    sp.index = pd.to_datetime(sp.index).tz_localize(None).normalize()
                    out[SPLIT + s] = sp.reindex(col.index).fillna(0.0).astype(float)
                todo.remove(s)
        if todo and attempt < RETRIES - 1:
            time.sleep(5 * (attempt + 1))   # attente croissante : 5 s, 10 s
    return out


def update(symbols_start, force=False):
    """Complète le cache pour {symbole: date de début}.

    Renvoie (cache, statut) où statut = {symbole: "ok" | "fail" | "skipped"}.
    Un symbole en échec garde ses anciennes valeurs du cache.
    """
    meta = read_meta()
    cache = read_cache()
    now = datetime.now(TZ)
    last = meta.get("last_attempt")
    last_dt = datetime.fromisoformat(last) if last else None
    if last_dt and last_dt.tzinfo is None:
        last_dt = last_dt.replace(tzinfo=TZ)
    old_status = meta.get("status", {})

    def cached(s):
        has_splits = s.endswith("=X") or SPLIT + s in cache.columns
        return s in cache.columns and cache[s].notna().any() and has_splits

    recent = not force and last_dt and now - last_dt < MIN_INTERVAL
    to_fetch = symbols_start
    if recent:
        # moins d'une heure : on ne redemande pas les cours déjà en cache, seulement les titres nouveaux
        to_fetch = {s: d for s, d in symbols_start.items() if not cached(s)}
        if not to_fetch:
            print(f"Cours déjà récupérés à {last[11:16]} : moins d'une heure, on réutilise le cache.")
            return cache, {s: old_status.get(s, "skipped") for s in symbols_start}
        print(f"Cours récupérés il y a moins d'une heure : seuls les nouveaux titres sont demandés ({len(to_fetch)}).")

    # pour chaque symbole : depuis sa date de début, ou depuis la fin du cache moins quelques jours
    groups = {}
    for s, start in to_fetch.items():
        if cached(s):
            start = (cache[s].dropna().index.max() - timedelta(days=5)).date()
        groups.setdefault(str(start), []).append(s)

    fetched = {}
    for start in sorted(groups):          # un appel groupé par date de départ (souvent un seul)
        fetched.update(_download(groups[start], start))

    if fetched:
        new = pd.DataFrame(fetched)
        cache = new.combine_first(cache) if not cache.empty else new
        write_cache(cache)

    status = {s: ("ok" if s in fetched else "fail") if s in to_fetch else old_status.get(s, "skipped")
              for s in symbols_start}
    failed = [s for s, v in status.items() if v == "fail"]
    today = now.date().isoformat()
    if failed:
        days = meta.get("failure_days", [])
        if today not in days:
            days.append(today)
        meta["failure_days"] = days[-10:]
    elif not recent:                      # passage partiel : la date des autres cours ne change pas
        meta["failure_days"] = []
        meta["last_success"] = now.isoformat(timespec="seconds")
    if not recent:
        meta["last_attempt"] = now.isoformat(timespec="seconds")
    meta.update(status=status, failed=failed)
    write_meta(meta)
    return cache, status


def eur_series(cache, symbol, currency):
    """Clôtures d'un symbole converties en EUR (index = jours de cotation)."""
    if symbol not in cache.columns:
        return pd.Series(dtype=float)
    s = cache[symbol].dropna()
    if currency == "GBp":
        s = s / 100
    pair = fx_symbol(currency)
    if pair:
        if pair not in cache.columns:
            return pd.Series(dtype=float)
        fx = cache[pair].dropna().reindex(s.index.union(cache[pair].dropna().index)).ffill().reindex(s.index)
        s = (s / fx).dropna()   # prix en devise / (devise pour 1 EUR) = prix en EUR
    return s


def splits(cache, symbol):
    """Divisions d'actions connues de Yahoo : Series date -> ratio (ex. 3.0 pour 1 action -> 3)."""
    col = cache.get(SPLIT + symbol)
    if col is None:
        return pd.Series(dtype=float)
    col = col.dropna()
    return col[(col > 0) & (col != 1)]


def clean(s, window=21, jump=0.35, flat_jump=0.10, flat_run=4):
    """Écarte les cours aberrants de Yahoo (remplacés ensuite par le dernier cours valide).

    - écart de plus de 35 % avec la médiane des 21 jours autour ;
    - ou palier figé : cours identique au moins 4 jours de suite, à plus de 10 % des cours voisins.
    """
    if len(s) < window:
        return s
    med = s.rolling(window, center=True, min_periods=window // 2).median()
    dev = (s / med - 1).abs()
    bad = dev > jump
    # paliers figés : au moins 4 cours identiques, à plus de 10 % du cours d'avant ET de celui d'après
    run_id = (s != s.shift()).cumsum()
    for _, run in s.groupby(run_id):
        if len(run) < flat_run:
            continue
        i0, i1 = s.index.get_loc(run.index[0]), s.index.get_loc(run.index[-1])
        neighbours = ([s.iloc[i0 - 1]] if i0 > 0 else []) + ([s.iloc[i1 + 1]] if i1 + 1 < len(s) else [])
        if neighbours and all(abs(run.iloc[0] / v - 1) > flat_jump for v in neighbours):
            bad[run.index] = True
    return s[~bad]
