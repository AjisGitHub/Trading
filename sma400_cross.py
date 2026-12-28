"""List every NSE stock whose daily close crossed the SMA 400 recently."""
import os, time
from datetime import datetime, timedelta, timezone

import pandas as pd
import yfinance as yf

from sma400_screener import BATCH, MIN_TURNOVER, symbols

SMA_LEN = 400
DAYS = 5          # show crosses from the last 5 trading days
COLS = ["date", "symbol", "cross", "close_on_cross", "latest_close", "latest_sma400"]


def scan(sym, df):
    df = df.dropna(subset=["Close"])
    c = df["Close"]
    if len(c) < SMA_LEN + DAYS or (c * df["Volume"]).tail(20).mean() < MIN_TURNOVER:
        return []
    sma = c.rolling(SMA_LEN).mean()
    above = c > sma
    for i in range(len(c) - 1, len(c) - 1 - DAYS, -1):   # newest cross only
        if above.iloc[i] != above.iloc[i - 1]:
            return [dict(zip(COLS, [
                c.index[i].strftime("%Y-%m-%d"), sym.replace(".NS", ""),
                "ABOVE" if above.iloc[i] else "BELOW",
                round(float(c.iloc[i]), 2), round(float(c.iloc[-1]), 2),
                round(float(sma.iloc[-1]), 2)]))]
    return []


def main():
    syms = symbols()
    rows, got = [], 0
    for k in range(0, len(syms), BATCH):
        batch = syms[k:k + BATCH]
        # auto_adjust=False: split-adjusted only, like a default TradingView chart
        data = yf.download(batch, period="3y", group_by="ticker",
                           auto_adjust=False, progress=False, threads=True)
        for s in batch:
            try:
                df = data[s].dropna(how="all")
                if not df.empty:
                    got += 1
                    rows += scan(s, df)
            except Exception as e:
                print(s, "skipped:", e)
        time.sleep(2)
    if got < len(syms) * 0.5:
        raise SystemExit(f"Only {got}/{len(syms)} downloaded; not saving.")

    t = pd.DataFrame(rows, columns=COLS).sort_values(
        ["date", "cross", "symbol"], ascending=[False, True, True])
    os.makedirs("docs", exist_ok=True)
    t.to_csv("docs/sma400_cross.csv", index=False)
    now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
    table = t.to_html(index=False) if rows else "<p>No crosses.</p>"
    with open("docs/sma400_cross.html", "w") as f:
        f.write('<!doctype html><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width,initial-scale=1">'
                '<title>SMA 400 crosses</title><style>body{font-family:sans-serif}'
                'div{overflow-x:auto}td,th{border:1px solid #ccc;padding:6px}'
                'table{border-collapse:collapse}</style><h2>SMA 400 crosses</h2>'
                f'<p>Run: {now:%d %b %Y %H:%M} IST</p><div>{table}</div>')
    print(t.to_string(index=False))


if __name__ == "__main__":
    main()
