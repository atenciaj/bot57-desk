#!/usr/bin/env python3
"""BOT DESK · cockpit local con controles testnet para BOT55 y BOT56.

    python serve.py --port 8766

Los controles exigen confirmación y validan el origen local. No hay ruta a la
cuenta real: solo testnet y claves en el servidor.
"""
from __future__ import annotations

import argparse
import calendar
import csv
import hashlib
import hmac
import json
import math
import os
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROYECTO = ROOT.parent


# El DESK puede vivir en dos sitios: dentro del repo (BOT_DESK_57/DESK) o suelto
# al lado de los bots (BOT-PROYECTO/DESK). El bot que opera de verdad está en
# BOT-PROYECTO/BOT57, así que se busca PRIMERO ahí (_ARBOL) y solo después en las
# copias congeladas del repo (BOTS/BOT57), que no tienen heartbeat ni estado.
_ARBOL = PROYECTO.parent


def _resolve(*candidatos: Path) -> Path:
    """Primera ruta que exista; si ninguna, la primera (para fallar con un error legible)."""
    for c in candidatos:
        if c.exists():
            return c
    return candidatos[0]


# BOT55 se reemplazó por BOT55AI (bot Q-Learning con web propia). Se busca
# Bot55AI junto al DESK/repo y, solo si no existe, se cae al BOT55 antiguo.
BOT55 = _resolve(
    _ARBOL / "Bot55AI", _ARBOL / "BOT55AI",
    PROYECTO / "Bot55AI", PROYECTO / "BOT55AI",
    ROOT / "Bot55AI", ROOT / "BOT55AI",
    _ARBOL / "BOT55", PROYECTO / "BOT55", PROYECTO / "BOT",
)
BOT56 = _resolve(_ARBOL / "BOT56", PROYECTO / "BOT56", PROYECTO / "BOTS" / "BOT56")
BOT57 = _resolve(_ARBOL / "BOT57", PROYECTO / "BOT57", PROYECTO / "BOTS" / "BOT57")
MANUAL_CMD = BOT57 / "state" / "manual_order.json"
MANUAL_RESULT = BOT57 / "state" / "manual_result.json"
MANUAL_MAX_NOTIONAL = 500.0
MANUAL_MIN_NOTIONAL = 50.0
MARKET = "https://fapi.binance.com"
# El venue de ejecución puede ser el testnet clásico o Binance Demo Trading
# (demo-fapi). Manda la misma variable que usa el bot, para que el panel y el
# bucle hablen con la misma cuenta.
TRADE = (os.environ.get("BINANCE_FUTURES_BASE_BOT57")
         or "https://testnet.binancefuture.com").rstrip("/")
PORT = 8766
AUDIT = ROOT / "state" / "audit.log"
ALERTS = ROOT / "state" / "alerts.json"
ALERT_STATE = ROOT / "state" / "alert_state.json"
ALERT_LOCK = threading.Lock()
SERVICE = ROOT / "state" / "service.json"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_CMD_ENC = "oem" if os.name == "nt" else "utf-8"
OPS_CSV = BOT57 / "state" / "operaciones.csv"
OPS_LOCK = threading.Lock()
OPS_REFRESH = {"last": 0.0}
_PROC_CACHE: dict = {}
_OFF = {"ts": 0.0, "ms": 0}


def run_quiet(args, timeout=10):
    """Lanza un comando sin abrir ventana de consola.

    serve.py se inicia con CREATE_NO_WINDOW (no tiene consola propia), así que
    cualquier subproceso lanzado sin ese flag abre una consola nueva que
    aparece y desaparece en pantalla: eso producía el parpadeo cada 5 s.
    """
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                          encoding=_CMD_ENC, errors="replace",
                          creationflags=CREATE_NO_WINDOW).stdout

sys.path.insert(0, str(BOT56))
try:
    import app as bot56_app  # noqa: E402
except Exception:  # noqa: BLE001
    bot56_app = None
try:
    import liqmap  # noqa: E402
except Exception:  # noqa: BLE001
    liqmap = None

CACHE: dict[str, tuple[float, object]] = {}


def load_env() -> None:
    path = BOT55 / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


def cached(key: str, ttl: float, fn):
    now = time.time()
    hit = CACHE.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    val = fn()
    CACHE[key] = (now, val)
    return val


def public(path: str, **params):
    return public_at(MARKET, path, **params)


def public_at(base: str, path: str, **params):
    url = base + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "bot-desk/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


def venue_base() -> str:
    """Venue donde viven las órdenes de los bots: la serie que se puede operar."""
    return TRADE


def venue_last(symbol: str = "BTCUSDT") -> float:
    try:
        return float(public_at(venue_base(), "/fapi/v1/ticker/price",
                               symbol=symbol)["price"])
    except Exception:
        return 0.0


def venue_basis(symbol: str = "BTCUSDT") -> float:
    """Cuánto se separa el venue de ejecución del mercado real (fracción)."""
    try:
        real = float(public_at(MARKET, "/fapi/v1/ticker/price", symbol=symbol)["price"])
        ven = venue_last(symbol)
    except Exception:
        return 1.0
    return (ven / real) if real > 0 and ven > 0 else 1.0


def server_offset() -> int:
    """Desfase reloj-VM vs venue, en ms (caché 5 min).

    Este contenedor puede ir decenas de segundos atrasado respecto a Binance; sin
    corregirlo, toda petición firmada muere con -1021 (timestamp fuera de
    recvWindow) aunque la clave sea válida. El bot ya lo compensa con el suyo.
    """
    now = time.time()
    if now - _OFF["ts"] < 300:
        return int(_OFF["ms"])
    try:
        t0 = time.time() * 1000
        with urllib.request.urlopen(f"{TRADE}/fapi/v1/time", timeout=8) as resp:
            srv = json.load(resp).get("serverTime")
        t1 = time.time() * 1000
        if srv:
            _OFF["ms"] = int(srv - (t0 + t1) / 2)
    except Exception:  # noqa: BLE001
        pass
    _OFF["ts"] = now
    return int(_OFF["ms"])


