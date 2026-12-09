#!/usr/bin/env python3
"""BOT57 · paper/forward para señales en niveles de liquidación 100x · BTC 5m.

No envía órdenes reales. El motor mantiene dos posiciones independientes
(LONG y SHORT) y está pensado para un modo hedge cuando se conecte a testnet
con una cuenta/API key separada.

    python bot57.py --scan
    python bot57.py --once
    python bot57.py --paper --loop 60
    python bot57.py --status
    python bot57.py --selftest
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
B56 = ROOT.parent / "BOT56"
sys.path.insert(0, str(B56))
import liqmap  # noqa: E402

STATE = ROOT / "state"
PAPER = STATE / "paper.json"
LOG = STATE / "bot57.log"
CFG_PATH = ROOT / "config.json"


def cfg() -> dict:
    return json.loads(CFG_PATH.read_text(encoding="utf-8"))


def log(msg: str) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime())} {msg}\n"
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(line)
    print(line.rstrip())


def load() -> dict:
    try:
        st = json.loads(PAPER.read_text(encoding="utf-8"))
    except Exception:
        st = {}
    st.setdefault("start_equity", float(cfg()["equity"]))
    st.setdefault("equity", float(cfg()["equity"]))
    st.setdefault("day", time.strftime("%Y-%m-%d", time.gmtime()))
    st.setdefault("realized_today", 0.0)
    st.setdefault("trades_today", 0)
    st.setdefault("positions", {})
    st.setdefault("trades", [])
    st.setdefault("cooldowns", {})
    st.setdefault("pool_fills", [])
    st.setdefault("last_bar", 0)
    st.setdefault("marks", {})
    return st


def save(st: dict) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = PAPER.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    os.replace(tmp, PAPER)


def today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def _roll_day(st: dict) -> None:
    d = today()
    if st.get("day") != d:
        st["day"] = d
        st["realized_today"] = 0.0
        st["trades_today"] = 0


def _pct(a: float, b: float) -> float:
    return abs(a - b) / max(abs(b), 1e-9) * 100


def _zone_view(z: dict) -> dict:
    return {k: z.get(k) for k in ("from", "to", "buckets", "score", "tiers", "tier_ids", "tier")}


# ---------------------------------------------------------------------------
# Tendencia de marco superior (asimetría alcista/bajista del documento §4).
# Sesgo alcista -> solo largos. Sesgo bajista -> solo cortos. Falla abierto:
# si no hay datos de 1 h, no se veta nada.
# ---------------------------------------------------------------------------
_REGIME_CACHE: dict = {"ts": 0.0, "val": None}


def _ema(values: list[float], n: int) -> list[float]:
    if not values:
        return []
    k = 2.0 / (n + 1)
    out = [float(values[0])]
    for v in values[1:]:
        out.append(float(v) * k + out[-1] * (1 - k))
    return out


def regime(c: dict) -> dict:
    rc = dict(c.get("regime") or {})
    if not rc.get("enabled", True):
        return {"enabled": False, "bias": 0}
    ttl = float(rc.get("cache_seconds", 60))
    now = time.time()
    if _REGIME_CACHE["val"] is not None and now - float(_REGIME_CACHE["ts"]) < ttl:
        return dict(_REGIME_CACHE["val"])
    tf = str(rc.get("tf", "1h"))
    n = int(rc.get("ema", 200))
    lb = int(rc.get("slope_lookback", 6))
    out: dict = {"enabled": True, "tf": tf, "ema": n, "bias": 0}
    try:
        ks = liqmap.klines(c["symbol"], tf, n + lb + 10)
        closes = [float(k[4]) for k in ks]
        ema = _ema(closes, n)
        if len(ema) > lb:
            slope = (ema[-1] / ema[-1 - lb] - 1.0) * 100
            min_slope = float(rc.get("min_slope_pct", 0.0))
            out.update({"price": round(closes[-1], 2), "ema_last": round(ema[-1], 2),
                        "slope_pct": round(slope, 3)})
            if closes[-1] > ema[-1] and slope >= min_slope:
                out["bias"] = 1
            elif closes[-1] < ema[-1] and slope <= -min_slope:
                out["bias"] = -1
    except Exception as exc:  # falla abierto: sin datos no se bloquea
        out["error"] = str(exc)
    _REGIME_CACHE["ts"], _REGIME_CACHE["val"] = now, out
    return dict(out)


def vetoed(side: int, rc: dict) -> bool:
    bias = int((rc or {}).get("bias") or 0)
    if not (rc or {}).get("enabled", False) or bias == 0:
        return False
    return bias != side


# ---------------------------------------------------------------------------
# Un pool no se opera dos veces: el segundo toque pierde fuerza (doc §2).
# ---------------------------------------------------------------------------
def _pool_mid(z: dict) -> float | None:
    try:
        return (float(z["from"]) + float(z["to"])) / 2.0
    except Exception:
        return None


def pool_seen(fills: list[dict], side_name: str, z: dict, c: dict) -> bool:
    mid = _pool_mid(z or {})
    if mid is None or mid <= 0:
        return False
    tol = float(c.get("pool_dedup_pct", 0.25)) / 100.0
    ttl = float(c.get("pool_dedup_hours", 24)) * 3600.0
    now = time.time()
    for f in fills or []:
        if f.get("side") != side_name:
            continue
        try:
            if now - float(f.get("ts", 0)) >= ttl:   # caducado: no bloquea
                continue
            if abs(float(f["mid"]) - mid) / mid <= tol:
                return True
        except Exception:
            continue
    return False


def note_pool_fill(fills: list[dict], sig: dict, c: dict) -> list[dict]:
    mid = _pool_mid(sig.get("zone") or {})
    if mid is None or mid <= 0:
        return list(fills or [])
    ttl = float(c.get("pool_dedup_hours", 24)) * 3600.0
    now = time.time()
    out = [f for f in (fills or []) if now - float(f.get("ts", 0)) < ttl]
    tol = float(c.get("pool_dedup_pct", 0.25)) / 100.0
    if not any(f.get("side") == sig["side_name"] and
               abs(float(f.get("mid", 0)) - mid) / mid <= tol for f in out):
        out.append({"side": sig["side_name"], "mid": round(mid, 2), "ts": now,
                    "level": sig.get("level")})
    return out[-40:]


def _cost_r(notional: float, risk_usd: float, c: dict) -> float:
    """Coste de ida y vuelta medido en unidades de riesgo (1R = riesgo por operación)."""
    if risk_usd <= 0:
        return 99.0
    fric = (float(c["fee_pct"]) * 2 + float(c["slippage_pct"]) * 2) / 100.0
    return round(notional * fric / risk_usd, 3)


def snapshot(c: dict) -> tuple[dict, list[list]]:
    ks = liqmap.klines(c["symbol"], "5m", 500)
    snap = liqmap.snapshot(c["symbol"], "5m", "5m", limit=500,
                           bucket_pct=float(c["bucket_pct"]),
                           min_score=float(c["min_zone_score"]),
                           min_len=int(c["min_len"]), window=3)
    return snap, ks


def nearest_zones(snap: dict) -> tuple[dict | None, dict | None]:
    long_z = (snap.get("pools", {}).get("long_100") or [None])[0]
    short_z = (snap.get("pools", {}).get("short_100") or [None])[0]
    return long_z, short_z


def _all_zones(side: int, snap: dict) -> list[dict]:
    key = f"{'long' if side == 1 else 'short'}_100"
    return list((snap.get("all_pools") or {}).get(key) or
                (snap.get("pools") or {}).get(key) or [])


def price_range(ks: list[list], c: dict) -> dict | None:
    """Rango operativo de las últimas velas cerradas: suelo y techo del movimiento."""
    n = max(10, int(c.get("range_lookback", 96)))
    rows = ks[-n - 1:-1] if len(ks) > n else ks[:-1]
    if len(rows) < 10:
        return None
    highs = [float(k[2]) for k in rows]
    lows = [float(k[3]) for k in rows]
    low, high = min(lows), max(highs)
    if high <= low:
        return None
    mid = (high + low) / 2
    width = (high - low) / mid * 100
    return {"low": round(low, 2), "high": round(high, 2), "mid": round(mid, 2),
            "width_pct": round(width, 3), "lookback": len(rows), "tf": "5m"}


def max_zones(side: int, snap: dict, c: dict, rng: dict | None = None) -> list[tuple[dict, float, float]]:
    """Zonas 100x ordenadas por peso; si hay rango, LONG en la mitad baja y SHORT en la alta."""
    price = float(snap.get("price") or 0)
    max_dist = float(c["max_distance_pct"]) / 100
    out = []
    for z in _all_zones(side, snap):
        if int(z.get("buckets", 0)) < int(c["min_zone_buckets"]):
            continue
        if float(z.get("score", 0)) < float(c["min_zone_score"]):
            continue
        if int(z.get("tiers", 1)) < int(c["min_zone_tiers"]):
            continue
        if side == 1:
            level = float(z["to"])
            dist = (price - level) / price if level < price else -1
        else:
            level = float(z["from"])
            dist = (level - price) / price if level > price else -1
        if dist < 0 or dist > max_dist:
            continue
        if rng:
            if not (float(rng["low"]) <= level <= float(rng["high"])):
                continue
        weight = float(z.get("score", 0)) * max(1, int(z.get("buckets", 1)))
        out.append((weight, z, level, dist))
    out.sort(key=lambda x: x[0], reverse=True)
    return [(z, level, dist) for _, z, level, dist in out]


def max_zone(side: int, snap: dict, c: dict, rng: dict | None = None) -> tuple[dict, float, float] | None:
    zs = max_zones(side, snap, c, rng)
    return zs[0] if zs else None


def limit_setup(side: int, snap: dict, ks: list[list], c: dict, rng: dict | None = None,
                ignore_approach: bool = False) -> dict | None:
    """Deja una orden límite en el nivel 100x más fuerte cuando el precio se acerca."""
    if len(ks) < 3:
        return None
    price = float(ks[-1][4])            # precio actual
    bar = ks[-2]                         # última vela cerrada, para el plan
    candidates = max_zones(side, snap, c, rng)
    if not candidates:
        return None
    approach = float(c.get("limit_approach_pct", 0.6)) / 100
    buffer = float(c["stop_buffer_pct"]) / 100
    max_stop = float(c["max_stop_pct"]) / 100
    min_stop = float(c["min_stop_pct"]) / 100
    for z, level, dist in candidates:
        if not ignore_approach and dist > approach:
            continue
        if side == 1:
            entry = level
            stop = float(z["from"]) * (1 - buffer)
            if (entry - stop) / entry > max_stop:
                continue
            if (entry - stop) / entry < min_stop:
                stop = entry * (1 - min_stop)
        else:
            entry = level
            stop = float(z["to"]) * (1 + buffer)
            if (stop - entry) / entry > max_stop:
                continue
            if (stop - entry) / entry < min_stop:
                stop = entry * (1 + min_stop)
        risk = abs(entry - stop)
        target, tz, rr = _target(side, snap, entry, risk, c)
        if target is None or rr < float(c["min_rr"]):
            continue
        risk_usd = min(float(c["equity"]) * float(c["risk_per_trade_pct"]) / 100,
                       float(c["max_notional_per_side"]) * risk / entry)
        qty = risk_usd / risk
        notional = qty * entry
        if notional > float(c["max_notional_per_side"]):
            notional = float(c["max_notional_per_side"])
            qty = notional / entry
        cost_r = _cost_r(notional, risk_usd, c)
        if cost_r > float(c.get("max_cost_r", 1.0)):
            continue
        return {
            "side": side, "side_name": "LONG" if side == 1 else "SHORT",
            "order_type": "limit", "bar_ts": int(bar[0]), "entry": round(entry, 2),
            "stop": round(stop, 2), "target": round(target, 2),
            "risk": round(risk, 2), "risk_usd": round(risk_usd, 2),
            "qty": round(qty, 4), "notional": round(notional, 2),
            "rr": round(rr, 2), "cost_r": cost_r, "level": round(level, 2),
            "distance_pct": round(dist * 100, 3),
            "zone": _zone_view(z), "target_zone": _zone_view(tz) if tz else None,
            "range": rng,
            "bar": {"o": float(bar[1]), "h": float(bar[2]), "l": float(bar[3]), "c": float(bar[4])},
        }
    return None



def _target_pools(side: int, snap: dict, c: dict) -> list[dict]:
    """Pools del lado opuesto por tier: niveles bajos = estructura (doc §5)."""
    prefix = "short" if side == 1 else "long"
    tiers = [int(t) for t in (c.get("target_tiers") or [100])]
    pools: list[dict] = []
    for t in tiers:
        for z in list((snap.get("all_pools") or {}).get(f"{prefix}_{t}") or []):
            zz = dict(z)
            zz["tier"] = t
            pools.append(zz)
    if not pools:                       # snapshots mínimos o sin all_pools
        for z in list((snap.get("pools") or {}).get(f"{prefix}_100") or []):
            zz = dict(z)
            zz["tier"] = 100
            pools.append(zz)
    seen, out = set(), []
    for z in pools:
        key = (round(float(z["from"]), 2), round(float(z["to"]), 2))
        if key in seen:
            continue
        seen.add(key)
        out.append(z)
    return out


def _target(side: int, snap: dict, entry: float, risk: float, c: dict
            ) -> tuple[float | None, dict | None, float]:
    """Clúster denso del lado opuesto más cercano que cumpla min_rr.

    Sin clúster válido no hay objetivo sintético: la señal se descarta. Un TP
    inventado a 1,2R no es liquidez, es una distancia arbitraria.
    """
    max_d = float(c["target_max_distance_pct"]) / 100.0
    min_rr = float(c["min_rr"])
    min_b = int(c.get("min_target_buckets", 2))
    cands: list[tuple[float, float, dict]] = []
    for z in _target_pools(side, snap, c):
        if int(z.get("buckets", 0)) < min_b:
            continue
        try:
            zf, zt = float(z["from"]), float(z["to"])
        except Exception:
            continue
        if side == 1:
            if zf <= entry or (zt - entry) / entry > max_d:
                continue
            rr = (zt - entry) / risk
            dist = zf - entry
            tgt = zt
        else:
            if zt >= entry or (entry - zf) / entry > max_d:
                continue
            rr = (entry - zf) / risk
            dist = entry - zt
            tgt = zf
        if rr >= min_rr:
            cands.append((dist, rr, dict(z, _tgt=tgt)))
    if not cands:
        return None, None, 0.0
    cands.sort(key=lambda x: x[0])
    dist, rr, z = cands[0]
    return float(z["_tgt"]), z, rr


def detect(side: int, snap: dict, ks: list[list], c: dict) -> dict | None:
    """Busca barrido + rechazo de la zona 100x en la última vela cerrada."""
    if len(ks) < 3:
        return None
    bar = ks[-2]                      # última vela cerrada
    entry = float(bar[4])
    o, h, l, close = float(bar[1]), float(bar[2]), float(bar[3]), float(bar[4])
    zones = (snap.get("pools", {}).get(f"{'long' if side == 1 else 'short'}_100") or [])
    max_dist = float(c["max_distance_pct"]) / 100
    max_stop = float(c["max_stop_pct"]) / 100
    min_stop = float(c["min_stop_pct"]) / 100
    buffer = float(c["stop_buffer_pct"]) / 100
    min_sweep = float(c.get("min_sweep_pct", 0.02)) / 100

    for z in zones:
        if int(z.get("buckets", 0)) < int(c["min_zone_buckets"]):
            continue
        if float(z.get("score", 0)) < float(c["min_zone_score"]):
            continue
        if int(z.get("tiers", 1)) < int(c["min_zone_tiers"]):
            continue

        if side == 1:
            level = float(z["to"])
            if not (level < entry and (entry - level) / entry <= max_dist):
                continue
            if not (l <= level and close > level and close > o):
                continue
            if level - l < min_sweep * entry:
                continue
            stop = min(l, level) * (1 - buffer)
            # No aceptar un stop más ancho que max_stop.
            if (entry - stop) / entry > max_stop:
                continue
            # Si el stop queda demasiado fino, se separa al mínimo.
            if (entry - stop) / entry < min_stop:
                stop = entry * (1 - min_stop)
        else:
            level = float(z["from"])
            if not (level > entry and (level - entry) / entry <= max_dist):
                continue
            if not (h >= level and close < level and close < o):
                continue
            if h - level < min_sweep * entry:
                continue
            stop = max(h, level) * (1 + buffer)
            if (stop - entry) / entry > max_stop:
                continue
            if (stop - entry) / entry < min_stop:
                stop = entry * (1 + min_stop)

        risk = abs(entry - stop)
        if risk <= 0:
            continue
        target, tz, rr = _target(side, snap, entry, risk, c)
        if target is None or rr < float(c["min_rr"]):
            continue
        risk_usd = min(float(c["equity"]) * float(c["risk_per_trade_pct"]) / 100,
                       float(c["max_notional_per_side"]) * risk / entry)
        qty = risk_usd / risk
        notional = qty * entry
        if notional > float(c["max_notional_per_side"]):
            notional = float(c["max_notional_per_side"])
            qty = notional / entry
        cost_r = _cost_r(notional, risk_usd, c)
        if cost_r > float(c.get("max_cost_r", 1.0)):
            continue
        return {
            "side": side, "side_name": "LONG" if side == 1 else "SHORT",
            "bar_ts": int(bar[0]), "entry": round(entry, 2),
            "stop": round(stop, 2), "target": round(target, 2),
            "risk": round(risk, 2), "risk_usd": round(risk_usd, 2),
            "qty": round(qty, 4), "notional": round(notional, 2),
            "rr": round(rr, 2), "cost_r": cost_r, "level": round(level, 2),
            "zone": _zone_view(z), "target_zone": _zone_view(tz) if tz else None,
            "bar": {"o": o, "h": h, "l": l, "c": close},
        }
    return None


def _exit_price(side: int, raw: float, c: dict) -> float:
    slip = float(c["slippage_pct"]) / 100
    return raw * (1 - slip) if side == 1 else raw * (1 + slip)


def _entry_price(side: int, raw: float, c: dict) -> float:
    slip = float(c["slippage_pct"]) / 100
    return raw * (1 + slip) if side == 1 else raw * (1 - slip)


def _fee(qty: float, px: float, c: dict) -> float:
    return qty * px * float(c["fee_pct"]) / 100


def _close(st: dict, side_name: str, raw_exit: float, reason: str, c: dict) -> None:
    p = st["positions"].get(side_name)
    if not p:
        return
    px = _exit_price(int(p["side"]), raw_exit, c)
    qty = float(p["qty"])
    pnl = (px - float(p["entry"])) * qty * int(p["side"])
    pnl -= _fee(qty, float(p["entry"]), c) + _fee(qty, px, c)
    st["equity"] = float(st["equity"]) + pnl
    st["realized_today"] = float(st["realized_today"]) + pnl
    st["trades_today"] = int(st["trades_today"]) + 1
    trade = {**p, "exit": round(px, 2), "pnl": round(pnl, 2),
             "reason": reason, "exit_ts": int(time.time() * 1000)}
    st["trades"].append(trade)
    st["cooldowns"][side_name] = int(time.time() * 1000) + int(c["cooldown_minutes"]) * 60_000
    del st["positions"][side_name]
    log(f"CIERRE {side_name} {reason} {p['entry']} -> {px:.2f} pnl={pnl:+.2f} equity={st['equity']:.2f}")


def update_positions(st: dict, ks: list[list], c: dict) -> None:
    if not st["positions"] or len(ks) < 2:
        return
    cur = ks[-1]  # vela actual: sirve para comprobar stops/objetivos intrabar
    h, l = float(cur[2]), float(cur[3])
    for name in ("LONG", "SHORT"):
        p = st["positions"].get(name)
        if not p:
            continue
        side = int(p["side"])
        entry, stop, target = float(p["entry"]), float(p["stop"]), float(p["target"])
        qty = float(p["qty"])
        # Stop primero: si la vela toca ambos, se asume lo peor.
        if (side == 1 and l <= stop) or (side == -1 and h >= stop):
            _close(st, name, stop, "stop", c)
            continue
        if not p.get("partial") and (
                (side == 1 and h >= entry + float(p["risk"]) * float(c["partial_at_r"])) or
                (side == -1 and l <= entry - float(p["risk"]) * float(c["partial_at_r"]))):
            part_qty = qty * float(c["partial_pct"]) / 100
            if part_qty > 0:
                p["qty"] = qty - part_qty
                p["partial"] = True
                p["partial_qty"] = part_qty
                p["partial_px"] = entry
                p["stop"] = entry
                log(f"PARCIAL {name} {part_qty:.4f} a {entry:.2f}; stop BE")
        if (side == 1 and h >= target) or (side == -1 and l <= target):
            _close(st, name, target, "target", c)


def can_open(st: dict, sig: dict, c: dict) -> tuple[bool, str]:
    _roll_day(st)
    if len(st["positions"]) >= int(c["max_positions"]):
        return False, "max_positions"
    if sig["side_name"] in st["positions"]:
        return False, "lado_ocupado"
    until = int(st["cooldowns"].get(sig["side_name"], 0))
    if int(time.time() * 1000) < until:
        return False, "cooldown"
    if pool_seen(st.get("pool_fills") or [], sig["side_name"], sig.get("zone") or {}, c):
        return False, "pool_usado"
    if int(st["trades_today"]) >= int(c["max_trades_day"]):
        return False, "max_trades_day"
    loss_limit = float(c["equity"]) * float(c["daily_loss_pct"]) / 100
    if float(st["realized_today"]) <= -loss_limit:
        return False, "daily_loss"
    used = sum(float(p["risk_usd"]) for p in st["positions"].values())
    cap = float(c["equity"]) * float(c["max_combined_risk_pct"]) / 100
    if used + float(sig["risk_usd"]) > cap + 1e-9:
        return False, "combined_risk"
    return True, "ok"


def open_signal(st: dict, sig: dict, c: dict) -> None:
    ok, why = can_open(st, sig, c)
    if not ok:
        log(f"SKIP {sig['side_name']} {why}")
        return
    entry = _entry_price(int(sig["side"]), float(sig["entry"]), c)
    p = {**sig, "entry": round(entry, 2), "opened_ts": int(time.time() * 1000),
         "partial": False, "status": "open"}
    st["positions"][sig["side_name"]] = p
    st["pool_fills"] = note_pool_fill(st.get("pool_fills") or [], sig, c)
    log(f"ABRE {sig['side_name']} {entry:.2f} stop={sig['stop']} target={sig['target']} "
        f"qty={sig['qty']} risk={sig['risk_usd']} rr={sig['rr']} cost_r={sig.get('cost_r')}")


def setups(snap: dict, ks: list[list], c: dict, ignore_approach: bool = False) -> list[dict]:
    """Genera LONG abajo y SHORT arriba dentro del rango; el SHORT nunca queda debajo del LONG."""
    rng = price_range(ks, c)
    snap["range"] = rng
    if not rng:
        return []
    if float(rng["width_pct"]) < float(c.get("min_range_pct", 0.4)):
        return []
    long_s = limit_setup(1, snap, ks, c, rng, ignore_approach)
    short_s = limit_setup(-1, snap, ks, c, rng, ignore_approach)
    # Asimetría: no operar contra la tendencia de 1 h (doc §4). En "shadow"
    # se marca pero no se bloquea; en "enforce" se descarta el lado.
    rc = regime(c)
    rmode = str((c.get("regime") or {}).get("mode", "enforce"))
    snap["regime"] = rc
    kept = []
    for s in (long_s, short_s):
        if not s:
            continue
        blocked = vetoed(int(s["side"]), rc)
        s["regime"] = {"bias": rc.get("bias"), "vetoed": blocked,
                       "mode": rmode, "tf": rc.get("tf")}
        if blocked and rmode == "enforce":
            continue
        kept.append(s)
    long_s = next((s for s in kept if int(s["side"]) == 1), None)
    short_s = next((s for s in kept if int(s["side"]) == -1), None)
    gap_pct = float(c.get("min_entry_gap_pct", 0.25))
    long_ref = long_s["entry"] if long_s else None
    if long_ref is None:
        long_zone = max_zone(1, snap, c, rng)
        long_ref = long_zone[1] if long_zone else None
    if short_s and long_ref is not None:
        if float(short_s["entry"]) <= float(long_ref) * (1 + gap_pct / 100):
            short_s = None
    if long_s and short_s:
        if float(short_s["entry"]) <= float(long_s["entry"]) * (1 + gap_pct / 100):
            short_s = None
    return [x for x in (long_s, short_s) if x]


def scan(c: dict) -> tuple[dict, list[dict]]:
    snap, ks = snapshot(c)
    return snap, setups(snap, ks, c)


def print_scan(c: dict) -> None:
    snap, sigs = scan(c)
    long_z, short_z = nearest_zones(snap)
    print(f"BOT57 · {c['symbol']} · {snap['price']:.2f} · 5m · zonas 100x")
    rc = snap.get("regime") or {}
    if rc.get("enabled"):
        bias = {1: "ALCISTA (solo largos)", -1: "BAJISTA (solo cortos)",
                0: "NEUTRO (ambos lados)"}.get(int(rc.get("bias") or 0), "?")
        print(f"TENDENCIA {rc.get('tf')} EMA{rc.get('ema')}: {bias} · precio "
              f"{rc.get('price')} vs EMA {rc.get('ema_last')} · pendiente "
              f"{rc.get('slope_pct')}% · modo {(c.get('regime') or {}).get('mode')}")
    rng = snap.get("range") or {}
    if rng:
        print(f"RANGO {rng.get('lookback')} velas: {rng.get('low')} – {rng.get('high')} "
              f"({rng.get('width_pct')}%) · LONG < SHORT")
    print("LONG  debajo:", _zone_view(long_z) if long_z else "—")
    print("SHORT encima:", _zone_view(short_z) if short_z else "—")
    if not sigs:
        print("sin límite: precio fuera de la aproximación o zona sin R:R suficiente")
    for s in sigs:
        print(json.dumps(s, ensure_ascii=False, indent=1))


def paper_once(c: dict) -> dict:
    st = load()
    _roll_day(st)
    snap, ks = snapshot(c)
    update_positions(st, ks, c)       # primera: stops/objetivos
    bar_ts = int(ks[-2][0])
    if bar_ts != int(st.get("last_bar", 0)):
        for side in (1, -1):
            s = detect(side, snap, ks, c)
            if s:
                open_signal(st, s, c)
        st["last_bar"] = bar_ts
    st["marks"] = {"price": round(float(snap["price"]), 2), "ts": int(time.time() * 1000)}
    save(st)
    return st


def status(c: dict) -> None:
    st = load()
    eq = float(st["equity"])
    print(f"BOT57 PAPER · {c['symbol']} · equity {eq:.2f} · hoy {st['realized_today']:+.2f} · "
          f"trades hoy {st['trades_today']}")
    if not st["positions"]:
        print("sin posiciones")
    for name, p in st["positions"].items():
        print(f"{name}: entry {p['entry']} stop {p['stop']} target {p['target']} "
              f"qty {p['qty']} risk {p['risk_usd']} rr {p['rr']}")
    print(f"trades cerrados: {len(st['trades'])}")


def selftest(c: dict) -> int:
    base = 100.0
    snap = {"price": base,
            "pools": {
                "long_100": [{"from": 98.4, "to": 99.6, "buckets": 4, "score": 12, "tiers": 2}],
                "short_100": [{"from": 100.4, "to": 102.0, "buckets": 4, "score": 12, "tiers": 2}],
            }}
    # Barra larga: mecha bajo 99.6 y cierre de vuelta arriba.
    long_bar = [0, 99.9, 100.2, 99.45, 100.1, 0, 0, 0]
    # Barra corta: mecha sobre 100.4 y cierre de vuelta abajo.
    short_bar = [0, 100.1, 100.6, 99.9, 100.0, 0, 0, 0]
    lg = detect(1, snap, [long_bar, long_bar, long_bar], c)
    sh = detect(-1, snap, [short_bar, short_bar, short_bar], c)
    ok = bool(lg) and bool(sh)
    ok = ok and float(lg["rr"]) >= float(c["min_rr"]) and float(sh["rr"]) >= float(c["min_rr"])

    # El objetivo puede venir de un tier más bajo cuando el 100x no llega a min_rr.
    c2 = {**c, "target_tiers": [100, 50, 25], "target_max_distance_pct": 5.0}
    snap2 = {"price": base, "pools": {}, "all_pools": {
        "short_100": [{"from": 100.2, "to": 100.4, "buckets": 4, "score": 12, "tiers": 2}],
        "short_50": [{"from": 101.6, "to": 101.8, "buckets": 6, "score": 12, "tiers": 3}],
        "short_25": [{"from": 103.0, "to": 103.2, "buckets": 6, "score": 12, "tiers": 2}]}}
    tgt, tz, rr = _target(1, snap2, 100.0, 0.5, c2)
    ok = ok and tgt is not None and abs(float(tgt) - 101.8) < 1e-9 and abs(rr - 3.6) < 1e-6
    ok = ok and int((tz or {}).get("tier", 0)) == 50

    # Sin clúster denso no hay objetivo inventado.
    t2, z2, r2 = _target(1, {"price": base, "pools": {}, "all_pools": {}}, 100.0, 0.5, c2)
    ok = ok and t2 is None and z2 is None and r2 == 0.0

    # Asimetría: sesgo alcista veta cortos, bajista veta largos, neutro no veta.
    ok = ok and vetoed(-1, {"enabled": True, "bias": 1})
    ok = ok and not vetoed(1, {"enabled": True, "bias": 1})
    ok = ok and vetoed(1, {"enabled": True, "bias": -1})
    ok = ok and not vetoed(1, {"enabled": True, "bias": 0})

    # Un pool no se opera dos veces.
    z = {"from": 99.0, "to": 99.6}
    fills = note_pool_fill([], {"side_name": "LONG", "zone": z, "level": 99.6}, c)
    ok = ok and pool_seen(fills, "LONG", z, c)
    ok = ok and not pool_seen(fills, "SHORT", z, c)
    ok = ok and not pool_seen(fills, "LONG", {"from": 90.0, "to": 90.6}, c)
    # Un fill más viejo que la ventana ya no bloquea el pool.
    viejo = [{"side": "LONG", "mid": 99.3, "ts": time.time() - 25 * 3600}]
    ok = ok and not pool_seen(viejo, "LONG", z, c)

    print("selftest", "ok" if ok else "FAIL")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--paper", action="store_true")
    ap.add_argument("--loop", type=int, default=0)
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    c = cfg()
    if args.selftest:
        return selftest(c)
    if args.status:
        status(c)
        return 0
    if args.scan:
        print_scan(c)
        return 0
    if args.once:
        st = paper_once(c)
        status(c)
        return 0
    if args.paper or args.loop:
        while True:
            try:
                st = paper_once(c)
                print(f"{dt.datetime.now(dt.timezone.utc):%H:%M:%S} paper eq={st['equity']:.2f} "
                      f"pos={len(st['positions'])}")
            except Exception as exc:  # noqa: BLE001
                log(f"loop error: {exc}")
            if args.once:
                break
            time.sleep(max(int(args.loop or c["loop_seconds"]), 15))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
