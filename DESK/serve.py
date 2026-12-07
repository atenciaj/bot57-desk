#!/usr/bin/env python3
"""BOT DESK · cockpit local con controles testnet para BOT55 y BOT56.

    python serve.py --port 8766

Los controles exigen confirmación y validan el origen local. No hay ruta a la
cuenta real: solo testnet y claves en el servidor.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import math
import os
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HERMES = ROOT.parent
BOT55 = HERMES / "BOT"
BOT56 = HERMES / "BOTS" / "BOT56"
BOT57 = HERMES / "BOTS" / "BOT57"
MARKET = "https://fapi.binance.com"
TRADE = "https://testnet.binancefuture.com"
PORT = 8766
AUDIT = ROOT / "state" / "audit.log"
ALERTS = ROOT / "state" / "alerts.json"
ALERT_STATE = ROOT / "state" / "alert_state.json"
ALERT_LOCK = threading.Lock()
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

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
    url = MARKET + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "bot-desk/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


def signed(path: str, params: dict | None = None, method: str = "GET"):
    load_env()
    key = os.environ.get("BINANCE_TESTNET_KEY", "")
    secret = os.environ.get("BINANCE_TESTNET_SECRET", "")
    if not key or not secret:
        return None
    p = dict(params or {})
    p["timestamp"] = int(time.time() * 1000)
    p["recvWindow"] = 5000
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


def bot55_config() -> dict:
    try:
        limits = json.loads((BOT55 / "config" / "limits.json").read_text())
        universe = json.loads((BOT55 / "config" / "universe.json").read_text())
        return {"limits": limits, "symbols": universe.get("symbols", [])}
    except Exception:
        return {"limits": {}, "symbols": []}


def bot55() -> dict:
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
        md = signed("/fapi/v1/positionSide/dual") or {}
        hedge = bool(md.get("dualSidePosition"))
    except Exception:
        hedge = False
    try:
        mark = float((signed("/fapi/v1/premiumIndex", {"symbol": "BTCUSDT"}) or {}).get("markPrice") or 0)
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
        "symbol": c.get("symbol", "BTCUSDT"), "label": label, "hedge": hedge, "mark": mark, "positions": positions,
        "pending": pending, "upnl": round(sum(x["upnl"] for x in positions), 2),
        "last_bar": st.get("last_bar", 0), "range": st.get("range"),
        "config": c,
        "paper": (BOT57 / "state" / "paper.json").exists(),
        "heartbeat": hb,
    }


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
    cfg = bot55_config()
    symbols = ["BTC"] + cfg["symbols"]
    want = {s + "USDT" for s in symbols}
    try:
        rows = public("/fapi/v1/ticker/24hr")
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
    acct = cached("account", 10, account)
    b55 = bot55()
    b56 = cached("bot56", 5, bot56)
    b57 = cached("bot57", 3, bot57)
    q = cached("quotes", 5, quotes)
    alerts = []
    for s in b55.get("signals", [])[:6]:
        alerts.append({"ts": s["ts"], "src": "BOT55", "symbol": s["symbol"],
                       "side": s["side"], "reason": s.get("reason") or s.get("gate"),
                       "entry": s.get("entry")})
    for s in b56.get("signals", [])[:6]:
        alerts.append({"ts": s["ts"], "src": "BOT56", "symbol": "BTCUSDT",
                       "side": s["side"], "reason": s.get("mode") or s.get("reason"),
                       "entry": s.get("entry")})
    alerts.sort(key=lambda x: x["ts"], reverse=True)
    out = {"now": int(time.time() * 1000), "bot55": b55, "bot56": b56, "bot57": b57,
            "account": acct, "quotes": q, "alerts": alerts[:10],
            "config": {"donchian": cfg["limits"].get("donchian", 55),
                       "ema": cfg["limits"].get("ema", 200),
                       "timeframe": cfg["limits"].get("timeframe", "4h")},
            "audit": audit_tail(6)}
    evaluate_alerts(out)
    out["alert_unread"] = alert_unread()
    out["alerts_feed"] = alert_list(6)
    return out


def candles(symbol: str, interval: str, limit: int = 600) -> list[dict]:
    rows = public("/fapi/v1/klines", symbol=symbol, interval=interval, limit=limit)
    out = []
    for k in rows:
        out.append({"time": int(k[0]) // 1000, "open": float(k[1]), "high": float(k[2]),
                    "low": float(k[3]), "close": float(k[4]), "volume": float(k[5])})
    return out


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
    if symbol != "BTCUSDT":
        try:
            con = sqlite3.connect(f"file:{BOT55 / 'state' / 'ledger.db'}?mode=ro", uri=True, timeout=2)
            con.row_factory = sqlite3.Row
            rows = con.execute(
                "select ts,symbol,side,entry,stop,tp,reason from signals "
                "where symbol=? and gate='ok' and side!=0 order by id desc limit 40", (symbol,)).fetchall()
            con.close()
        except Exception:
            rows = []
        for r in rows:
            tm = snap(int(r["ts"]))
            if tm is None:
                continue
            side = int(r["side"] or 0)
            if side == 0:
                continue
            out.append({"time": tm, "position": "belowBar" if side == 1 else "aboveBar",
                        "color": "#22d3ee", "shape": "arrowUp" if side == 1 else "arrowDown",
                        "text": "55 " + ("L" if side == 1 else "S")})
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
        zones = []
        for side in ("long", "short"):
            for lev in liqmap.LEVERAGES:
                others = [(l, m[side][l]) for l in liqmap.LEVERAGES if l != lev]
                zs = liqmap.zones(m[side][lev], m["grid"], 8.0, 4, others)
                for z in zs[:3]:
                    if side == "long" and z["to"] >= m["price"]:
                        continue
                    if side == "short" and z["from"] <= m["price"]:
                        continue
                    zones.append({
                        "side": side, "tier": lev, "from": z["from"], "to": z["to"],
                        "buckets": z["buckets"], "score": round(z["score"], 1),
                        "tiers": z.get("tiers", 1), "tier_ids": z.get("tier_ids", []),
                    })
        zones.sort(key=lambda z: abs((z["from"] + z["to"]) / 2 - m["price"]))
        return {
            "ok": True, "symbol": symbol, "interval": interval,
            "price": m["price"], "grid": m["grid"], "long": m["long"],
            "short": m["short"], "all": m["all"], "bucket_pct": 0.1,
            "mmr": m["mmr"], "zones": zones[:14], "ts": int(time.time() * 1000),
            "quality": {"oi_points": len(oi), "source": "binance-oi-5m"},
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)[:160], "zones": []}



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


def proc_alive(pid: int) -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                             capture_output=True, text=True, timeout=5).stdout
        return str(pid) in out
    except Exception:
        return False


def pids_for(script: str) -> list[int]:
    try:
        ps = subprocess.run(["powershell", "-NoProfile", "-Command",
                             "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*" + script + "*' } | Select-Object -ExpandProperty ProcessId"],
                            capture_output=True, text=True, timeout=10).stdout
        return [int(x) for x in ps.split() if x.strip().isdigit()]
    except Exception:
        return []


def run_hidden(args: list[str], cwd: Path, log_name: str) -> int:
    log = ROOT / "state" / log_name
    log.parent.mkdir(parents=True, exist_ok=True)
    fh = open(log, "ab")
    p = subprocess.Popen(args, cwd=str(cwd), stdout=fh, stderr=subprocess.STDOUT,
                         creationflags=CREATE_NO_WINDOW)
    return p.pid


def start_bot55() -> str:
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
    hb = {}
    try:
        hb = json.loads((BOT55 / "state" / "heartbeat.json").read_text())
    except Exception:
        pass
    pid = int(hb.get("pid") or 0)
    if not pid or not proc_alive(pid):
        return "BOT55 ya estaba detenido"
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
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
                       capture_output=True, text=True, timeout=30)
    return (r.stdout or r.stderr or "BOT56 detenido").strip()[:300]


def flatten_bot56() -> str:
    r = subprocess.run([sys.executable, "testnet_bot.py", "--flatten"], cwd=str(BOT56),
                       capture_output=True, text=True, timeout=60)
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
    return "BOT55: " + (", ".join(done) if done else "sin posiciones abiertas")


def do_control(payload: dict, origin: str, remote: str) -> dict:
    action = str(payload.get("action") or "").lower()
    bot = str(payload.get("bot") or "").lower()
    confirm = str(payload.get("confirm") or "").strip().upper()
    if origin and not (origin.startswith("http://127.0.0.1:8766") or origin.startswith("http://localhost:8766")):
        return {"ok": False, "error": "origen no permitido"}
    if confirm != "CONFIRMAR":
        return {"ok": False, "error": "escribe CONFIRMAR para ejecutar"}
    if bot not in ("bot55", "bot56") or action not in ("start", "stop", "halt", "resume", "flatten"):
        return {"ok": False, "error": "acción o bot inválido"}
    try:
        if action == "halt":
            path = (BOT55 if bot == "bot55" else BOT56) / "state" / "HALT"
            path.write_text("HALT desde BOT DESK\n", encoding="utf-8")
            msg = f"{bot.upper()} en HALT"
        elif action == "resume":
            path = (BOT55 if bot == "bot55" else BOT56) / "state" / "HALT"
            path.unlink(missing_ok=True)
            msg = f"{bot.upper()} reanudado"
        elif action == "flatten":
            msg = flatten_bot55() if bot == "bot55" else flatten_bot56()
        elif action == "start":
            msg = start_bot55() if bot == "bot55" else start_bot56()
        else:
            msg = stop_bot55() if bot == "bot55" else stop_bot56()
        audit_write(action, bot, True, msg, remote)
        alert_add("warn" if action in ("halt", "stop", "flatten") else "info",
                  bot.upper(), f"{bot.upper()} {action}", msg, f"ctl:{bot}:{action}:{int(time.time())}", 5)
        return {"ok": True, "detail": msg, "audit": audit_tail(6)}
    except Exception as exc:  # noqa: BLE001
        audit_write(action, bot, False, str(exc), remote)
        return {"ok": False, "error": str(exc)[:300]}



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
                emit("info", "BOT55", "Nueva señal BOT55",
                     f"{s55.get('symbol')} {'LONG' if s55.get('side')==1 else 'SHORT'} · {s55.get('reason') or ''}",
                     f"sig55:{s55.get('ts')}")
        if s56 and int(s56.get("ts") or 0) != int(st.get("last_sig56") or 0):
            st["last_sig56"] = int(s56.get("ts") or 0)
            if int(s56.get("side") or 0) != 0:
                emit("info", "BOT56", "Nueva señal BOT56",
                     f"BTCUSDT {'LONG' if s56.get('side')==1 else 'SHORT'} · score {s56.get('score')} · {s56.get('mode')}",
                     f"sig56:{s56.get('ts')}")
        # estados
        for src, val, key, label in (("BOT55", bool(b55.get("alive")), "b55_alive", "BOT55"),
                                     ("BOT56", bool(b56.get("alive")), "b56_alive", "BOT56")):
            if val != bool(st.get(key)):
                st[key] = val
                emit("info" if val else "critical", src,
                     f"{label} {'arrancado' if val else 'detenido'}",
                     "El loop está activo." if val else "El loop no responde.", f"{key}:{val}", 60)
        for src, val, key, label in (("BOT55", bool(b55.get("halted")), "b55_halted", "BOT55"),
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
                emit("warn", "BOT55", "BOT55 sin latido", f"Último heartbeat hace {b55.get('age')} s.", "stale55", stale)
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
            emit("info", "BOT55", "Cambio de posiciones BOT55", f"Posiciones abiertas: {pos55}.", f"b55pos:{pos55}:{now//60000}", 300)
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
    try:
        if bot == "bot55":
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
    eq, peak, mdd = 500.0, 500.0, 0.0
    daily: dict[str, float] = {}
    for x in rows:
        p = float(x.get("pnl") or 0)
        d = time.strftime("%Y-%m-%d", time.gmtime(int(x["ts"]) / 1000))
        daily[d] = daily.get(d, 0.0) + p
        eq += p
        peak = max(peak, eq)
        mdd = max(mdd, (peak - eq) / peak if peak else 0)
    series = []
    eqd = 500.0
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
                    "equity": round(eq, 2), "initial": 500.0, "open_pnl": open_pnl},
        "daily": series,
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
        if u.path != "/api/control":
            self.send_error(404)
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(min(n, 4096)) or b"{}")
            origin = self.headers.get("Origin") or self.headers.get("Referer") or ""
            remote = self.client_address[0]
            result = do_control(payload, origin, remote)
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
                self._send(json.dumps(candles(symbol, interval, limit), default=str).encode(), "application/json")
            elif u.path == "/api/markers":
                symbol = q.get("symbol", "BTCUSDT")
                interval = q.get("interval", "5m")
                cs = candles(symbol, interval)
                self._send(json.dumps(markers(symbol, interval, cs), default=str).encode(), "application/json")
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
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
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
