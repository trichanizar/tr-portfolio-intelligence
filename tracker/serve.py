"""Serveur local (uniquement sur cet ordinateur, 127.0.0.1) : dashboard + recalcul à la demande.

Usage : python -m tracker.serve [--port 8765] [--no-build] [--open]

- GET  /                      -> public/ (dashboard, portfolio.json)
- GET  /data/transactions.csv -> votre export (jamais exposé hors de cette machine)
- GET  /api/status            -> le dashboard sait qu'il peut recalculer
- POST /api/upload            -> remplace data/transactions.csv, complète tickers.csv, reconstruit portfolio.json
- POST /api/refresh           -> met à jour les cours (une fois par heure au plus) et reconstruit portfolio.json
"""
import argparse
import csv
import io
import json
import shutil
import sys
import threading
import urllib.request
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tracker import build as builder
from tracker import tickers

ROOT = Path(__file__).resolve().parent.parent
PUBLIC = ROOT / "public"
CSV = ROOT / "data" / "transactions.csv"
TICKERS = ROOT / "data" / "tickers.csv"
OUT = PUBLIC / "portfolio.json"
MAX_UPLOAD = 30 * 1024 * 1024
REQUIRED = {"datetime", "date", "type", "symbol", "shares", "price", "amount", "fee", "tax"}
LOCK = threading.Lock()


def running(url):
    try:
        with urllib.request.urlopen(url + "/api/status", timeout=1) as r:
            return r.status == 200
    except Exception:
        return False


def save_export(text):
    """Vérifie un export Trade Republic et le met à la place de data/transactions.csv. Renvoie une erreur ou None."""
    text = text.lstrip("﻿")
    header = set(next(csv.reader(io.StringIO(text)), []))
    missing = REQUIRED - {h.strip() for h in header}
    if missing:
        return "Colonnes manquantes : " + ", ".join(sorted(missing))
    CSV.parent.mkdir(parents=True, exist_ok=True)
    if CSV.exists():
        shutil.copy2(CSV, CSV.with_name("transactions.previous.csv"))   # copie de secours
    CSV.write_text(text, encoding="utf-8")
    return None


def rebuild(force=False, resolve_tickers=False):
    with LOCK:
        if resolve_tickers:
            tickers.resolve(CSV, TICKERS)          # ne cherche que les nouveaux ISIN, jamais les lignes « manuel »
        doc = builder.build(CSV, TICKERS, OUT, force=force)
    t = doc["totals"]
    return {"ok": True, "positions": len(doc["positions"]), "value": t["value"], "pnl": t["pnl"],
            "rows": doc["source_csv"]["rows"], "to": doc["source_csv"]["to"], "failed": doc["prices"]["failed"],
            "prices_at": doc["prices"]["last_success"]}


class Handler(SimpleHTTPRequestHandler):
    # types fixés ici : sous Windows, ils viennent sinon du registre et peuvent être faux
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map,
                      ".html": "text/html; charset=utf-8", ".json": "application/json; charset=utf-8",
                      ".csv": "text/csv; charset=utf-8"}

    def log_message(self, fmt, *args):            # pas de journal des requêtes (pas de données perso dans le terminal)
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/api/status":
            return self._json(200, {"ok": True})
        if path == "/data/transactions.csv":
            if not CSV.exists():
                return self.send_error(404)
            data = CSV.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            return self.wfile.write(data)
        if path.startswith("/data/"):
            return self.send_error(404)
        return super().do_GET()

    def do_POST(self):
        # refuse les requêtes venues d'un autre site ouvert dans le navigateur
        origin = self.headers.get("Origin")
        if origin and not origin.startswith(("http://127.0.0.1:", "http://localhost:")):
            return self._json(403, {"ok": False, "error": "Origine refusée"})
        path = self.path.split("?")[0]
        try:
            if path == "/api/refresh":
                return self._json(200, rebuild())
            if path == "/api/upload":
                n = int(self.headers.get("Content-Length") or 0)
                if not 0 < n <= MAX_UPLOAD:
                    return self._json(400, {"ok": False, "error": "Fichier vide ou trop gros"})
                error = save_export(self.rfile.read(n).decode("utf-8-sig"))
                if error:
                    return self._json(400, {"ok": False, "error": error})
                return self._json(200, rebuild(resolve_tickers=True))
            return self._json(404, {"ok": False, "error": "Inconnu"})
        except Exception as e:                       # le dashboard affiche le message, le serveur continue
            return self._json(500, {"ok": False, "error": f"{type(e).__name__}: {e}"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-build", action="store_true", help="ne pas recalculer au démarrage")
    ap.add_argument("--open", action="store_true", help="ouvrir le navigateur (lanceurs Mac et Windows)")
    a = ap.parse_args()
    url = f"http://127.0.0.1:{a.port}"
    if running(url):                                 # déjà lancé dans une autre fenêtre
        print(f"Le dashboard tourne déjà : {url}", flush=True)
        if a.open:
            webbrowser.open(url)
        return 0
    if not a.no_build and CSV.exists():
        print("Mise à jour des cours et du portefeuille…", flush=True)
        try:
            r = rebuild(resolve_tickers=True)
            print(f"OK : {r['positions']} positions, valeur {r['value']:.2f} €", flush=True)
        except Exception as e:
            print(f"Le calcul a échoué ({e}) : le dashboard affiche le dernier portfolio.json.", flush=True)
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), partial(Handler, directory=str(PUBLIC)))
    print(f"Dashboard : {url}  (Ctrl+C ou fermer la fenêtre pour arrêter)", flush=True)
    if a.open:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
