#!/usr/bin/env python3
"""
Nifty 50 scanner: live signals for all 50 stocks + Nifty option ideas.

Needs live_signals.py in the same folder.
Setup (once):  pip install yfinance pandas numpy

  python nifty50_scanner.py                       # stocks (daily) + Nifty options (15m)
  python nifty50_scanner.py --stocks-only
  python nifty50_scanner.py --options-only --premium 120   # your current option premium
  python nifty50_scanner.py --loop 15 --telegram-token XXX --telegram-chat 123
  python nifty50_scanner.py --demo                # offline test with fake data

STOCKS: for each of the 50 stocks, four rule-based strategies are checked on the latest
bar. Triggered rules show a reference entry, ATR stop-loss and target. Shorting cash
stocks is intraday-only in India: treat SELL as "exit / avoid" unless you trade intraday.

OPTIONS: Nifty has no free live option-chain feed here, so ideas come from the Nifty
INDEX signal: BUY -> buy ATM call (CE), SELL -> buy ATM put (PE). Stop/target are on the
Nifty level. If you pass --premium (the option's current price from your broker), premium
stop/target are estimated with a rough delta of 0.5, ignoring time decay and IV changes,
so treat them as approximations and use your broker's live premium instead.

Educational tool. Not investment advice. Most F&O traders lose money.
"""
import argparse
import csv
import math
import time
import urllib.request

import numpy as np
import pandas as pd

from live_signals import STRATEGIES, atr, demo_data, fetch, levels, telegram

OFFICIAL_CSV = "https://www.niftyindices.com/IndexConstituent/ind_nifty50list.csv"
# Fallback only. The index changes twice a year, so the official list is tried first.
FALLBACK = """ADANIENT ADANIPORTS APOLLOHOSP ASIANPAINT AXISBANK BAJAJ-AUTO BAJFINANCE BAJAJFINSV
BEL BHARTIARTL CIPLA COALINDIA DRREDDY EICHERMOT ETERNAL GRASIM HCLTECH HDFCBANK HDFCLIFE
HINDALCO HINDUNILVR ICICIBANK INDIGO INFY ITC JIOFIN JSWSTEEL KOTAKBANK LT M&M MARUTI
MAXHEALTH NESTLEIND NTPC ONGC POWERGRID RELIANCE SBILIFE SBIN SHRIRAMFIN SUNPHARMA
TATACONSUM TATAMOTORS TATASTEEL TCS TECHM TITAN TRENT ULTRACEMCO BSE""".split()


def constituents(args):
    if args.symbols:
        return [s.strip().upper() for s in args.symbols.split(",")], "your --symbols list"
    if not args.demo:
        try:
            req = urllib.request.Request(OFFICIAL_CSV, headers={"User-Agent": "Mozilla/5.0"})
            syms = [s.strip() for s in pd.read_csv(urllib.request.urlopen(req, timeout=15))["Symbol"]]
            if len(syms) == 50:
                return syms, "official NSE Indices list"
        except Exception:
            pass
    return FALLBACK, "built-in fallback list (may be out of date; check niftyindices.com)"


def fetch_many(symbols, period, interval):
    import yfinance as yf
    raw = yf.download([s + ".NS" for s in symbols], period=period, interval=interval,
                      auto_adjust=False, progress=False, group_by="ticker", threads=True)
    out = {}
    for s in symbols:
        try:
            d = raw[s + ".NS"][["Open", "High", "Low", "Close"]].dropna()
        except KeyError:
            continue
        if len(d) >= 60:
            out[s] = d
    return out


def demo_many(symbols):
    out = {}
    for i, s in enumerate(symbols):
        rng = np.random.default_rng(100 + i)
        n = 260
        c = (500 + 40 * i) * np.exp(np.cumsum(rng.normal(0.0004, 0.014, n)))
        o = np.r_[c[0], c[:-1]] * (1 + rng.normal(0, 0.003, n))
        h = np.maximum(o, c) * (1 + rng.uniform(0, 0.006, n))
        l = np.minimum(o, c) * (1 - rng.uniform(0, 0.006, n))
        idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=n)
        out[s] = pd.DataFrame({"Open": o, "High": h, "Low": l, "Close": c}, index=idx)
    return out


