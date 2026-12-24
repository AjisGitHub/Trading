"""Monthly momentum rotation backtest on NSE EQ stocks."""
import os, time

import numpy as np
import pandas as pd
import yfinance as yf

from sma400_screener import BATCH, symbols

YEARS = "12y"
TOP_N = 20
MIN_TURNOVER = 5e7        # Rs 5 crore average daily traded value
MIN_PRICE = 50
COST_PER_SIDE = 0.0015    # 0.15% on every rupee bought or sold
ETF = "MOM30IETF.NS"      # momentum ETF, short history


def load():
    syms = symbols()
    opens, closes, values = [], [], []
    for k in range(0, len(syms), BATCH):
        batch = syms[k:k + BATCH]
        d = yf.download(batch, period=YEARS, group_by="column",
                        auto_adjust=True, progress=False, threads=True)
        opens.append(d["Open"])
        closes.append(d["Close"])
        values.append(d["Close"] * d["Volume"])
        print(f"{min(k + BATCH, len(syms))}/{len(syms)}")
        time.sleep(2)
    o, c, v = (pd.concat(x, axis=1).sort_index() for x in (opens, closes, values))
    got = int(c.notna().any().sum())
    if got < len(syms) * 0.5:
        raise SystemExit(f"Only {got}/{len(syms)} downloaded; not saving.")
    return o, c, v


def index_series(ticker, field="Close"):
    d = yf.download(ticker, period=YEARS, auto_adjust=True, progress=False)
    s = d[field]
    if isinstance(s, pd.DataFrame):
        s = s.iloc[:, 0]
    return s.dropna()


def backtest(o, c, v, nifty, use_filter):
    days = c.index
    month_end = pd.Series(days, index=days).groupby(days.to_period("M")).last()
    px = c.ffill(limit=5)
    score = (px / px.shift(126) - 1 + px / px.shift(252) - 1) / 2
    liquid = v.rolling(20, min_periods=15).mean() >= MIN_TURNOVER
    bad = (px.pct_change(fill_method=None).abs() > 0.6).astype(float).rolling(252, min_periods=1).max() > 0
    ok = liquid & (c >= MIN_PRICE) & ~bad
    healthy = (nifty > nifty.rolling(200).mean()).reindex(days, method="ffill")
    fill = o.fillna(c).ffill()

    trade_days, picks = [], []
    for d in month_end.iloc[:-1]:
        i = days.get_loc(d)
        if i < 252 or i + 1 >= len(days):
            continue
        s = score.loc[d].where(ok.loc[d]).dropna()
        if len(s) < TOP_N * 3:
            continue
        names = list(s.nlargest(TOP_N).index)
        if use_filter and not healthy.loc[d]:
            names = []
        trade_days.append(days[i + 1])
        picks.append(names)

    held = pd.Series(dtype=float)     # weights just before rebalancing
    rets, turnover = [], []
    ends = trade_days[1:] + [days[-1]]
    for start, end, names in zip(trade_days, ends, picks):
        new = pd.Series(1 / TOP_N, index=names, dtype=float)
        traded = new.sub(held, fill_value=0).abs().sum()
        last_px = c.iloc[-1] if end == days[-1] else None
        exit_px = fill.loc[end] if last_px is None else px.ffill().iloc[-1]
        r = (exit_px[names] / fill.loc[start, names] - 1).fillna(0)
        gross = float((new * r).sum())
        rets.append((1 + gross) * (1 - traded * COST_PER_SIDE) - 1)
        turnover.append(traded)
        held = new * (1 + r) / (1 + gross)
    idx = pd.DatetimeIndex(trade_days)
    return pd.Series(rets, idx), pd.Series(turnover, idx), ends


def stats(r, ends):
    eq = np.r_[1.0, (1 + r).cumprod()]
    years = (ends[-1] - r.index[0]).days / 365.25
    peak = np.maximum.accumulate(eq)
    return {"CAGR %": round(100 * (eq[-1] ** (1 / years) - 1), 1),
            "worst fall %": round(100 * (eq / peak - 1).min(), 1),
            "worst month %": round(100 * r.min(), 1),
            "months up %": round(100 * (r > 0).mean())}


def main():
    nifty = index_series("^NSEI")
    nifty_open = index_series("^NSEI", "Open")
    if len(nifty) < 500:
        raise SystemExit("Nifty data did not download; try again.")
    o, c, v = load()

    runs = {}
    for name, flag in (("Momentum + cash filter", True), ("Momentum, always invested", False)):
        r, turn, ends = backtest(o, c, v, nifty, flag)
        if r.empty:
            raise SystemExit("Not enough data.")
        runs[name] = r
        print(name, "yearly turnover (x portfolio):", round(turn.mean() * 12 / 2, 1))
    idx = r.index
    points = list(idx) + [ends[-1]]

    def monthly(series):
        p = series.reindex(points, method="ffill")
        return pd.Series(p.values[1:] / p.values[:-1] - 1, idx)

    runs["Nifty 50 (no dividends)"] = monthly(nifty_open)
    try:
        etf = index_series(ETF, "Open")
        first = [d for d in idx if len(etf) and d >= etf.index[0]]
        etf_ret = monthly(etf).loc[first]
    except Exception as e:
        print("ETF data unavailable:", e)
        etf_ret = pd.Series(dtype=float)

    mid = len(idx) // 2
    tables = {
        "Full period": slice(0, len(idx)),
        f"Before {idx[mid]:%b %Y}": slice(0, mid),
        f"From {idx[mid]:%b %Y}": slice(mid, len(idx)),
    }
    out = {}
    for title, s in tables.items():
        stop = ends[s.stop - 1]
        out[title] = pd.DataFrame({n: stats(x.iloc[s], [stop]) for n, x in runs.items()}).T
    if len(etf_ret) >= 12:
        same = {n: x.loc[etf_ret.index] for n, x in runs.items()}
        same["Momentum 30 ETF"] = etf_ret
        out[f"Same months as ETF (from {etf_ret.index[0]:%b %Y})"] = pd.DataFrame(
            {n: stats(x, ends) for n, x in same.items()}).T

    md = "".join(f"\n### {t}\n\n| version | " + " | ".join(tab.columns) + " |\n"
                 + "|---" * (len(tab.columns) + 1) + "|\n"
                 + "".join(f"| {n} | " + " | ".join(str(x) for x in row) + " |\n"
                           for n, row in zip(tab.index, tab.values))
                 for t, tab in out.items())
    print(md)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(md)
    os.makedirs("docs", exist_ok=True)
    with open("docs/momentum.html", "w") as f:
        f.write('<!doctype html><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width,initial-scale=1">'
                '<title>Momentum backtest</title><style>body{font-family:sans-serif}'
                'div{overflow-x:auto}td,th{border:1px solid #ccc;padding:6px}'
                'table{border-collapse:collapse}</style><h2>Momentum rotation</h2>'
                '<p>Costs included, tax not. Only currently listed stocks.</p>'
                + "".join(f"<h3>{t}</h3><div>{tab.to_html()}</div>" for t, tab in out.items()))


if __name__ == "__main__":
    main()
