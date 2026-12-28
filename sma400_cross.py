"""List every NSE stock whose daily close crossed the SMA 400 recently."""
import os, time
from html import escape
from urllib.parse import quote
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


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SMA 400 crosses</title><style>
body{margin:0;font-family:Poppins,Segoe UI,Arial,sans-serif;background:#f4f6fd;color:#1f1f3d}
header{background:#3b2d7d;color:#fff;padding:16px 4%;border-bottom:5px solid #f7a81b}
h1{margin:0;font-size:1.5rem}header p{margin:4px 0 0;opacity:.85}
main{padding:20px 4%}
.note{background:#fff4d6;border-left:5px solid #f7a81b;padding:10px 14px}
.cards{display:flex;flex-wrap:wrap;gap:14px;margin:16px 0}
.card{flex:1 1 150px;background:#fff;border-radius:10px;padding:12px 16px;border-left:6px solid #3b2d7d}
.card b{display:block;font-size:2rem}
.g{border-color:#108a3e}.g b{color:#108a3e}.r{border-color:#c8323c}.r b{color:#c8323c}
.tools{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:12px}
input,button{font:inherit;padding:8px 14px;border:1px solid #c9c6e4;border-radius:6px;background:#fff}
button{cursor:pointer}button.on{background:#3b2d7d;color:#fff}
.wrap{overflow-x:auto;background:#fff;border-radius:10px}
table{width:100%;border-collapse:collapse;white-space:nowrap}
th{background:#3b2d7d;color:#fff;text-align:right;padding:12px}
td{padding:10px 12px;text-align:right;border-bottom:1px solid #e8e8f3}
th:nth-child(-n+3),td:nth-child(-n+3){text-align:left}
tr:nth-child(even) td{background:#f8f8fd}
a{color:#3b2d7d;font-weight:600}
.tag{padding:3px 10px;border-radius:12px;font-size:.85rem;font-weight:600}
.up{background:#dcf5e5;color:#0b6e30}.down{background:#fde3e5;color:#a5222c}
</style></head><body>
<header><h1>SMA 400 crosses</h1><p>NSE daily candles. Run: __RUN__</p></header><main>
__NOTE__
<div class="cards"><div class="card">Stocks in list<b>__ALL__</b></div>
<div class="card g">Crossed above<b>__UP__</b></div>
<div class="card r">Crossed below<b>__DOWN__</b></div></div>
<div class="tools"><input id="q" placeholder="Search symbol" aria-label="Search symbol">
<button class="on" data-f="">All</button><button data-f="ABOVE">Above</button>
<button data-f="BELOW">Below</button></div>
<div class="wrap"><table><thead><tr><th>Date</th><th>Symbol</th><th>Cross</th>
<th>Close on cross</th><th>Latest close</th><th>SMA 400</th><th>Distance from SMA</th></tr></thead>
<tbody>__ROWS__</tbody></table></div></main>
<script>
var side="",q=document.getElementById("q");
function show(){document.querySelectorAll("tbody tr").forEach(function(r){
r.hidden=(side&&r.dataset.c!==side)||r.dataset.s.indexOf(q.value.toUpperCase())<0})}
q.oninput=show;
document.querySelectorAll("button").forEach(function(b){b.onclick=function(){
document.querySelector("button.on").className="";b.className="on";side=b.dataset.f;show()}});
</script></body></html>"""


def write_page(t):
    now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
    rows = ""
    for r in t.itertuples():
        gap = 100 * (r.latest_close / r.latest_sma400 - 1)
        up = r.cross == "ABOVE"
        link = "https://www.tradingview.com/chart/?symbol=NSE:" + quote(r.symbol.replace("&", "_").replace("-", "_"))
        rows += (f'<tr data-c="{r.cross}" data-s="{escape(r.symbol)}"><td>{r.date}</td>'
                 f'<td><a href="{link}" target="_blank" rel="noopener">{escape(r.symbol)}</a></td>'
                 f'<td><span class="tag {"up" if up else "down"}">{"▲ Above" if up else "▼ Below"}</span></td>'
                 f'<td>{r.close_on_cross:,.2f}</td><td>{r.latest_close:,.2f}</td>'
                 f'<td>{r.latest_sma400:,.2f}</td>'
                 f'<td style="color:{"#108a3e" if gap >= 0 else "#c8323c"}">{gap:+.2f}%</td></tr>')
    note = ""
    if now.weekday() < 5 and (9, 15) <= (now.hour, now.minute) < (15, 30):
        note = ('<p class="note">The market was open during this run, so today\'s '
                'crosses can change before the close.</p>')
    up = int((t.cross == "ABOVE").sum())
    html = PAGE
    for key, val in (("__RUN__", f"{now:%d %b %Y %H:%M} IST"), ("__NOTE__", note),
                     ("__ALL__", len(t)), ("__UP__", up), ("__DOWN__", len(t) - up),
                     ("__ROWS__", rows)):
        html = html.replace(key, str(val))
    with open("docs/sma400_cross.html", "w", encoding="utf-8") as f:
        f.write(html)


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
    write_page(t)
    print(t.to_string(index=False))


if __name__ == "__main__":
    main()