def signed(path: str, params: dict | None = None, method: str = "GET"):
    load_env()
    key = os.environ.get("BINANCE_TESTNET_KEY", "")
    secret = os.environ.get("BINANCE_TESTNET_SECRET", "")
    if not key or not secret:
        return None
    p = dict(params or {})
    p["timestamp"] = int(time.time() * 1000) + server_offset()
    p["recvWindow"] = 10000
    qs = urllib.parse.urlencode(p)
    sig = hmac.new(secret.encode(), qs.encode(), hashlib.sha256).hexdigest()
    body = f"{qs}&signature={sig}"
    headers = {"X-MBX-APIKEY": key}
    if method == "GET":
        req = urllib.request.Request(f"{TRADE}{path}?{body}", headers=headers)
    elif method == "DELETE":
        req = urllib.request.Request(f"{TRADE}{path}?{body}", method="DELETE", headers=headers)
    else:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        req = urllib.request.Request(f"{TRADE}{path}", data=body.encode(), method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.load(resp)
    except Exception:
        return None


def _bot55_is_ai() -> bool:
    """True si la carpeta resuelta es Bot55AI (bot55ai.py + config.json)."""
    return (BOT55 / "bot55ai.py").exists() and (BOT55 / "config.json").exists()


def bot55_signals(limit: int = 10, symbol: str | None = None) -> list[dict]:
    """Operaciones cerradas de BOT55/BOT55AI como señales para el DESK."""
    if _bot55_is_ai():
        rows: list[dict] = []
        # 1º señales de entrada (signals.jsonl); si no hay, operaciones cerradas.
        sig_path = BOT55 / "state" / "signals.jsonl"
        if sig_path.exists():
            try:
                lines = sig_path.read_text(encoding="utf-8", errors="ignore").splitlines()
            except Exception:
                lines = []
            for ln in lines[-max(limit, 200):]:
                try:
                    t = json.loads(ln)
                except Exception:
                    continue
                sym = str(t.get("symbol") or "BTCUSDT").upper()
                if symbol and sym != symbol.upper():
                    continue
                side = t.get("side")
                side = int(side) if isinstance(side, (int, float)) else (
                    1 if str(t.get("side_name") or side).upper() == "LONG" else -1)
                reason = str(t.get("reason") or "entry")
                reg = str(t.get("regime") or "")
                rows.append({
                    "ts": int(t.get("ts") or 0), "symbol": sym, "side": side,
                    "entry": float(t.get("entry") or 0),
                    "stop": float(t.get("sl") or t.get("stop") or 0),
                    "tp": float(t.get("tp") or 0), "gate": "ok",
                    "reason": (reason + (" · " + reg if reg else "")).strip(),
                })
            rows.sort(key=lambda r: -r["ts"])
            if rows:
                return rows[:limit]
        rows = []
        try:
            lines = (BOT55 / "state" / "trades.jsonl").read_text(
                encoding="utf-8", errors="ignore").splitlines()
        except Exception:
            lines = []
        for ln in lines[-max(limit, 50):]:
            try:
                t = json.loads(ln)
            except Exception:
                continue
            sym = str(t.get("symbol") or "BTCUSDT").upper()
            if symbol and sym != symbol.upper():
                continue
            side = 1 if str(t.get("side") or "").upper() == "LONG" else -1
            reason = str(t.get("reason") or "")
            reg = str(t.get("regime") or "")
            rows.append({
                "ts": int(t.get("ts") or 0), "symbol": sym, "side": side,
                "entry": float(t.get("entry") or 0),
                "stop": float(t.get("sl") or t.get("stop") or 0),
                "tp": float(t.get("tp") or 0), "gate": "ok",
                "reason": (reason + (" · " + reg if reg else "")).strip(),
            })
        rows.sort(key=lambda r: -r["ts"])
        return rows[:limit]
    try:
        con = sqlite3.connect(f"file:{BOT55 / 'state' / 'ledger.db'}?mode=ro", uri=True, timeout=2)
        con.row_factory = sqlite3.Row
        if symbol:
            cur = con.execute(
                "select ts,symbol,side,entry,stop,tp,gate,reason from signals "
                "where symbol=? and gate='ok' and side!=0 order by id desc limit ?",
                (symbol, limit))
        else:
            cur = con.execute(
                "select ts,symbol,side,entry,stop,tp,gate,reason from signals "
                "where gate='ok' and side!=0 order by id desc limit ?", (limit,))
        rows = [dict(x) for x in cur.fetchall()]
        con.close()
        return rows
    except Exception:
        return []


def bot55_config() -> dict:
    if _bot55_is_ai():
        try:
            cfg = json.loads((BOT55 / "config.json").read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
        sym = str(cfg.get("symbol") or "BTCUSDT").upper()
        base = sym[:-4] if sym.endswith("USDT") else sym
        st = _load(BOT55 / "state" / "status.json", {}) or {}
        equity = st.get("equity")
        if equity is None:
            equity = cfg.get("equity", 1000.0)
        limits = {
            "equity_virtual": float(equity),
            "risk_pct": float(cfg.get("risk_per_trade_pct") or 0.5) / 100.0,
            "symbol": sym, "interval": cfg.get("interval"),
            "mode": cfg.get("mode"), "magic": cfg.get("magic"), "ai": True,
        }
        return {"limits": limits, "symbols": [base]}
    try:
        limits = json.loads((BOT55 / "config" / "limits.json").read_text())
        universe = json.loads((BOT55 / "config" / "universe.json").read_text())
        return {"limits": limits, "symbols": universe.get("symbols", [])}
    except Exception:
        return {"limits": {}, "symbols": []}


def bot55() -> dict:
    if _bot55_is_ai():
        st = _load(BOT55 / "state" / "status.json", {}) or {}
        cfg = bot55_config()
        ts_ms = int(st.get("ts") or 0)
        if not ts_ms:
            try:
                ts_ms = int((BOT55 / "state" / "heartbeat").read_text().strip()) * 1000
            except Exception:
                ts_ms = 0
        age = (time.time() * 1000 - ts_ms) / 1000 if ts_ms else 99999
        pid = 0
        try:
            pid = int((BOT55 / "state" / "bot.pid").read_text().strip())
        except Exception:
            pass
        try:
            poll_s = float((_load(BOT55 / "config.json", {}) or {}).get("poll_seconds") or 30)
        except Exception:
            poll_s = 30.0
        alive = bool(pid and proc_alive(pid, "python")) and age < max(180.0, 3 * poll_s + 90)
        halted = bool(st.get("paused")) or (BOT55 / "state" / "HALT").exists()
        iso = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts_ms / 1000)) if ts_ms else ""
        return {
            "alive": alive, "age": int(age), "halted": halted, "iso": iso,
            "pid": pid or (st.get("pid") if alive else None),
            "symbols": cfg["symbols"], "limits": cfg["limits"],
            "signals": bot55_signals(10), "last_scan_iso": iso,
            "paused": bool(st.get("paused")), "pause_reason": st.get("pause_reason"),
            "mode": st.get("mode"), "trades": st.get("trades"),
            "win_rate": st.get("win_rate"), "regime": st.get("regime"),
            "state": st.get("state"), "epsilon": st.get("epsilon"),
            "q_nonzero": st.get("q_nonzero"),
            "position": st.get("position"), "open_pnl": st.get("open_pnl"),
        }
    try:
        hb = json.loads((BOT55 / "state" / "heartbeat.json").read_text())
    except Exception:
        hb = {}
    cfg = bot55_config()
    age = time.time() - hb.get("ts", 0) / 1000 if hb.get("ts") else 99999
    alive = age < 180
    signals = []
    try:
        con = sqlite3.connect(f"file:{BOT55 / 'state' / 'ledger.db'}?mode=ro", uri=True, timeout=2)
        con.row_factory = sqlite3.Row
        for row in con.execute(
            "select ts,symbol,side,entry,stop,tp,gate,reason from signals "
            "where gate='ok' and side!=0 order by id desc limit 10"):
            signals.append(dict(row))
        con.close()
    except Exception:
        pass
    return {
        "alive": alive, "age": int(age),
        "halted": bool(hb.get("halted")) or (BOT55 / "state" / "HALT").exists(),
        "iso": hb.get("iso", ""), "pid": hb.get("pid"),
        "symbols": cfg["symbols"], "limits": cfg["limits"],
        "signals": signals, "last_scan": hb.get("last_scan_iso", ""),
    }


def bot56() -> dict:
    if bot56_app is None:
        return {"ok": False, "label": "SIN DATOS"}
    try:
        d = bot56_app.bot_data()
        d["halted"] = (BOT56 / "state" / "HALT").exists()
        return d
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "label": "ERROR", "error": str(exc)[:160]}


