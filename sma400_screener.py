"""NSE screener: daily close crosses SMA 400 while the stock is trending."""
import io, os, time
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import requests
import yfinance as yf

# ---- Settings ----
SMA_LEN = 400
ADX_LEN = 14
ADX_MIN = 25             # below this is treated as sideways
MIN_TURNOVER = 1e7       # average daily traded value, Rs 1 crore
LOOKBACK_DAYS = 1        # 1 = only crosses on the latest candle
BATCH = 100
NSE_LIST = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
COLS = ["date", "symbol", "signal", "close", "sma400", "adx", "volume_x"]


def symbols():
    try:
        r = requests.get(NSE_LIST, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text))
        df.columns = df.columns.str.strip()
        syms = df[df["SERIES"].str.strip() == "EQ"]["SYMBOL"].str.strip().tolist()
        with open("symbols.txt", "w") as f:
            f.write("\n".join(syms))
    except Exception as e:
        print("NSE list failed, using saved symbols.txt:", e)
        with open("symbols.txt") as f:
            syms = f.read().split()
    return [s + ".NS" for s in syms]


def wilder(s):
    return s.ewm(alpha=1 / ADX_LEN, adjust=False, min_periods=ADX_LEN).mean()


def adx(df):
    h, l, c = df["High"], df["Low"], df["Close"]
    up, down = h.diff(), -l.diff()
    plus = up.where((up > down) & (up > 0), 0.0)
    minus = down.where((down > up) & (down > 0), 0.0)
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = wilder(tr)
    pdi, mdi = 100 * wilder(plus) / atr, 100 * wilder(minus) / atr
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return wilder(dx), pdi, mdi


def scan(sym, df):
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    if len(df) < SMA_LEN + LOOKBACK_DAYS:
        return []
    c, v = df["Close"], df["Volume"]
    if (c * v).tail(20).mean() < MIN_TURNOVER:
        return []
    sma = c.rolling(SMA_LEN).mean()
    sma50 = c.rolling(50).mean()
    a, pdi, mdi = adx(df)
    avg_vol = v.rolling(20).mean().shift()
    out = []
    for i in range(len(df) - LOOKBACK_DAYS, len(df)):
        up_cross = c.iloc[i - 1] <= sma.iloc[i - 1] and c.iloc[i] > sma.iloc[i]
        dn_cross = c.iloc[i - 1] >= sma.iloc[i - 1] and c.iloc[i] < sma.iloc[i]
        trending = a.iloc[i] >= ADX_MIN
        rising = sma50.iloc[i] > sma50.iloc[i - 10]
        if up_cross and trending and pdi.iloc[i] > mdi.iloc[i] and rising:
            signal = "UPTREND cross above"
        elif dn_cross and trending and mdi.iloc[i] > pdi.iloc[i] and not rising:
            signal = "DOWNTREND cross below"
        else:
            continue
        out.append(dict(zip(COLS, [
            df.index[i].strftime("%Y-%m-%d"), sym.replace(".NS", ""), signal,
            round(float(c.iloc[i]), 2), round(float(sma.iloc[i]), 2),
            round(float(a.iloc[i]), 1), round(float(v.iloc[i] / avg_vol.iloc[i]), 2),
        ])))
    return out


def save(rows, scanned):
    os.makedirs("docs", exist_ok=True)
    new = pd.DataFrame(rows, columns=COLS)
    path = "docs/sma400_history.csv"
    if os.path.exists(path):
        hist = pd.concat([pd.read_csv(path), new])
    else:
        hist = new
    hist.drop_duplicates(["date", "symbol", "signal"], keep="last").to_csv(path, index=False)
    now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
    table = new.to_html(index=False) if rows else "<p>No signals today.</p>"
    with open("docs/sma400.html", "w") as f:
        f.write(f"""<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SMA 400 screener</title>
<style>body{{font-family:sans-serif;margin:16px}}div{{overflow-x:auto}}
table{{border-collapse:collapse}}td,th{{border:1px solid #ccc;padding:6px}}</style>
<h2>SMA 400 cross screener</h2>
<p>Run: {now:%d %b %Y %H:%M} IST. Stocks with data: {scanned}.
<a href="sma400_history.csv">History CSV</a></p><div>{table}</div>""")


def main():
    syms = symbols()
    rows, scanned = [], 0
    for i in range(0, len(syms), BATCH):
        batch = syms[i:i + BATCH]
        data = yf.download(batch, period="3y", group_by="ticker",
                           auto_adjust=True, progress=False, threads=True)
        for s in batch:
            try:
                df = data[s].dropna(how="all")
                if df.empty:
                    continue
                scanned += 1
                rows += scan(s, df)
            except Exception as e:
                print(s, "skipped:", e)
        time.sleep(2)
    if scanned < len(syms) * 0.5:
        raise SystemExit(f"Only {scanned}/{len(syms)} downloaded; not saving.")
    save(rows, scanned)
    print(f"{len(rows)} signals from {scanned} stocks")


if __name__ == "__main__":
    main()
