#!/usr/bin/env python3
"""
Live strategy signals for Indian markets (NSE/BSE) - no data upload needed.

Fetches recent prices from Yahoo Finance (via yfinance, usually ~15 min delayed),
applies four rule-based strategies and prints, for each one:
signal, reference entry, stop-loss and target.

Setup (once):   pip install yfinance pandas numpy
Examples:
  python live_signals.py                              # Nifty 50, daily candles
  python live_signals.py --symbol ^NSEBANK            # Bank Nifty
  python live_signals.py --symbol RELIANCE.NS --interval 15m --period 30d
  python live_signals.py --loop 15                    # re-check every 15 minutes
  python live_signals.py --telegram-token XXX --telegram-chat 123   # alerts to phone
  python live_signals.py --demo                       # offline test with fake data

Symbols: ^NSEI (Nifty 50), ^NSEBANK (Bank Nifty), ^BSESN (Sensex), TCS.NS, INFY.NS ...
Levels are for the underlying price, not option premiums.
Educational tool. Not investment advice. Past performance does not predict results.
"""
import argparse
import math
import time
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd


# ---------- data ----------
def fetch(symbol, period, interval):
    import yfinance as yf
    df = yf.download(symbol, period=period, interval=interval,
                     auto_adjust=False, progress=False)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df[["Open", "High", "Low", "Close"]].dropna()
    if len(df) < 60:
        raise SystemExit(f"Not enough data returned for {symbol} ({len(df)} bars).")
    return df


def demo_data(n=300):
    rng = np.random.default_rng(7)
    c = 24000 * np.exp(np.cumsum(rng.normal(0.0003, 0.009, n)))
    o = np.r_[c[0], c[:-1]] * (1 + rng.normal(0, 0.002, n))
    h = np.maximum(o, c) * (1 + rng.uniform(0, 0.004, n))
    l = np.minimum(o, c) * (1 - rng.uniform(0, 0.004, n))
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=n)
    return pd.DataFrame({"Open": o, "High": h, "Low": l, "Close": c}, index=idx)


