#!/usr/bin/env python3
"""Scans Nifty 50 stocks + Nifty options and writes data/signals.json for the dashboard."""
import json
import os
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pandas as pd

from live_signals import demo_data, fetch
from nifty50_scanner import constituents, demo_many, evaluate, fetch_many

IST = ZoneInfo("Asia/Kolkata")
OUT = "data/signals.json"
E = os.environ.get
DEMO = E("SCAN_DEMO") == "1"
cfg = SimpleNamespace(
    interval=E("INTERVAL", "15m"), period=E("PERIOD", "5d"),
    atr_mult=float(E("ATR_MULT", "2")), rr=float(E("RR", "2")),
    capital=float(E("CAPITAL", "100000")), risk=float(E("RISK", "1")),
    lot=int(E("LOT_SIZE", "65")), step=int(E("STRIKE_STEP", "50")),
    index=E("INDEX", "^NSEI"), symbols=E("SYMBOLS"), demo=DEMO)


def mins(iv):
    return int(iv[:-1]) if iv.endswith("m") else 60 * int(iv[:-1]) if iv.endswith("h") else None


def complete(df, m):
    """Drop the last candle if it is still forming."""
    if m and df.index.tz is not None and pd.Timestamp.now(tz=df.index.tz) < df.index[-1] + pd.Timedelta(minutes=m):
        return df.iloc[:-1]
    return df


def r2(x):
    return None if x is None else round(float(x), 2)


def main():
    now = datetime.now(IST)
    m = mins(cfg.interval)
    symbols, source = constituents(cfg)
    data = demo_many(symbols) if DEMO else fetch_many(symbols, cfg.period, cfg.interval)
    stocks, entries = [], []
    for s, df in data.items():
        df = complete(df, m)
        if len(df) < 60:
            continue
        rows = evaluate(df, cfg)
        best = None
        for d in (1, -1):
            fresh = [r for r in rows if r["signal"] and r["side"] == d]
            agree = sum(1 for r in rows if r["side"] == d)
            score = 2 * len(fresh) + agree
            if (fresh or agree >= 3) and (best is None or score > best[0]):
                best = (score, d, fresh, agree)
        for r in rows:
            if r["signal"] and r["stop"] is not None:
                entries.append({"t": now.strftime("%H:%M"), "symbol": s, "side": r["signal"],
                                "strategy": r["strategy"], "ref": r2(r["px"]), "stop": r2(r["stop"]),
                                "target": r2(r["target"]), "bar": str(df.index[-1])})
        if best:
            score, d, fresh, agree = best
            lv = next((r for r in rows if r["side"] == d and r["stop"] is not None), None)
            if lv:
                stocks.append({"symbol": s, "side": "BUY" if d > 0 else "SELL", "ltp": r2(lv["px"]),
                               "stop": r2(lv["stop"]), "target": r2(lv["target"]), "qty": lv["qty"],
                               "risk_pct": round(abs(lv["px"] - lv["stop"]) / lv["px"] * 100, 2),
                               "fresh": [r["strategy"] for r in fresh], "agree": agree, "score": score,
                               "bar": str(df.index[-1])})
    stocks.sort(key=lambda x: (-x["score"], x["symbol"]))

    options = None
    try:
        idx = complete(demo_data() if DEMO else fetch(cfg.index, cfg.period, cfg.interval), m)
        rows = evaluate(idx, cfg)
        spot = rows[0]["px"]
        strike = round(spot / cfg.step) * cfg.step
        options = {"index": cfg.index, "spot": r2(spot), "strike": strike, "lot": cfg.lot, "bar": str(idx.index[-1]),
                   "ideas": [{"strategy": r["strategy"], "type": "CE" if r["side"] > 0 else "PE",
                              "triggered": bool(r["signal"]), "ref": r2(spot), "stop": r2(r["stop"]),
                              "target": r2(r["target"])} for r in rows if r["side"] and r["stop"] is not None]}
    except Exception as e:  # keep stocks even if the index fetch fails
        options = {"error": str(e)[:200]}

    prev = {}
    try:
        with open(OUT) as f:
            prev = json.load(f)
    except Exception:
        pass
    same_day = prev.get("date") == now.strftime("%Y-%m-%d") and not prev.get("demo") and not DEMO
    log = prev.get("log", []) if same_day else []
    seen = {(e["symbol"], e["strategy"], e["side"], e["bar"]) for e in log}
    log += [e for e in entries if (e["symbol"], e["strategy"], e["side"], e["bar"]) not in seen]

    out = {"generated_at": now.isoformat(timespec="seconds"), "date": now.strftime("%Y-%m-%d"), "demo": DEMO,
           "interval": cfg.interval, "universe": source, "scanned": len(data),
           "missing": [s for s in symbols if s not in data],
           "settings": {"atr_mult": cfg.atr_mult, "rr": cfg.rr, "capital": cfg.capital, "risk": cfg.risk},
           "stocks": stocks, "options": options, "log": log[-300:]}
    os.makedirs("data", exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    print(f"Wrote {OUT}: {len(stocks)} stock ideas, {len(entries)} fresh triggers, {len(data)} scanned")


if __name__ == "__main__":
    main()