def evaluate(df, args):
    px = float(df["Close"].iloc[-1])
    a = float(atr(df, 14).iloc[-1])
    rows = []
    for name, fn in STRATEGIES:
        sig, bias, detail = fn(df)
        side = 1 if sig == "BUY" else -1 if sig == "SELL" else bias
        r = {"strategy": name, "signal": sig or "", "side": side, "px": px, "detail": detail,
             "stop": None, "target": None, "qty": 0}
        if side and math.isfinite(a) and a > 0:
            stop, target = levels(side, px, a, args.atr_mult, args.rr)
            risk = abs(px - stop)
            r.update(stop=stop, target=target,
                     qty=max(min(math.floor(args.capital * args.risk / 100 / risk),
                                 math.floor(args.capital / px)), 0))
        rows.append(r)
    return rows


def scan_stocks(args, alerts):
    symbols, source = constituents(args)
    print(f"\nNIFTY 50 STOCKS - universe: {source}")
    data = demo_many(symbols) if args.demo else fetch_many(symbols, args.period, args.interval)
    missing = [s for s in symbols if s not in data]
    if missing:
        print(f"No usable data for: {', '.join(missing)} (skipped; check symbols)")
    fresh, allrows = [], []
    for s, df in data.items():
        for r in evaluate(df, args):
            r["symbol"], r["bar"] = s, str(df.index[-1])
            allrows.append(r)
            if r["signal"] and r["stop"] is not None:
                fresh.append(r)
    print(f"Scanned {len(data)} stocks | last bar {next(iter(data.values())).index[-1] if data else '-'}")
    print(f"Stop {args.atr_mult} x ATR | target {args.rr}R | risk {args.risk}% of Rs {args.capital:,.0f}\n")
    if not fresh:
        print("No strategy triggered a fresh signal on the latest bar.")
    else:
        print(f"{'SYMBOL':<11}{'STRATEGY':<20}{'SIDE':<6}{'REF':>10}{'STOP':>10}{'TARGET':>10}{'QTY':>6}")
        for r in sorted(fresh, key=lambda x: (x["symbol"], x["strategy"])):
            print(f"{r['symbol']:<11}{r['strategy']:<20}{r['signal']:<6}{r['px']:>10,.2f}"
                  f"{r['stop']:>10,.2f}{r['target']:>10,.2f}{r['qty']:>6}")
            alerts.append(f"{r['symbol']} {r['strategy']}: {r['signal']} ref {r['px']:.2f} "
                          f"SL {r['stop']:.2f} TGT {r['target']:.2f}")
        by = {}
        for r in fresh:
            by.setdefault((r["symbol"], r["signal"]), []).append(r["strategy"])
        agree = [(k, v) for k, v in by.items() if len(v) >= 2]
        if agree:
            print("\nMore than one strategy triggered together:")
            for (s, side), v in agree:
                print(f"  {s} {side}: {', '.join(v)}")
    with open(args.csv, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["symbol", "strategy", "signal_on_last_bar", "lean", "ref_price", "stop", "target", "qty", "bar"])
        for r in allrows:
            if r["side"]:
                w.writerow([r["symbol"], r["strategy"], r["signal"], "BUY" if r["side"] > 0 else "SELL",
                            round(r["px"], 2), round(r["stop"], 2) if r["stop"] else "",
                            round(r["target"], 2) if r["target"] else "", r["qty"], r["bar"]])
    print(f"\nFull table (including 'if entered now' leans) saved to {args.csv}")
    print("SELL on a cash stock = exit/avoid, or intraday short only. Levels use the last close.")