def bot57() -> dict:
    """Estado operativo de BOT57 (paper/testnet hedge)."""
    try:
        c = json.loads((BOT57 / "config.json").read_text(encoding="utf-8"))
    except Exception:
        c = {}
    try:
        st = json.loads((BOT57 / "state" / "live.json").read_text(encoding="utf-8"))
    except Exception:
        st = {}
    try:
        pid = int((BOT57 / "state" / "testnet57.pid").read_text().strip())
    except Exception:
        pid = 0
    alive = bool(pid and proc_alive(pid))
    hb = {}
    try:
        hb = json.loads((BOT57 / "state" / "heartbeat57.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    try:
        md = cached("dual57", 60, lambda: signed("/fapi/v1/positionSide/dual") or {}) or {}
        hedge = bool(md.get("dualSidePosition"))
    except Exception:
        hedge = False
    try:
        mark = float((cached("prem57", 12, lambda: signed("/fapi/v1/premiumIndex", {"symbol": "BTCUSDT"}) or {}) or {}).get("markPrice") or 0)
    except Exception:
        mark = 0.0
    positions = []
    for name, p in (st.get("positions") or {}).items():
        side = 1 if name == "LONG" else -1
        entry = float(p.get("entry") or 0)
        qty = float(p.get("qty") or 0)
        upnl = (mark - entry) * qty * side if mark and entry and qty else 0.0
        positions.append({
            "side": name, "side_num": side, "qty": qty, "entry": entry,
            "stop": float(p.get("stop") or 0), "target": float(p.get("target") or 0),
            "partial": bool(p.get("partial")), "upnl": round(upnl, 2),
            "opened_ts": p.get("opened_ts"), "risk_usd": p.get("risk_usd"),
            "zone": p.get("zone"),
        })
    pending = []
    timeout_ms = int(c.get("limit_timeout_minutes", 30)) * 60_000
    for name, p in (st.get("pending") or {}).items():
        created = p.get("created_ts")
        pending.append({
            "side": name, "qty": float(p.get("qty") or 0), "entry": float(p.get("entry") or 0),
            "stop": float(p.get("stop") or 0), "target": float(p.get("target") or 0),
            "order_id": p.get("order_id"), "created_ts": created,
            "expires_ts": p.get("expires_ts") or (int(created) + timeout_ms if created else None),
            "distance_pct": p.get("distance_pct"), "bar_ts": p.get("bar_ts"),
            "zone": p.get("zone"),
        })
    label = "FLAT"
    if positions:
        label = " + ".join(x["side"] for x in positions)
    if pending:
        label = (label + " · " if label != "FLAT" else "") + "LÍMITE " + "+".join(x["side"] for x in pending)
    return {
        "ok": True, "alive": alive, "pid": pid or None, "halted": (BOT57 / "state" / "HALT").exists(),
        "symbol": c.get("symbol", "BTCUSDT"), "label": label, "hedge": hedge, "mark": mark,
        "last": cached("vlast:BTCUSDT", 12, lambda: venue_last(c.get("symbol", "BTCUSDT"))),
        "basis_pct": cached("vbasis:BTCUSDT", 30, lambda: round((venue_basis(c.get("symbol", "BTCUSDT")) - 1) * 100, 4)),
        "positions": positions,
        "pending": pending, "upnl": round(sum(x["upnl"] for x in positions), 2),
        "last_bar": st.get("last_bar", 0), "range": st.get("range"),
        "mtf": st.get("mtf"),
        "manual": _load(MANUAL_RESULT, {}) or None,
        "manual_pending": _load(MANUAL_CMD, {}) or None,
        "config": c,
        "paper": (BOT57 / "state" / "paper.json").exists(),
        "heartbeat": hb,
    }


def ops_refresh(max_age: float = 240.0) -> None:
    """Regenera operaciones.csv desde los fills del exchange si está viejo."""
    if not OPS_LOCK.acquire(blocking=False):
        return
    try:
        try:
            if time.time() - OPS_CSV.stat().st_mtime < max_age:
                return
        except OSError:
            pass
        subprocess.run([sys.executable, str(BOT57 / "stats57.py"),
                        "--csv", "state/operaciones.csv"],
                       cwd=str(BOT57), timeout=120, capture_output=True,
                       creationflags=CREATE_NO_WINDOW)
    except Exception:  # noqa: BLE001
        pass
    finally:
        OPS_LOCK.release()


def ops_closed() -> list[dict]:
    """Operaciones cerradas con hora de entrada/salida y precio real de fill."""
    rows: list[dict] = []
    try:
        with open(OPS_CSV, encoding="utf-8", errors="ignore") as fh:
            for r in csv.DictReader(fh):
                try:
                    opened = calendar.timegm(time.strptime(r["abierta_utc"], "%Y-%m-%d %H:%M:%S")) * 1000
                except Exception:  # noqa: BLE001
                    continue
                closed = None
                if (r.get("cerrada_utc") or "").strip():
                    try:
                        closed = calendar.timegm(
                            time.strptime(r["cerrada_utc"].strip(), "%Y-%m-%d %H:%M:%S")) * 1000
                    except Exception:  # noqa: BLE001
                        closed = None
                if closed is None:
                    continue
                try:
                    rows.append({
                        "side": (r.get("lado") or "").upper(),
                        "entry_ts": opened, "exit_ts": closed,
                        "entry": float(r.get("entrada") or 0),
                        "exit": float(r.get("salida") or 0),
                        "qty": float(r.get("qty") or 0),
                        "net": round(float(r.get("neto") or 0), 4),
                        "partials": int(float(r.get("parciales") or 0)),
                        "result": r.get("resultado") or "",
                    })
                except ValueError:
                    continue
    except OSError:
        return []
    return rows


def ops57(symbol: str = "BTCUSDT") -> dict:
    """Operaciones ejecutadas (entrada → salida) para pintarlas en el gráfico.

    La fuente es el registro de fills reales del exchange (operaciones.csv, que
    regenera stats57.py) y no el log del bot: el log escribe la hora de cierre en
    los dos campos y no sabe cuándo se abrió la posición.
    """
    try:
        sym = json.loads((BOT57 / "config.json").read_text(encoding="utf-8")).get("symbol", "BTCUSDT")
    except Exception:  # noqa: BLE001
        sym = "BTCUSDT"
    if symbol != sym:
        return {"ok": True, "symbol": symbol, "closed": [], "open": []}
    if time.time() - OPS_REFRESH["last"] > 60:
        OPS_REFRESH["last"] = time.time()
        threading.Thread(target=ops_refresh, daemon=True).start()
    closed = [o for o in ops_closed() if o["entry"] and o["exit"]]
    try:
        st = json.loads((BOT57 / "state" / "live.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        st = {}
    try:
        mark = float(venue_last(symbol) or 0)
    except Exception:  # noqa: BLE001
        mark = 0.0
    opens = []
    for name, p in (st.get("positions") or {}).items():
        try:
            opens.append({"side": name, "entry_ts": int(p.get("opened_ts") or 0),
                          "entry": float(p.get("entry") or 0), "mark": mark,
                          "stop": float(p.get("stop") or 0),
                          "target": float(p.get("target") or 0),
                          "qty": float(p.get("qty") or 0)})
        except (TypeError, ValueError):
            continue
    try:
        age = int(time.time() - OPS_CSV.stat().st_mtime)
    except OSError:
        age = -1
    return {"ok": True, "symbol": symbol, "closed": closed[-120:], "open": opens,
            "csv_age_s": age, "source": "fills del exchange"}


def account() -> dict:
    balances = signed("/fapi/v2/balance")
    usdt = 0.0
    if balances:
        for b in balances:
            if b.get("asset") == "USDT":
                usdt = float(b.get("balance") or 0)
    pos = []
    rows = signed("/fapi/v2/positionRisk") or []
    for p in rows:
        amt = float(p.get("positionAmt") or 0)
        if abs(amt) < 1e-12:
            continue
        pos.append({"symbol": p.get("symbol"), "amt": amt,
                    "entry": float(p.get("entryPrice") or 0),
                    "upnl": float(p.get("unRealizedProfit") or 0),
                    "leverage": p.get("leverage")})
    return {"balance": usdt, "positions": pos}


def quotes() -> list[dict]:
    """Precios de la watchlist en el venue de ejecución: la misma serie del gráfico."""
    cfg = bot55_config()
    symbols = ["BTC"] + cfg["symbols"]
    want = {s + "USDT" for s in symbols}
    try:
        rows = public_at(venue_base(), "/fapi/v1/ticker/24hr")
    except Exception:
        rows = []
    found = {}
    for r in rows:
        if r.get("symbol") in want:
            found[r["symbol"]] = {
                "symbol": r["symbol"], "last": float(r["lastPrice"]),
                "change": float(r["priceChangePercent"]),
                "volume": float(r["quoteVolume"]),
            }
    return [found[s + "USDT"] for s in symbols if s + "USDT" in found]


def overview() -> dict:
    cfg = bot55_config()
    acct = cached("account", 20, account)
    b55 = bot55()
    b56 = cached("bot56", 10, bot56)
    b57 = cached("bot57", 12, bot57)
    q = cached("quotes", 15, quotes)
    alerts = []
    for s in b55.get("signals", [])[:6]:
        alerts.append({"ts": s["ts"], "src": "BOT55AI", "symbol": s["symbol"],
                       "side": s["side"], "reason": s.get("reason") or s.get("gate"),
                       "entry": s.get("entry")})
    for s in b56.get("signals", [])[:6]:
        alerts.append({"ts": s["ts"], "src": "BOT56", "symbol": "BTCUSDT",
                       "side": s["side"], "reason": s.get("mode") or s.get("reason"),
                       "entry": s.get("entry")})
    alerts.sort(key=lambda x: x["ts"], reverse=True)
    out = {"now": int(time.time() * 1000), "bot55": b55, "bot56": b56, "bot57": b57,
            "account": acct, "quotes": q, "alerts": alerts[:10],
            "service": service_map(),
            "config": {"donchian": cfg["limits"].get("donchian", 55),
                       "ema": cfg["limits"].get("ema", 200),
                       "timeframe": cfg["limits"].get("timeframe", "4h")},
            "audit": audit_tail(6)}
    evaluate_alerts(out)
    out["alert_unread"] = alert_unread()
    out["alerts_feed"] = alert_list(6)
    return out


def candles(symbol: str, interval: str, limit: int = 600, venue: str = "trade") -> list[dict]:
    """Velas del venue de ejecución por defecto: el precio que se puede tocar."""
    base = venue_base() if venue != "real" else MARKET
    rows = public_at(base, "/fapi/v1/klines", symbol=symbol, interval=interval, limit=limit)
    out = []
    for k in rows:
        out.append({"time": int(k[0]) // 1000, "open": float(k[1]), "high": float(k[2]),
                    "low": float(k[3]), "close": float(k[4]), "volume": float(k[5])})
    return out


def mark_series(symbol: str, interval: str = "5m", limit: int = 600) -> list[dict]:
    """Precio de marca del venue: el que dispara stops y liquidaciones."""
    try:
        rows = public_at(venue_base(), "/fapi/v1/markPriceKlines",
                         symbol=symbol, interval=interval, limit=limit)
    except Exception:
        return []
    return [{"time": int(k[0]) // 1000, "value": float(k[4])} for k in rows]


def markers(symbol: str, interval: str, candles_data: list[dict]) -> list[dict]:
    times = [c["time"] for c in candles_data]
    if not times:
        return []
    def snap(ts_ms: int):
        t = int(ts_ms / 1000)
        # última vela <= señal, o la primera si es anterior
        lo, hi = 0, len(times) - 1
        if t < times[0]:
            return None
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if times[mid] <= t:
                lo = mid
            else:
                hi = mid - 1
        return times[lo]
    out = []
    if symbol != "BTCUSDT" or _bot55_is_ai():
        rows = bot55_signals(40, symbol)
        for r in rows:
            tm = snap(int(r.get("ts") or 0))
            if tm is None:
                continue
            side = int(r.get("side") or 0)
            if side == 0:
                continue
            out.append({"time": tm, "position": "belowBar" if side == 1 else "aboveBar",
                        "color": "#22d3ee", "shape": "arrowUp" if side == 1 else "arrowDown",
                        "text": ("55AI " if _bot55_is_ai() else "55 ") + ("L" if side == 1 else "S")})
    if symbol == "BTCUSDT":
        try:
            con = sqlite3.connect(f"file:{BOT56 / 'state' / 'ledger.db'}?mode=ro", uri=True, timeout=2)
            con.row_factory = sqlite3.Row
            rows = con.execute("select ts,bar,side,score,mode from signals order by id desc limit 40").fetchall()
            con.close()
        except Exception:
            rows = []
        for r in rows:
            tm = snap(int(r["bar"] or r["ts"]))
            if tm is None:
                continue
            side = int(r["side"] or 0)
            if side == 0:
                continue
            out.append({"time": tm, "position": "belowBar" if side == 1 else "aboveBar",
                        "color": "#fbbf24", "shape": "arrowUp" if side == 1 else "arrowDown",
                        "text": "56 " + ("L" if side == 1 else "S")})
        try:
            plan = (cached("bot56", 5, bot56) or {}).get("plan") or {}
            if plan.get("valid"):
                tm = snap(int(plan.get("bar_ts") or 0))
                if tm is not None:
                    side = int(plan.get("side") or 0)
                    out.append({"time": tm,
                                                    "position": "belowBar" if side == 1 else "aboveBar",
                                                    "color": "#22d3ee", "shape": "circle",
                                                    "text": ""})
        except Exception:
            pass
    out.sort(key=lambda x: x["time"])
    return out


def liquidity(symbol: str, interval: str = "5m") -> dict:
    if liqmap is None:
        return {"ok": False, "zones": [], "error": "liqmap no disponible"}
    try:
        # El mapa se construye con OI de 5 m; el intervalo del gráfico solo
        # cambia la vista, no los niveles.
        ks = liqmap.klines(symbol, "5m", 500)
        oi = liqmap.open_interest(symbol, "5m", 500)
        m = liqmap.build(ks, oi, 0.1, window=5)
        # El mapa se calcula con datos reales (el histórico de OI solo existe
        # ahí) y se traslada al precio del venue con el mismo factor que usa
        # BOT57: misma geometría, misma serie que el gráfico.
        s = cached("basis:" + symbol, 10, lambda: venue_basis(symbol)) or 1.0
        price_v = m["price"] * s
        zones = []
        for side in ("long", "short"):
            for lev in liqmap.LEVERAGES:
                others = [(l, m[side][l]) for l in liqmap.LEVERAGES if l != lev]
                zs = liqmap.zones(m[side][lev], m["grid"], 8.0, 4, others)
                for z in zs[:3]:
                    if side == "long" and z["to"] * s >= price_v:
                        continue
                    if side == "short" and z["from"] * s <= price_v:
                        continue
                    zones.append({
                        "side": side, "tier": lev,
                        "from": round(z["from"] * s, 4), "to": round(z["to"] * s, 4),
                        "buckets": z["buckets"], "score": round(z["score"], 1),
                        "tiers": z.get("tiers", 1), "tier_ids": z.get("tier_ids", []),
                    })
        zones.sort(key=lambda z: abs((z["from"] + z["to"]) / 2 - price_v))
        # imán de liquidez 100x (banda ±3%): combustible arriba vs abajo
        band = 0.03
        grid = m["grid"]
        up = m["short"][100]
        dn = m["long"][100]
        p0 = m["price"]
        mu = [i for i, p in enumerate(grid) if p0 < p <= p0 * (1 + band)]
        md = [i for i, p in enumerate(grid) if p0 * (1 - band) <= p < p0]
        fu = sum(up[i] for i in mu)
        fd = sum(dn[i] for i in md)
        pu = [(grid[i] / p0 - 1) * 100 for i in mu if up[i] >= 50.0]
        squeeze = {"fuel_up": round(fu, 1), "fuel_dn": round(fd, 1),
                   "ratio": round(fu / max(fd, 1.0), 2),
                   "peak_up_pct": round(min(pu), 2) if pu else None}
        return {
            "ok": True, "symbol": symbol, "interval": interval,
            "price": price_v, "grid": m["grid"], "long": m["long"],
            "short": m["short"], "all": m["all"], "bucket_pct": 0.1,
            "mmr": m["mmr"], "zones": zones[:14], "ts": int(time.time() * 1000),
            "basis_pct": round((s - 1.0) * 100, 4), "squeeze": squeeze,
            "quality": {"oi_points": len(oi), "source": "binance-oi-5m"},
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)[:160], "zones": []}


def hft_data() -> dict:
    """Último índice HFT 1m (hft57.py) + serie reciente para el overlay."""
    try:
        ahora = json.loads((BOT57 / "state" / "hft57.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        ahora = {}
    serie = []
    p = BOT57 / "state" / "hft57_scores.jsonl"
    if p.exists():
        try:
            for line in p.read_text(encoding="utf-8").splitlines()[-2880:]:
                try:
                    d = json.loads(line)
                    serie.append([int(d["t"]), float(d["score"]), d.get("state")])
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            pass
    return {"ok": bool(ahora.get("ok")), "now": ahora, "series": serie}


def heatmap_grid(symbol: str = "BTCUSDT", bars: int = 288, nb: int = 140,
                 tier: str = "all") -> dict:
    """Rejilla tiempo × precio del mapa propio (liqmap) para el heatmap del DESK.

    Para cada vela de 5 m se reconstruye el mapa como lo vería BOT57 en ese
    cierre: cada delta positivo de OI se atribuye a largos o cortos según el
    signo del retorno y se proyecta a su precio de liquidación por
    apalancamiento, con descuento por recencia (semivida 12 h). Se agrega en
    cubos de precio fijos de la ventana y se normaliza con un p99 robusto.
    """
    if liqmap is None:
        return {"ok": False, "error": "liqmap no disponible"}
    try:
        bars = max(60, min(480, int(bars)))
        ks = liqmap.klines(symbol, "5m", 500)
        oi = liqmap.open_interest(symbol, "5m", 500)
        by_ts = {int(r["timestamp"]): float(r["sumOpenInterestValue"]) for r in oi}
        levs = tuple(getattr(liqmap, "LEVERAGES", (10, 25, 50, 100)))
        solo = None if tier in ("", "all", None) else str(tier)
        if solo is not None and solo not in [str(x) for x in levs]:
            solo = None
        rows = []
        for i in range(1, len(ks)):
            t, tp = int(ks[i][0]), int(ks[i - 1][0])
            v, vp = by_ts.get(t), by_ts.get(tp)
            if v is None or vp is None:
                continue
            doi = v - vp
            if doi <= 0:
                continue
            ret = float(ks[i][4]) / float(ks[i - 1][4]) - 1
            if abs(ret) < 0.0002:
                continue
            side = "long" if ret > 0 else "short"
            entry = float(ks[i][4])
            lis = [(lv, liqmap.project(entry, side, lv)) for lv in levs
                   if solo is None or str(lv) == solo]
            if lis:
                rows.append((t, doi, lis))
        times = [int(k[0]) for k in ks]
        n = len(ks)
        start = max(0, n - bars)
        lo0 = min(float(k[3]) for k in ks[start:])
        hi0 = max(float(k[2]) for k in ks[start:])
        pad = (hi0 - lo0) * 0.12 or hi0 * 0.01
        if solo is not None:
            # Cada apalancamiento tiene su banda de liquidación a ~1/L del precio.
            pad = max(pad, hi0 * (1.0 / float(solo) + 0.02))
        lo = lo0 - pad
        hi = hi0 + pad
        step = (hi - lo) / nb
        heat = []
        for i in range(start, n):
            ti_close = times[i] + 300_000
            col = [0.0] * nb
            for tj, doi, lis in rows:
                if tj > times[i]:
                    break
                age_h = max(ti_close - tj, 0) / 3_600_000
                w = doi * (0.5 ** (age_h / 12.0))
                for _lv, liq in lis:
                    b = int((liq - lo) / step)
                    if 0 <= b < nb:
                        col[b] += w
            heat.append(col)
        vals = sorted(v for col in heat for v in col if v > 0)
        ref = vals[int(len(vals) * 0.99)] if vals else 0.0
        if ref > 0:
            heat = [[round(min(1.0, v / ref), 3) for v in col] for col in heat]
        prices = [round(lo + (b + 0.5) * step, 2) for b in range(nb)]
        return {"ok": True, "symbol": symbol, "interval": "5m",
                "times": times[start:], "prices": prices, "bins": nb,
                "lo": round(lo, 2), "hi": round(hi, 2), "heat": heat,
                "levels": list(levs), "tier": solo or "all",
                "ts": int(time.time() * 1000), "rows": len(rows)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)[:160]}



def audit_write(action: str, bot: str, ok: bool, detail: str, remote: str) -> None:
    AUDIT.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"ts": int(time.time() * 1000), "action": action, "bot": bot,
                       "ok": ok, "detail": detail[:500], "remote": remote},
                      ensure_ascii=False)
    with open(AUDIT, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def audit_tail(n: int = 8) -> list[dict]:
    try:
        lines = AUDIT.read_text(encoding="utf-8", errors="ignore").splitlines()[-n:]
        return [json.loads(x) for x in lines if x.strip()]
    except Exception:
        return []


def proc_alive(pid: int, image_hint: str = "") -> bool:
    """True sólo si el PID existe Y el ejecutable encaja con image_hint.

    Comprobar el número suelto no basta: Windows reutiliza PIDs, y tras un
    taskkill el pid viejo puede pertenecer ya a otro programa, con lo que el
    DESK diría «ya activo» y no arrancaría nada.
    """
    if not pid:
        return False
    key = ("alive", pid, image_hint)
    hit = _PROC_CACHE.get(key)
    if hit and time.time() - hit[1] < 8:
        return hit[0]
    ok = False
    if os.name != "nt":
        # En Linux no existe tasklist: el cmdline de /proc dice qué proceso es.
        try:
            cmd = Path(f"/proc/{int(pid)}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "ignore")
            ok = bool(cmd.strip()) and ((not image_hint) or image_hint.lower() in cmd.lower())
        except Exception:  # noqa: BLE001
            ok = False
        _PROC_CACHE[key] = (ok, time.time())
        return ok
    try:
        out = run_quiet(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], timeout=5)
        for line in out.splitlines():
            cells = [c.strip('"') for c in line.split('","')]
            if len(cells) < 2:
                continue
            name = cells[0].lstrip('"').lower()
            if cells[1].strip('"') != str(pid):
                continue
            ok = (not image_hint) or name.startswith(image_hint.lower())
            break
    except Exception:  # noqa: BLE001
        ok = False
    _PROC_CACHE[key] = (ok, time.time())
    return ok


def pids_for(script: str) -> list[int]:
    key = ("pids", script)
    hit = _PROC_CACHE.get(key)
    if hit and time.time() - hit[1] < 15:
        return hit[0]
    try:
        ps = run_quiet(["powershell", "-NoProfile", "-Command",
                        "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*" + script + "*' } | Select-Object -ExpandProperty ProcessId"], timeout=10)
        out = [int(x) for x in ps.split() if x.strip().isdigit()]
    except Exception:  # noqa: BLE001
        out = []
    _PROC_CACHE[key] = (out, time.time())
    return out


def run_hidden(args: list[str], cwd: Path, log_name: str) -> int:
    log = ROOT / "state" / log_name
    log.parent.mkdir(parents=True, exist_ok=True)
    fh = open(log, "ab")
    p = subprocess.Popen(args, cwd=str(cwd), stdout=fh, stderr=subprocess.STDOUT,
                         creationflags=CREATE_NO_WINDOW)
    return p.pid


def service_map() -> dict[str, str]:
    """Estado de servicio por bot: 'on' (en servicio) u 'out' (fuera de servicio).

    Lo decide el BOT DESK, no el bot: 'out' bloquea en el servidor Iniciar y
    Reanudar, así que un bot fuera de servicio no se puede arrancar desde la web
    aunque alguien pulse el botón.
    """
    raw = _load(SERVICE, {})
    out = {}
    for bot in ("bot55", "bot56", "bot57"):
        rec = raw.get(bot)
        out[bot] = "out" if isinstance(rec, dict) and rec.get("state") == "out" else "on"
    return out


def set_service(bot: str, state: str, note: str = "") -> None:
    raw = _load(SERVICE, {})
    raw[bot] = {"state": state, "ts": int(time.time() * 1000), "note": note[:200]}
    _save(SERVICE, raw)


def bot57_pid() -> int:
    try:
        return int((BOT57 / "state" / "testnet57.pid").read_text().strip())
    except Exception:
        return 0


def _bot57_open_positions() -> int:
    try:
        live = json.loads((BOT57 / "state" / "live.json").read_text(encoding="utf-8"))
        return len(live.get("positions") or {})
    except Exception:  # noqa: BLE001
        return 0


def start_bot57() -> str:
    try:
        (BOT57 / "state" / "WATCH_OFF").unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass
    pid = bot57_pid()
    if pid and proc_alive(pid, "python"):
        return f"BOT57 ya activo (pid {pid})"
    loop_s = "15"
    try:
        cfg = json.loads((BOT57 / "config.json").read_text(encoding="utf-8"))
        loop_s = str(int(cfg.get("loop_seconds") or 15))
    except Exception:  # noqa: BLE001
        pass
    # -u: sin buffer. Sin él el stdout se queda en memoria y state/bot57.out no
    # crece hasta juntar 8 KB, así que un bot recién reiniciado parece mudo.
    p = run_hidden([sys.executable, "-u", "testnet57.py", "--loop", loop_s],
                   BOT57, "bot57.out")
    return f"BOT57 iniciado (pid {p}, loop {loop_s}s)"


def stop_bot57() -> str:
    # Marca para el vigilante 24/7: parada deliberada, no relanzar.
    try:
        (BOT57 / "state").mkdir(parents=True, exist_ok=True)
        (BOT57 / "state" / "WATCH_OFF").write_text("parada manual desde BOT DESK\n", encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    pid = bot57_pid()
    if not pid or not proc_alive(pid, "python"):
        (BOT57 / "state" / "testnet57.pid").unlink(missing_ok=True)
        return "BOT57 ya estaba detenido"
    npos = _bot57_open_positions()
    if os.name == "nt":
        run_quiet(["taskkill", "/PID", str(pid), "/T", "/F"], timeout=15)
    else:
        # POSIX: taskkill no existe aquí; SIGTERM y, si no cede, SIGKILL.
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.kill(int(pid), sig)
            except OSError:
                break
            time.sleep(2.0)
            if not proc_alive(pid):
                break
    # taskkill /F se salta el finally del bot: hay que dejar el estado a mano o
    # el panel muestra «loop: true» y una posición que ya nadie gestiona.
    (BOT57 / "state" / "testnet57.pid").unlink(missing_ok=True)
    try:
        (BOT57 / "state" / "heartbeat57.json").write_text(json.dumps({
            "ts": int(time.time() * 1000), "pid": 0, "loop": False,
            "positions": npos, "pending": 0, "stopped_by": "desk",
        }), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    tail = f" · {npos} posición(es) abierta(s) con su stop en el exchange" if npos else ""
    return f"BOT57 detenido (pid {pid}){tail}"


def start_bot55() -> str:
    if _bot55_is_ai():
        pid = 0
        try:
            pid = int((BOT55 / "state" / "bot.pid").read_text().strip())
        except Exception:
            pass
        if pid and proc_alive(pid, "python"):
            return f"BOT55AI ya activo (pid {pid})"
        (BOT55 / "state").mkdir(parents=True, exist_ok=True)
        p = run_hidden([sys.executable, "-u", str(BOT55 / "bot55ai.py"),
                        "--config", str(BOT55 / "config.json")],
                       BOT55, "bot55.out")
        return f"BOT55AI iniciado (pid {p})"
    hb = {}
    try:
        hb = json.loads((BOT55 / "state" / "heartbeat.json").read_text())
    except Exception:
        pass
    pid = int(hb.get("pid") or 0)
    if pid and proc_alive(pid):
        return f"BOT55 ya activo (pid {pid})"
    p = run_hidden([sys.executable, "watch.py", "--loop", "60", "--force"],
                   BOT55 / "scripts", "bot55.out")
    return f"BOT55 iniciado (pid {p})"


def stop_bot55() -> str:
    if _bot55_is_ai():
        pid = 0
        try:
            pid = int((BOT55 / "state" / "bot.pid").read_text().strip())
        except Exception:
            pass
        if not pid or not proc_alive(pid, "python"):
            (BOT55 / "state" / "bot.pid").unlink(missing_ok=True)
            return "BOT55AI ya estaba detenido"
        if os.name == "nt":
            run_quiet(["taskkill", "/PID", str(pid), "/T", "/F"], timeout=15)
        else:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.kill(int(pid), sig)
                except OSError:
                    break
                time.sleep(2.0)
                if not proc_alive(pid):
                    break
        (BOT55 / "state" / "bot.pid").unlink(missing_ok=True)
        return f"BOT55AI detenido (pid {pid})"
    hb = {}
    try:
        hb = json.loads((BOT55 / "state" / "heartbeat.json").read_text())
    except Exception:
        pass
    pid = int(hb.get("pid") or 0)
    if not pid or not proc_alive(pid):
        return "BOT55 ya estaba detenido"
    run_quiet(["taskkill", "/PID", str(pid), "/T", "/F"], timeout=15)
    return f"BOT55 detenido (pid {pid})"


def start_bot56() -> str:
    try:
        pid = int((BOT56 / "state" / "testnet.pid").read_text().strip())
        if proc_alive(pid):
            return f"BOT56 ya activo (pid {pid})"
    except Exception:
        pass
    p = run_hidden([sys.executable, "testnet_bot.py", "--loop", "30"],
                   BOT56, "bot56.out")
    return f"BOT56 iniciado (pid {p})"


def stop_bot56() -> str:
    r = subprocess.run([sys.executable, "testnet_bot.py", "--stop"], cwd=str(BOT56),
                       capture_output=True, text=True, timeout=30,
                       encoding=_CMD_ENC, errors="replace",
                       creationflags=CREATE_NO_WINDOW)
    return (r.stdout or r.stderr or "BOT56 detenido").strip()[:300]


def flatten_bot56() -> str:
    r = subprocess.run([sys.executable, "testnet_bot.py", "--flatten"], cwd=str(BOT56),
                       capture_output=True, text=True, timeout=60,
                       encoding=_CMD_ENC, errors="replace",
                       creationflags=CREATE_NO_WINDOW)
    return (r.stdout or r.stderr or "BOT56 plano").strip()[:300]


def filters(symbol: str) -> tuple[float, int]:
    def f():
        loads = json.loads(urllib.request.urlopen(TRADE + "/fapi/v1/exchangeInfo", timeout=15).read())
        for item in loads["symbols"]:
            if item["symbol"] == symbol:
                for flt in item["filters"]:
                    if flt["filterType"] == "LOT_SIZE":
                        step = float(flt["stepSize"])
                        return step, max(0, int(round(-math.log10(step))))
        return 0.001, 3
    try:
        return cached("f:" + symbol, 300, f)
    except Exception:
        return 0.001, 3


def flatten_bot55() -> str:
    if _bot55_is_ai():
        pid = 0
        try:
            pid = int((BOT55 / "state" / "bot.pid").read_text().strip())
        except Exception:
            pass
        if pid and proc_alive(pid, "python"):
            (BOT55 / "state").mkdir(parents=True, exist_ok=True)
            (BOT55 / "state" / "FLATTEN").write_text("FLATTEN desde BOT DESK\n", encoding="utf-8")
            return "BOT55AI: cierre encolado (se ejecuta en el próximo tick del bot)"
        res = subprocess.run(
            [sys.executable, str(BOT55 / "bot55ai.py"), "--config",
             str(BOT55 / "config.json"), "--flatten"],
            cwd=str(BOT55), capture_output=True, text=True, timeout=60,
            encoding="utf-8", errors="replace",
        )
        return "BOT55AI: " + ((res.stdout or res.stderr or "sin salida").strip()[:300])
    cfg = bot55_config()
    allowed = {x + "USDT" for x in cfg.get("symbols", [])}
    rows = signed("/fapi/v2/positionRisk") or []
    done = []
    for p in rows:
        sym = p.get("symbol")
        amt = float(p.get("positionAmt") or 0)
        if sym not in allowed or abs(amt) < 1e-12:
            continue
        signed("/fapi/v1/allOpenOrders", {"symbol": sym}, "DELETE")
        step, dec = filters(sym)
        qty = math.floor(abs(amt) / step) * step
        if qty <= 0:
            continue
        side = "SELL" if amt > 0 else "BUY"
        r = signed("/fapi/v1/order", {"symbol": sym, "side": side, "type": "MARKET",
                                      "quantity": f"{qty:.{dec}f}", "reduceOnly": "true"}, "POST")
        done.append(f"{sym} {qty:.{dec}f} {'cerrada' if r else 'error'}")
    return ("BOT55AI: " if _bot55_is_ai() else "BOT55: ") + (", ".join(done) if done else "sin posiciones abiertas")


def do_control(payload: dict, origin: str, remote: str) -> dict:
    action = str(payload.get("action") or "").lower()
    bot = str(payload.get("bot") or "").lower()
    confirm = str(payload.get("confirm") or "").strip().upper()
    if origin and not (origin.startswith("http://127.0.0.1:8766") or origin.startswith("http://localhost:8766")):
        return {"ok": False, "error": "origen no permitido"}
    if confirm != "CONFIRMAR":
        return {"ok": False, "error": "escribe CONFIRMAR para ejecutar"}
    if bot not in ("bot55", "bot56", "bot57") or action not in (
            "start", "stop", "halt", "resume", "flatten", "service_out", "service_in"):
        return {"ok": False, "error": "acción o bot inválido"}
    base = {"bot55": BOT55, "bot56": BOT56, "bot57": BOT57}[bot]
    starters = {"bot55": start_bot55, "bot56": start_bot56, "bot57": start_bot57}
    stoppers = {"bot55": stop_bot55, "bot56": stop_bot56, "bot57": stop_bot57}
    if service_map().get(bot) == "out" and action in ("start", "resume"):
        return {"ok": False, "error": f"{bot.upper()} está fuera de servicio: "
                                      f"ponlo en servicio antes de arrancarlo"}
    if bot == "bot57" and action in ("halt", "resume"):
        return {"ok": False, "error": "BOT57 no lee HALT: usa Parar (detiene el proceso) "
                                      "o Fuera de servicio"}
    if bot == "bot57" and action == "flatten":
        return {"ok": False, "error": "BOT57 opera en hedge: su cierre va por el bot, no por Flatten"}
    try:
        if action == "service_out":
            (base / "state").mkdir(parents=True, exist_ok=True)
            if bot != "bot57":
                (base / "state" / "HALT").write_text("FUERA DE SERVICIO desde BOT DESK\n",
                                                     encoding="utf-8")
            msg = stoppers[bot]()
            set_service(bot, "out", "desde BOT DESK")
            msg = f"{bot.upper()} fuera de servicio · {msg}"
        elif action == "service_in":
            set_service(bot, "on", "desde BOT DESK")
            halted = (base / "state" / "HALT").exists()
            msg = f"{bot.upper()} en servicio" + (
                " · sigue en HALT: pulsa Reanudar para permitir entradas" if halted else "")
        elif action == "halt":
            (base / "state" / "HALT").write_text("HALT desde BOT DESK\n", encoding="utf-8")
            msg = f"{bot.upper()} en HALT"
        elif action == "resume":
            (base / "state" / "HALT").unlink(missing_ok=True)
            msg = f"{bot.upper()} reanudado"
        elif action == "flatten":
            msg = flatten_bot55() if bot == "bot55" else flatten_bot56()
        elif action == "start":
            msg = starters[bot]()
        else:
            msg = stoppers[bot]()
        audit_write(action, bot, True, msg, remote)
        alert_add("warn" if action in ("halt", "stop", "flatten", "service_out") else "info",
                  bot.upper(), f"{bot.upper()} {action}", msg, f"ctl:{bot}:{action}:{int(time.time())}", 5)
        return {"ok": True, "detail": msg, "audit": audit_tail(6)}
    except Exception as exc:  # noqa: BLE001
        audit_write(action, bot, False, str(exc), remote)
        return {"ok": False, "error": str(exc)[:300]}



def do_manual(payload: dict, origin: str, remote: str) -> dict:
    """Encola una orden manual de BOT57; la ejecuta el propio bot.

    El DESK no manda la orden al exchange: deja el comando en
    `state/manual_order.json` y el bucle del bot lo ejecuta en su siguiente
    pasada (≤ `loop_seconds`). Así la posición nace con stop y TP colocados y
    `manage()` la sigue como cualquier otra; una orden enviada desde aquí sin
    dueño del estado quedaría sin protección en cuanto el bot reiniciase.
    """
    kind = str(payload.get("kind") or "open").lower()
    side = str(payload.get("side") or "").upper()
    confirm = str(payload.get("confirm") or "").strip().upper()
    if origin and not re.match(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?(/|$)", origin):
        return {"ok": False, "error": "origen no permitido: abre el DESK en 127.0.0.1"}
    if confirm != "CONFIRMAR":
        return {"ok": False, "error": "escribe CONFIRMAR para enviar la orden"}
    if kind not in ("open", "close") or side not in ("LONG", "SHORT"):
        return {"ok": False, "error": "orden inválida: kind open/close y side LONG/SHORT"}
    pid = bot57_pid()
    if not (pid and proc_alive(pid, "python")):
        return {"ok": False, "error": "BOT57 está parado: arráncalo para que la orden "
                                      "nazca con su stop y su TP en el exchange"}
    hb = _load(BOT57 / "state" / "heartbeat57.json", {})
    age = (time.time() * 1000 - float(hb.get("ts") or 0)) / 1000
    if age > max(120.0, 4 * float((hb.get("loop_seconds") or 15))):
        return {"ok": False, "error": f"el bucle de BOT57 no late desde hace {age:.0f} s: "
                                      "mira state/bot57.out antes de operar"}
    st = _load(BOT57 / "state" / "live.json", {})
    if kind == "open":
        if (BOT57 / "state" / "HALT").exists():
            return {"ok": False, "error": "BOT57 está en HALT: reanúdalo o quita la marca"}
        if side in (st.get("positions") or {}):
            return {"ok": False, "error": f"ya hay una posición {side} abierta: usa Cerrar"}
        try:
            md = signed("/fapi/v1/positionSide/dual") or {}
            if not md.get("dualSidePosition"):
                return {"ok": False, "error": "la cuenta está en one-way: BOT57 exige hedge mode"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"no se pudo leer el modo de posición: {str(exc)[:120]}"}
        try:
            notional = float(payload.get("notional") or 0)
        except Exception:
            notional = 0.0
        cfg = _load(BOT57 / "config.json", {})
        cap = min(MANUAL_MAX_NOTIONAL, float(cfg.get("max_notional_per_side") or MANUAL_MAX_NOTIONAL))
        if notional < MANUAL_MIN_NOTIONAL or notional > cap:
            return {"ok": False, "error": f"tamaño fuera de rango: {MANUAL_MIN_NOTIONAL:.0f} a {cap:.0f} USDT"}
    else:
        if side not in (st.get("positions") or {}) and not _bot57_position_on_exchange(side):
            return {"ok": False, "error": f"no hay posición {side} abierta"}
        notional = 0.0
    prev = _load(MANUAL_CMD, {})
    if prev and (time.time() * 1000 - float(prev.get("ts") or 0)) < 60_000:
        return {"ok": False, "error": "ya hay una orden manual en curso: espera a que el bot la tome"}
    cmd = {"id": uuid.uuid4().hex[:12], "ts": int(time.time() * 1000), "kind": kind,
           "side": side, "notional": round(notional, 2), "origin": remote}
    _save(MANUAL_CMD, cmd)
    detail = (f"{side} a mercado por {notional:.0f} USDT · stop y TP del mapa 100x"
              if kind == "open" else f"cierro {side} a mercado")
    audit_write(f"manual_{kind}", "bot57", True,
                f"{detail} (cmd {cmd['id']}, pendiente de ejecutar)", remote)
    alert_add("warn", "BOT57", f"orden manual {side}",
              detail, f"man:{cmd['id']}", 0)
    return {"ok": True, "detail": f"{detail} · encolada ({cmd['id']})",
            "id": cmd["id"], "audit": audit_tail(6)}


def _bot57_position_on_exchange(side: str) -> bool:
    try:
        rows = signed("/fapi/v2/positionRisk") or []
        for r in rows:
            if r.get("symbol") == "BTCUSDT" and r.get("positionSide") == side:
                return abs(float(r.get("positionAmt") or 0)) > 0
    except Exception:  # noqa: BLE001
        return False
    return False


def _load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def alert_list(n: int = 50) -> list[dict]:
    return sorted(_load(ALERTS, []), key=lambda x: x.get("ts", 0), reverse=True)[:n]


def alert_unread() -> int:
    return sum(1 for x in _load(ALERTS, []) if not x.get("read"))


def alert_add(level: str, source: str, title: str, detail: str, key: str | None = None,
              cooldown: int = 3600, state: dict | None = None) -> bool:
    now = int(time.time() * 1000)
    with ALERT_LOCK:
        st = state if state is not None else _load(ALERT_STATE, {})
        seen = st.setdefault("seen", {})
        if key and now - int(seen.get(key, 0)) < cooldown * 1000:
            return False
        seen[key or f"{source}:{now}"] = now
        rows = _load(ALERTS, [])
        rows.append({"id": now, "ts": now, "level": level, "source": source,
                     "title": title, "detail": detail, "read": False})
        _save(ALERTS, rows[-250:])
        if state is None:
            _save(ALERT_STATE, st)
        return True


def mark_alerts_read(ids: list[int] | None, all_: bool = False) -> int:
    with ALERT_LOCK:
        rows = _load(ALERTS, [])
        n = 0
        for r in rows:
            if all_ or (ids and int(r.get("id", 0)) in ids):
                if not r.get("read"):
                    r["read"] = True
                    n += 1
        _save(ALERTS, rows)
        return n


def evaluate_alerts(o: dict) -> None:
    cfg = _load(ROOT / "config.json", {})
    stale = int(cfg.get("stale_sec", 300))
    dd_limit = float(cfg.get("max_dd_pct", 10.0))
    day_loss = float(cfg.get("daily_loss_pct", 2.0))
    b55, b56 = o.get("bot55", {}), o.get("bot56", {})
    positions = o.get("account", {}).get("positions", [])
    p55symbols = {s + "USDT" for s in b55.get("symbols", [])}
    pos55 = sum(1 for p in positions if p.get("symbol") in p55symbols)
    s55 = (b55.get("signals") or [{}])[0]
    s56 = (b56.get("signals") or [{}])[0]
    with ALERT_LOCK:
        st = _load(ALERT_STATE, {})
        now = int(time.time() * 1000)
        first = not st.get("init")
        if first:
            st.update({"init": True, "b55_alive": bool(b55.get("alive")),
                       "b55_halted": bool(b55.get("halted")),
                       "b56_alive": bool(b56.get("alive")),
                       "b56_phase": (b56.get("pos") or {}).get("phase", "flat"),
                       "b55_pos": pos55, "last_sig55": int(s55.get("ts") or 0),
                       "last_sig56": int(s56.get("ts") or 0), "stale55": False,
                       "stale56": False, "day": time.strftime("%Y-%m-%d", time.gmtime())})
            _save(ALERT_STATE, st)
            return
        def emit(level, src, title, detail, key, cool=3600):
            seen = st.setdefault("seen", {})
            if now - int(seen.get(key, 0)) < cool * 1000:
                return
            seen[key] = now
            rows = _load(ALERTS, [])
            rows.append({"id": now + len(rows), "ts": now, "level": level, "source": src,
                         "title": title, "detail": detail, "read": False})
            _save(ALERTS, rows[-250:])

        # señales nuevas
        if s55 and int(s55.get("ts") or 0) != int(st.get("last_sig55") or 0):
            st["last_sig55"] = int(s55.get("ts") or 0)
            if int(s55.get("side") or 0) != 0:
                emit("info", "BOT55AI", "Nueva señal BOT55AI",
                     f"{s55.get('symbol')} {'LONG' if s55.get('side')==1 else 'SHORT'} · {s55.get('reason') or ''}",
                     f"sig55:{s55.get('ts')}")
        if s56 and int(s56.get("ts") or 0) != int(st.get("last_sig56") or 0):
            st["last_sig56"] = int(s56.get("ts") or 0)
            if int(s56.get("side") or 0) != 0:
                emit("info", "BOT56", "Nueva señal BOT56",
                     f"BTCUSDT {'LONG' if s56.get('side')==1 else 'SHORT'} · score {s56.get('score')} · {s56.get('mode')}",
                     f"sig56:{s56.get('ts')}")
        # estados
        for src, val, key, label in (("BOT55AI", bool(b55.get("alive")), "b55_alive", "BOT55AI"),
                                     ("BOT56", bool(b56.get("alive")), "b56_alive", "BOT56")):
            if val != bool(st.get(key)):
                st[key] = val
                emit("info" if val else "critical", src,
                     f"{label} {'arrancado' if val else 'detenido'}",
                     "El loop está activo." if val else "El loop no responde.", f"{key}:{val}", 60)
        for src, val, key, label in (("BOT55AI", bool(b55.get("halted")), "b55_halted", "BOT55AI"),
                                     ("BOT56", bool(b56.get("halted")), "b56_halted", "BOT56")):
            if val != bool(st.get(key)):
                st[key] = val
                emit("warn" if val else "info", src,
                     f"{label} {'en HALT' if val else 'reanudado'}",
                     "Entradas nuevas bloqueadas." if val else "Entradas nuevas permitidas.",
                     f"{key}:{val}", 60)
        # staleness
        if b55.get("alive") and int(b55.get("age") or 0) > stale:
            if not st.get("stale55"):
                emit("warn", "BOT55AI", "BOT55AI sin latido", f"Último heartbeat hace {b55.get('age')} s.", "stale55", stale)
            st["stale55"] = True
        else:
            st["stale55"] = False
        if b56.get("alive") and int(b56.get("log_age") or 0) > stale:
            if not st.get("stale56"):
                emit("warn", "BOT56", "BOT56 sin latido", f"Último log hace {b56.get('log_age')} s.", "stale56", stale)
            st["stale56"] = True
        else:
            st["stale56"] = False
        # posición BOT56
        phase = (b56.get("pos") or {}).get("phase", "flat")
        if phase != st.get("b56_phase"):
            st["b56_phase"] = phase
            if phase == "open":
                emit("info", "BOT56", "BOT56 abrió posición",
                     f"{'LONG' if (b56.get('pos') or {}).get('side')==1 else 'SHORT'} a {b56.get('pos',{}).get('entry')}",
                     f"b56pos:{phase}:{now//60000}", 300)
            elif phase == "flat":
                emit("info", "BOT56", "BOT56 sin posición", "Posición cerrada.", f"b56pos:flat:{now//60000}", 300)
        # posiciones BOT55
        if pos55 != int(st.get("b55_pos") or 0):
            st["b55_pos"] = pos55
            emit("info", "BOT55AI", "Cambio de posiciones BOT55AI", f"Posiciones abiertas: {pos55}.", f"b55pos:{pos55}:{now//60000}", 300)
        # pérdida diaria / drawdown BOT56
        day = time.strftime("%Y-%m-%d", time.gmtime())
        if st.get("day") != day:
            st["day"] = day
        if b56.get("n"):
            limit = -(float(b56.get("initial") or 500) * day_loss / 100)
            if float(b56.get("daily") or 0) <= limit:
                emit("critical", "BOT56", "Pérdida diaria", f"{b56.get('daily'):+.2f} USDT hoy.", f"daily:{day}", 86400)
            if float(b56.get("dd") or 0) >= dd_limit:
                emit("critical", "BOT56", "Drawdown alto", f"DD {b56.get('dd'):.1f}% sobre 500.", f"dd:{day}", 86400)
        _save(ALERT_STATE, st)


def pnl_data(bot: str, days: int = 90) -> dict:
    days = max(7, min(int(days), 365))
    cutoff = int((time.time() - days * 86400) * 1000)
    rows = []
    open_pnl = None
    open_pos = None
    initial = 500.0
    try:
        if bot == "bot55":
            if _bot55_is_ai():
                initial = float((_load(BOT55 / "config.json", {}) or {}).get("equity") or 1000.0)
                try:
                    for ln in (BOT55 / "state" / "trades.jsonl").read_text(
                            encoding="utf-8", errors="ignore").splitlines():
                        try:
                            t = json.loads(ln)
                        except Exception:
                            continue
                        ts = int(t.get("ts") or 0)
                        if ts < cutoff:
                            continue
                        side = 1 if str(t.get("side") or "").upper() == "LONG" else -1
                        rows.append({"ts": ts, "symbol": t.get("symbol", "BTCUSDT"),
                                     "side": side, "entry": float(t.get("entry") or 0),
                                     "exit": float(t.get("exit") or 0),
                                     "qty": float(t.get("qty") or 0),
                                     "pnl": float(t.get("pnl") or 0),
                                     "reason": t.get("reason", "")})
                except Exception:
                    rows = []
                st55 = _load(BOT55 / "state" / "status.json", {}) or {}
                open_pnl = float(st55.get("open_pnl") or 0)
                pos55 = st55.get("position")
                if pos55:
                    open_pos = {
                        "ts": int(pos55.get("entry_ts") or st55.get("ts") or 0),
                        "symbol": st55.get("symbol") or "BTCUSDT",
                        "side": 1 if str(pos55.get("side")).upper() == "LONG" else -1,
                        "entry": float(pos55.get("entry") or 0),
                        "exit": None,
                        "sl": float(pos55.get("sl") or 0),
                        "tp": float(pos55.get("tp") or 0),
                        "qty": float(pos55.get("qty") or 0),
                        "pnl": open_pnl, "reason": "ABIERTA",
                        "regime": pos55.get("regime"),
                    }
            else:
                con = sqlite3.connect(f"file:{BOT55 / 'state' / 'ledger.db'}?mode=ro", uri=True, timeout=2)
                con.row_factory = sqlite3.Row
                q = ("select exit_ts as ts, symbol, side, entry, exit, qty, pnl, reason "
                     "from trades where exit_ts>=? order by exit_ts",)
                rows = [dict(x) for x in con.execute(*q, (cutoff,))]
                con.close()
        elif bot == "bot57":
            st = _load(BOT57 / "state" / "live.json", {})
            for t in st.get("trades", []):
                ts = int(t.get("ts") or t.get("exit_ts") or 0)
                if ts < cutoff:
                    continue
                side = t.get("side")
                if isinstance(side, str):
                    side = 1 if side.upper() == "LONG" else -1
                rows.append({"ts": ts, "symbol": t.get("symbol", "BTCUSDT"),
                             "side": int(side or 0), "entry": float(t.get("entry") or 0),
                             "exit": float(t.get("exit") or 0), "qty": float(t.get("qty") or 0),
                             "pnl": float(t.get("pnl") or 0), "reason": t.get("reason", "live")})
            try:
                open_pnl = float(bot57().get("upnl") or 0)
            except Exception:
                open_pnl = 0.0
        else:
            con = sqlite3.connect(f"file:{BOT56 / 'state' / 'ledger.db'}?mode=ro", uri=True, timeout=2)
            con.row_factory = sqlite3.Row
            q = ("select ts, 'BTCUSDT' as symbol, side, entry, exit, qty, pnl, reason "
                 "from trades where ts>=? order by ts",)
            rows = [dict(x) for x in con.execute(*q, (cutoff,))]
            con.close()
    except Exception:
        rows = []
    realized = sum(float(x.get("pnl") or 0) for x in rows)
    wins = [x for x in rows if float(x.get("pnl") or 0) > 0]
    losses = [x for x in rows if float(x.get("pnl") or 0) <= 0]
    gw = sum(float(x["pnl"]) for x in wins)
    gl = abs(sum(float(x["pnl"]) for x in losses))
    eq, peak, mdd = initial, initial, 0.0
    daily: dict[str, float] = {}
    for x in rows:
        p = float(x.get("pnl") or 0)
        d = time.strftime("%Y-%m-%d", time.gmtime(int(x["ts"]) / 1000))
        daily[d] = daily.get(d, 0.0) + p
        eq += p
        peak = max(peak, eq)
        mdd = max(mdd, (peak - eq) / peak if peak else 0)
    series = []
    eqd = initial
    for d in sorted(daily):
        eqd += daily[d]
        series.append({"date": d, "pnl": round(daily[d], 2), "equity": round(eqd, 2)})
    return {
        "ok": True, "bot": bot, "days": days, "empty": not rows,
        "summary": {"pnl": round(realized, 2), "n": len(rows), "wins": len(wins),
                    "winrate": round(len(wins) / len(rows) * 100, 1) if rows else 0.0,
                    "pf": round(gw / gl, 2) if gl else (99.99 if gw else 0.0),
                    "maxdd": round(mdd * 100, 2), "avg": round(realized / len(rows), 2) if rows else 0.0,
                    "best": round(max(daily.values()), 2) if daily else 0.0,
                    "worst": round(min(daily.values()), 2) if daily else 0.0,
                    "equity": round(eq, 2), "initial": initial, "open_pnl": open_pnl},
        "daily": series,
        "open": open_pos,
        "trades": [{**x, "pnl": round(float(x.get("pnl") or 0), 2)} for x in rows[-20:]][::-1],
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body: bytes, ctype: str):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)



    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/alerts/read":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(min(n, 4096)) or b"{}")
                result = {"ok": True, "marked": mark_alerts_read(payload.get("ids"), bool(payload.get("all")))}
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "error": str(exc)[:200]}
            body = json.dumps(result).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path not in ("/api/control", "/api/manual"):
            self.send_error(404)
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(min(n, 4096)) or b"{}")
            origin = self.headers.get("Origin") or self.headers.get("Referer") or ""
            remote = self.client_address[0]
            result = (do_manual if u.path == "/api/manual" else do_control)(payload, origin, remote)
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": str(exc)[:200]}
        body = json.dumps(result, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        try:
            if u.path == "/api/overview":
                self._send(json.dumps(overview(), default=str).encode(), "application/json")
            elif u.path == "/api/candles":
                symbol = q.get("symbol", "BTCUSDT")
                interval = q.get("interval", "5m")
                limit = max(60, min(1500, int(q.get("limit", 600))))
                self._send(json.dumps(cached(f"kl:{symbol}:{interval}:{limit}", 8,
                                             lambda: candles(symbol, interval, limit)),
                                      default=str).encode(), "application/json")
            elif u.path == "/api/markers":
                symbol = q.get("symbol", "BTCUSDT")
                interval = q.get("interval", "5m")
                cs = cached(f"kl:{symbol}:{interval}:600", 8,
                            lambda: candles(symbol, interval, 600))
                self._send(json.dumps(markers(symbol, interval, cs), default=str).encode(), "application/json")
            elif u.path == "/api/ops":
                symbol = q.get("symbol", "BTCUSDT")
                self._send(json.dumps(ops57(symbol), default=str).encode(), "application/json")
            elif u.path == "/api/mark":
                symbol = q.get("symbol", "BTCUSDT")
                interval = q.get("interval", "5m")
                limit = max(60, min(1500, int(q.get("limit", 600))))
                self._send(json.dumps(mark_series(symbol, interval, limit),
                                      default=str).encode(), "application/json")
            elif u.path == "/api/pnl":
                self._send(json.dumps(pnl_data(q.get("bot", "bot56"), int(q.get("days", 90))),
                                      default=str).encode(), "application/json")
            elif u.path == "/api/alerts":
                self._send(json.dumps({"alerts": alert_list(int(q.get("limit", 80))),
                                       "unread": alert_unread()}, default=str).encode(), "application/json")
            elif u.path == "/api/liquidity":
                symbol = q.get("symbol", "BTCUSDT")
                interval = q.get("interval", "5m")
                self._send(json.dumps(cached("liq:" + symbol, 10,
                                             lambda: liquidity(symbol, interval)),
                                      default=str).encode(), "application/json")
            elif u.path == "/api/heat":
                symbol = q.get("symbol", "BTCUSDT")
                bars = max(60, min(480, int(q.get("bars", 288))))
                tier = (q.get("tier") or "all").strip().lower()
                self._send(json.dumps(cached(f"heat:{symbol}:{bars}:{tier}", 60,
                                             lambda: heatmap_grid(symbol, bars, tier=tier)),
                                      default=str).encode(), "application/json")
            elif u.path == "/api/hft":
                self._send(json.dumps(hft_data(), default=str).encode(), "application/json")
            else:
                name = "index.html" if u.path in ("/", "") else u.path.lstrip("/")
                path = ROOT / name
                if not path.exists() or path.parent != ROOT:
                    self.send_error(404)
                    return
                ctype = {"html": "text/html; charset=utf-8", "js": "application/javascript",
                         "css": "text/css"}.get(path.suffix.lstrip("."), "application/octet-stream")
                self._send(path.read_bytes(), ctype)
        except Exception as exc:  # noqa: BLE001
            body = json.dumps({"ok": False, "error": str(exc)[:200]}).encode()
            self._send(body, "application/json")


class Server(ThreadingHTTPServer):
    allow_reuse_address = True


def main() -> int:
    global PORT
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    PORT = args.port
    load_env()
    srv = Server((args.host, args.port), Handler)
    print(f"BOT DESK · http://{args.host}:{args.port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())