# ---------- indicators ----------
def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def rsi(c, n=14):
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def atr(df, n=14):
    pc = df["Close"].shift()
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - pc).abs(),
                    (df["Low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def supertrend_dir(df, n=10, m=3.0):
    a = atr(df, n).values
    h, l, c = df["High"].values, df["Low"].values, df["Close"].values
    d = np.zeros(len(df), dtype=int)
    fu = fl = None
    cur = 0
    for i in range(n, len(df)):
        hl = (h[i] + l[i]) / 2
        ub, lb = hl + m * a[i], hl - m * a[i]
        if cur == 0:
            fu, fl, cur = ub, lb, 1
            d[i] = cur
            continue
        pfu, pfl = fu, fl
        fu = ub if (ub < pfu or c[i - 1] > pfu) else pfu
        fl = lb if (lb > pfl or c[i - 1] < pfl) else pfl
        cur = 1 if c[i] > pfu else (-1 if c[i] < pfl else cur)
        d[i] = cur
    return d


# ---------- strategies: each returns (signal, bias, detail) ----------
# signal: "BUY" / "SELL" / None (rule triggered on the latest bar)
# bias:   +1 / -1 / 0   (current lean, used to show "if entered now" levels)
def s_ema(df, fast=9, slow=21):
    f, s = ema(df["Close"], fast), ema(df["Close"], slow)
    up = f.iloc[-1] > s.iloc[-1] and f.iloc[-2] <= s.iloc[-2]
    dn = f.iloc[-1] < s.iloc[-1] and f.iloc[-2] >= s.iloc[-2]
    bias = 1 if f.iloc[-1] > s.iloc[-1] else -1
    return ("BUY" if up else "SELL" if dn else None), bias, f"EMA{fast} {f.iloc[-1]:.1f} vs EMA{slow} {s.iloc[-1]:.1f}"


def s_rsi(df, n=14, os_=30, ob=70):
    r = rsi(df["Close"], n).iloc[-1]
    sig = "BUY" if r < os_ else "SELL" if r > ob else None
    return sig, 0, f"RSI({n}) = {r:.1f} (buy < {os_}, sell > {ob})"


def s_bb(df, n=20, k=2.0):
    c = df["Close"]
    m, sd = c.rolling(n).mean(), c.rolling(n).std(ddof=0)
    lo, hi = m.iloc[-1] - k * sd.iloc[-1], m.iloc[-1] + k * sd.iloc[-1]
    px = c.iloc[-1]
    sig = "BUY" if px < lo else "SELL" if px > hi else None
    return sig, 0, f"Bands {lo:.1f} / {m.iloc[-1]:.1f} / {hi:.1f}"


def s_st(df, n=10, m=3.0):
    d = supertrend_dir(df, n, m)
    sig = "BUY" if d[-1] == 1 and d[-2] == -1 else "SELL" if d[-1] == -1 and d[-2] == 1 else None
    return sig, int(d[-1]), f"Supertrend({n},{m}) is {'up' if d[-1] == 1 else 'down'}"


STRATEGIES = [("EMA crossover", s_ema), ("RSI mean reversion", s_rsi),
              ("Bollinger Bands", s_bb), ("Supertrend", s_st)]


# ---------- levels ----------
def levels(side, px, a, k, r):
    stop = px - side * k * a
    target = px + side * r * k * a
    return stop, target


def analyse(df, args):
    px, a = float(df["Close"].iloc[-1]), float(atr(df, 14).iloc[-1])
    rows, alerts = [], []
    for name, fn in STRATEGIES:
        sig, bias, detail = fn(df)
        side = 1 if sig == "BUY" else -1 if sig == "SELL" else bias
        row = {"name": name, "signal": sig or "No new signal", "detail": detail}
        if side:
            stop, target = levels(side, px, a, args.atr_mult, args.rr)
            risk = abs(px - stop)
            qty = min(math.floor(args.capital * args.risk / 100 / risk), math.floor(args.capital / px))
            row.update(side="BUY" if side > 0 else "SELL", entry=px, stop=stop,
                       target=target, qty=max(qty, 0), live=bool(sig))
            if sig:
                alerts.append(f"{name}: {sig} ref {px:.2f} | SL {stop:.2f} | TGT {target:.2f}")
        rows.append(row)
    return px, a, rows, alerts


def show(symbol, df, px, a, rows, args):
    print("\n" + "=" * 64)
    print(f"{symbol}  |  last bar {df.index[-1]}  |  close {px:,.2f}  |  ATR(14) {a:,.2f}")
    print(f"Stop = {args.atr_mult} x ATR, target = {args.rr}R, risk {args.risk}% of Rs {args.capital:,.0f}")
    print("=" * 64)
    for r in rows:
        print(f"\n{r['name']}: {r['signal']}")
        print(f"  {r['detail']}")
        if "entry" in r:
            tag = "TRIGGERED" if r["live"] else "if entered now (no fresh trigger)"
            print(f"  {r['side']} [{tag}]  ref entry {r['entry']:,.2f}  "
                  f"stop {r['stop']:,.2f}  target {r['target']:,.2f}  qty {r['qty']}")
        else:
            print("  No directional lean. No levels shown.")
    print("\nRule outputs on the underlying only, not recommendations. Fills may differ from the "
          "reference price; the last bar may be incomplete while the market is open.")


def telegram(token, chat, text):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
    urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=15).read()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--symbol", default="^NSEI")
    p.add_argument("--interval", default="1d", help="1d, 1h, 15m, 5m ...")
    p.add_argument("--period", default="1y", help="1y for daily; 30d for 15m")
    p.add_argument("--capital", type=float, default=100000)
    p.add_argument("--risk", type=float, default=1.0, help="risk per trade, percent")
    p.add_argument("--atr-mult", type=float, default=2.0, help="stop distance in ATRs")
    p.add_argument("--rr", type=float, default=2.0, help="target as multiple of risk")
    p.add_argument("--loop", type=float, default=0, help="re-check every N minutes (0 = once)")
    p.add_argument("--telegram-token")
    p.add_argument("--telegram-chat")
    p.add_argument("--demo", action="store_true", help="use fake offline data")
    args = p.parse_args()

    sent = set()
    while True:
        df = demo_data() if args.demo else fetch(args.symbol, args.period, args.interval)
        px, a, rows, alerts = analyse(df, args)
        show(args.symbol, df, px, a, rows, args)
        if args.telegram_token and args.telegram_chat:
            fresh = [x for x in alerts if (x, str(df.index[-1])) not in sent]
            if fresh:
                telegram(args.telegram_token, args.telegram_chat,
                         f"{args.symbol} signals ({df.index[-1]})\n" + "\n".join(fresh))
                sent.update((x, str(df.index[-1])) for x in fresh)
        if not args.loop:
            break
        time.sleep(args.loop * 60)


if __name__ == "__main__":
    main()
