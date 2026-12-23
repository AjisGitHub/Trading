"""Compare two exits for the SMA 400 buy signal on the same price data."""
import os

import numpy as np
import pandas as pd

import sma400_backtest as bt

SPLIT = pd.Timestamp("2021-10-14")   # same halfway date as the first backtest
OLD_TRADE = bt.trade


def hold_trade(df, i, sma, sma50):
    """No half booking: hold everything until a close below the stop or SMA 50."""
    o, c, s50 = df["Open"].values, df["Close"].values, sma50.values
    entry = o[i + 1]
    stop = sma.iloc[i] * (1 - bt.STOP_BELOW_SMA)
    if entry <= stop:
        return None
    last = len(df) - 1
    exit_i, exit_px = last, c[last]
    for j in range(i + 1, len(df)):
        if c[j] < stop or c[j] < s50[j]:
            exit_i = min(j + 1, last)
            exit_px = o[j + 1] if j < last else c[j]
            break
    ret = exit_px / entry - 1 - bt.COST
    return exit_i, ret, ret / ((entry - stop) / entry)


def both_exits(sym, df, nifty, run=bt.run_stock):
    rows = []
    for name, rule in (("Book half", OLD_TRADE), ("Hold all", hold_trade)):
        bt.trade = rule
        rows += [(name,) + r for r in run(sym, df, nifty)]
    return rows


def report(rows):
    t = pd.DataFrame(rows, columns=["exit", "rules", "symbol", "signal_date",
                                    "exit_date", "days", "ret", "r"])
    if t.empty:
        raise SystemExit("No trades found.")
    out = []
    for (rules, exit_name), g in t.groupby(["rules", "exit"]):
        row = bt.stats(g)
        top = max(1, len(g) // 100)
        row["avg without best 1% %"] = round(100 * g.ret.sort_values().iloc[:-top].mean(), 2)
        for label, p in (("PF before split", g[g.signal_date <= SPLIT]),
                         ("PF after split", g[g.signal_date > SPLIT])):
            loss = -p.ret[p.ret <= 0].sum()
            row[label] = round(p.ret[p.ret > 0].sum() / loss, 2) if loss else np.nan
        out.append({"rules": rules, "exit": exit_name, **row.to_dict()})
    tab = pd.DataFrame(out)[["rules", "exit", "trades", "win %", "avg per trade %",
                             "profit factor", "PF before split", "PF after split",
                             "avg without best 1% %", "losing streak"]]
    print(tab.to_string(index=False))
    os.makedirs("docs", exist_ok=True)
    with open("docs/sma400_exit_test.html", "w") as f:
        f.write('<!doctype html><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width,initial-scale=1">'
                '<title>SMA 400 exit test</title><style>body{font-family:sans-serif}'
                'td,th{border:1px solid #ccc;padding:6px}table{border-collapse:collapse}'
                '</style><h2>Book half vs hold all</h2><div style="overflow-x:auto">'
                + tab.to_html(index=False) + "</div>")


if __name__ == "__main__":
    bt.run_stock, bt.report = both_exits, report
    bt.main()
