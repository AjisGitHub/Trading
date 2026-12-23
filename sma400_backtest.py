"""Backtest of the SMA 400 uptrend signal (buy only), with and without filters."""
import os, time

import numpy as np
import pandas as pd
import yfinance as yf

from sma400_screener import (ADX_MIN, BATCH, MIN_TURNOVER, SMA_LEN, adx, symbols)

YEARS = "12y"            # about 10 years of signals after the SMA warm-up
COST = 0.003             # 0.3% per round trip: charges + slippage
STOP_BELOW_SMA = 0.02    # exit on a close 2% under the signal day's SMA 400
TARGET_R = 2             # book half at 2x the risk

VARIANTS = {
    "Basic rules": [],
    "Volume 1.5x": ["vol"],
    "Nifty above 200 DMA": ["nifty"],
    "SMA 400 flat/rising": ["slope"],
    "Beats Nifty (6 months)": ["rs"],
    "All four filters": ["vol", "nifty", "slope", "rs"],
}


def signals(df, nifty):
    c, v = df["Close"], df["Volume"]
    sma, sma50 = c.rolling(SMA_LEN).mean(), c.rolling(50).mean()
    a, pdi, mdi = adx(df)
    base = ((c.shift() <= sma.shift()) & (c > sma) & (a >= ADX_MIN) & (pdi > mdi)
            & (sma50 > sma50.shift(10))
            & ((c * v).rolling(20).mean() >= MIN_TURNOVER))
    n = nifty.reindex(df.index, method="ffill")
    flags = pd.DataFrame({
        "vol": v >= 1.5 * v.rolling(20).mean().shift(),
        "nifty": n > nifty.rolling(200).mean().reindex(df.index, method="ffill"),
        "slope": sma >= sma.shift(20),
        "rs": c / c.shift(126) > n / n.shift(126),
    })
    return base, sma, sma50, flags


def trade(df, i, sma, sma50):
    """Signal on day i, buy at next open. Returns (exit_index, net_return, R)."""
    o, h, c = df["Open"].values, df["High"].values, df["Close"].values
    entry = o[i + 1]
    stop = sma.iloc[i] * (1 - STOP_BELOW_SMA)
    risk = entry - stop
    if risk <= 0:        # gapped below the stop: no trade
        return None
    target = entry + TARGET_R * risk
    half = None          # price at which the first half was sold
    s50 = sma50.values
    last = len(df) - 1
    exit_i, exit_px = last, c[last]
    for j in range(i + 1, len(df)):
        if half is None and h[j] >= target:
            half = max(o[j], target) if j > i + 1 else target
        out = c[j] < stop or (half is not None and c[j] < s50[j])
        if out:
            exit_i = min(j + 1, last)
            exit_px = o[j + 1] if j < last else c[j]
            break
    avg_exit = exit_px if half is None else (half + exit_px) / 2
    ret = avg_exit / entry - 1 - COST
    return exit_i, ret, ret / (risk / entry)


def run_stock(sym, df, nifty):
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    if len(df) < SMA_LEN + 30:
        return []
    base, sma, sma50, flags = signals(df, nifty)
    rows = []
    for name, need in VARIANTS.items():
        ok = base & flags[need].all(axis=1) if need else base
        free_from = 0
        for i in np.flatnonzero(ok.values):
            if i < free_from or i + 1 >= len(df):
                continue
            t = trade(df, i, sma, sma50)
            if t is None:
                continue
            exit_i, ret, r = t
            free_from = exit_i + 1
            rows.append((name, sym.replace(".NS", ""), df.index[i], df.index[exit_i],
                         exit_i - i, ret, r))
    return rows


def stats(t):
    t = t.sort_values("signal_date")
    win, loss = t.ret[t.ret > 0], t.ret[t.ret <= 0]
    streak = worst = 0
    for x in t.ret:
        streak = streak + 1 if x <= 0 else 0
        worst = max(worst, streak)
    return pd.Series({
        "trades": len(t),
        "win %": round(100 * len(win) / len(t), 1),
        "avg win %": round(100 * win.mean(), 1),
        "avg loss %": round(100 * loss.mean(), 1),
        "avg per trade %": round(100 * t.ret.mean(), 2),
        "median %": round(100 * t.ret.median(), 2),
        "avg R": round(t.r.mean(), 2),
        "profit factor": round(win.sum() / -loss.sum(), 2) if loss.sum() else np.nan,
        "losing streak": worst,
        "days held": round(t.days.mean()),
    })


def report(rows):
    t = pd.DataFrame(rows, columns=["rules", "symbol", "signal_date", "exit_date",
                                    "days", "ret", "r"])
    if t.empty:
        raise SystemExit("No trades found.")
    mid = t.signal_date.min() + (t.signal_date.max() - t.signal_date.min()) / 2
    parts = {"Full period": t,
             f"Up to {mid:%b %Y}": t[t.signal_date <= mid],
             f"After {mid:%b %Y}": t[t.signal_date > mid]}
    html = ""
    for title, p in parts.items():
        tab = pd.DataFrame({n: stats(g) for n, g in p.groupby("rules")}).T
        tab = tab.reindex([n for n in VARIANTS if n in tab.index])
        html += f"<h3>{title}</h3><div>{tab.to_html()}</div>"
        print(title, tab.to_string(), sep="\n")
    os.makedirs("docs", exist_ok=True)
    t.to_csv("docs/sma400_trades.csv", index=False)
    with open("docs/sma400_backtest.html", "w") as f:
        f.write("""<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SMA 400 backtest</title>
<style>body{font-family:sans-serif;margin:16px}div{overflow-x:auto}
table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:6px}</style>
<h2>SMA 400 backtest (buy only)</h2>
<p>Costs included, tax not. Only currently listed stocks, so results look better
than reality. <a href="sma400_trades.csv">All trades CSV</a></p>""" + html)


def main():
    nifty = yf.download("^NSEI", period=YEARS, auto_adjust=True, progress=False)["Close"]
    nifty = nifty.squeeze().dropna()
    if len(nifty) < 500:
        raise SystemExit("Nifty data did not download; try again.")
    syms = symbols()
    rows, got = [], 0
    for k in range(0, len(syms), BATCH):
        batch = syms[k:k + BATCH]
        data = yf.download(batch, period=YEARS, group_by="ticker",
                           auto_adjust=True, progress=False, threads=True)
        for s in batch:
            try:
                df = data[s].dropna(how="all")
                if not df.empty:
                    got += 1
                    rows += run_stock(s, df, nifty)
            except Exception as e:
                print(s, "skipped:", e)
        print(f"{min(k + BATCH, len(syms))}/{len(syms)}")
        time.sleep(2)
    if got < len(syms) * 0.5:
        raise SystemExit(f"Only {got}/{len(syms)} downloaded; not saving.")
    report(rows)


if __name__ == "__main__":
    main()sma400_backtest.py