def scan_options(args, alerts):
    df = demo_data() if args.demo else fetch(args.index, args.opt_period, args.opt_interval)
    rows = evaluate(df, args)
    spot = rows[0]["px"]
    strike = round(spot / args.strike_step) * args.strike_step
    print(f"\nNIFTY OPTIONS - {args.index} {args.opt_interval} candles | last bar {df.index[-1]}")
    print(f"Spot {spot:,.2f} | ATM strike {strike:,.0f} | lot size {args.lot_size}"
          + (f" | expiry {args.expiry}" if args.expiry else " | pick the expiry yourself"))
    print(f"Stop {args.atr_mult} x ATR | target {args.rr}R on the Nifty level\n")
    shown = False
    for r in rows:
        if not r["side"] or r["stop"] is None:
            continue
        shown = True
        opt = f"BUY {strike:,.0f} {'CE' if r['side'] > 0 else 'PE'}"
        tag = "TRIGGERED" if r["signal"] else "lean only, no fresh trigger"
        print(f"{r['strategy']}: {opt}  [{tag}]")
        print(f"  Nifty ref {spot:,.2f} | stop {r['stop']:,.2f} | target {r['target']:,.2f}")
        if args.premium:
            d = 0.5
            ps = max(args.premium - d * abs(spot - r["stop"]), 0.05)
            pt = args.premium + d * abs(r["target"] - spot)
            print(f"  Est. premium: entry {args.premium:,.2f} | stop ~{ps:,.2f} | target ~{pt:,.2f} "
                  f"| max loss/lot ~Rs {(args.premium - ps) * args.lot_size:,.0f}")
            if ps <= 0.05:
                print("  Warning: this stop is wider than the premium, so the option could lose almost all "
                      "its value before the index stop is hit. Consider a smaller --atr-mult or a premium-based stop.")
        if r["signal"]:
            alerts.append(f"NIFTY {opt} ({r['strategy']}): ref {spot:.0f} SL {r['stop']:.0f} TGT {r['target']:.0f}")
    if not shown:
        print("No directional lean from any strategy right now.")
    print("\nPremium levels are rough (delta 0.5, no theta/IV). Buying options loses value as expiry nears, "
          "and the stop on the index may not match your option's actual loss.")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--stocks-only", action="store_true")
    p.add_argument("--options-only", action="store_true")
    p.add_argument("--symbols", help="comma list of NSE symbols to override the Nifty 50 list")
    p.add_argument("--interval", default="1d")
    p.add_argument("--period", default="1y")
    p.add_argument("--index", default="^NSEI")
    p.add_argument("--opt-interval", default="15m")
    p.add_argument("--opt-period", default="30d")
    p.add_argument("--premium", type=float, help="current option premium from your broker")
    p.add_argument("--expiry", help="expiry label to display, e.g. 2026-12-22")
    p.add_argument("--lot-size", type=int, default=65, help="check NSE for the current Nifty lot size")
    p.add_argument("--strike-step", type=int, default=50)
    p.add_argument("--capital", type=float, default=100000)
    p.add_argument("--risk", type=float, default=1.0)
    p.add_argument("--atr-mult", type=float, default=2.0)
    p.add_argument("--rr", type=float, default=2.0)
    p.add_argument("--csv", default="nifty50_signals.csv")
    p.add_argument("--loop", type=float, default=0)
    p.add_argument("--telegram-token")
    p.add_argument("--telegram-chat")
    p.add_argument("--demo", action="store_true")
    args = p.parse_args()

    sent = set()
    while True:
        alerts = []
        if not args.options_only:
            scan_stocks(args, alerts)
        if not args.stocks_only:
            scan_options(args, alerts)
        print("\nRule outputs only, not recommendations. Data may be ~15 min delayed and the last candle may be unfinished.")
        if args.telegram_token and args.telegram_chat:
            fresh = [a for a in alerts if a not in sent]
            for i in range(0, len(fresh), 15):
                telegram(args.telegram_token, args.telegram_chat, "\n".join(fresh[i:i + 15]))
            sent.update(fresh)
        if not args.loop:
            break
        time.sleep(args.loop * 60)


if __name__ == "__main__":
    main()
