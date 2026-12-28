"""List every NSE stock whose daily close crossed the SMA 400 recently."""
import io, os, time
from html import escape
from urllib.parse import quote
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests
import yfinance as yf

from sma400_screener import BATCH, MIN_TURNOVER, NSE_LIST, symbols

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
th:nth-child(-n+5),td:nth-child(-n+5){text-align:left}
tr:nth-child(even) td{background:#f8f8fd}
a{color:#3b2d7d;font-weight:600}
.tag{padding:3px 10px;border-radius:12px;font-size:.85rem;font-weight:600}
small{display:block;color:#5d5d7a;font-size:.8rem;white-space:normal;min-width:150px}
.help{background:#fff;border-radius:10px;padding:14px 18px;line-height:1.6}.help p{margin:4px 0}
th{cursor:pointer}footer{color:#5d5d7a;font-size:.85rem;margin-top:16px;line-height:1.6}
.act{display:inline-block;margin:0 8px 12px 0;padding:9px 16px;border-radius:6px;background:#3b2d7d;color:#fff;text-decoration:none}
.up{background:#dcf5e5;color:#0b6e30}.down{background:#fde3e5;color:#a5222c}
</style></head><body>
<header><h1>SMA 400 crosses</h1><p>NSE daily candles. Run: __RUN__</p></header><main>
__NOTE__
<p><a class="act" href="" onclick="location.reload();return false">⟳ Reload page</a>
<a class="act" href="https://github.com/AjisGitHub/Trading/actions/workflows/sma400_cross.yml" target="_blank" rel="noopener">Run a new scan (owner)</a><br>
The list updates about every 30 minutes in market hours. This page reloads itself every 5 minutes.</p>
<div class="help"><p><b>What is this page?</b> It lists NSE stocks whose daily closing price recently moved across their 400-day average price (SMA 400), a long-term trend line.</p>
<p><span class="tag up">▲ Moved above</span> Price went from below the average to above it.</p>
<p><span class="tag down">▼ Moved below</span> Price went from above the average to below it.</p>
<p><b>Gap</b> shows how far the latest price is from the average. Under 1% is marked “Near line” and can easily cross back.</p>
<p><b>Company size</b> follows NSE index membership: Nifty 50 and Nifty 100 (large), Midcap 150, Smallcap 250 and Microcap 250. <b>Outside top 750</b> means the company is in none of these: usually a very small company, with higher risk.</p></div>
<div class="cards"><div class="card">Stocks in list<b>__ALL__</b></div>
<div class="card g">Moved above<b>__UP__</b></div>
<div class="card r">Moved below<b>__DOWN__</b></div></div>
<div class="tools"><input id="q" placeholder="Search name, sector or size" aria-label="Search name, sector or size">
<button class="on" data-f="">All</button><button data-f="ABOVE">Above</button>
<button data-f="BELOW">Below</button></div>
<div class="wrap"><table><thead><tr><th>Crossed on</th><th>Symbol</th><th>Company size</th><th>Sector</th><th>Direction</th>
<th>Price on that day</th><th>Latest price</th><th>400-day average</th><th>Gap</th></tr></thead>
<tbody>__ROWS__</tbody></table></div>
<footer>Tap a column heading to sort, or a symbol to open its chart. Stocks trading under about ₹1 crore a day are left out. Prices come from Yahoo Finance and may contain errors.<br>
This is information only, not advice to buy or sell. In our backtest, buying on this cross did not pass the test.</footer></main>
<script>
var side="",q=document.getElementById("q");
function show(){document.querySelectorAll("tbody tr").forEach(function(r){
r.hidden=(side&&r.dataset.c!==side)||r.dataset.s.indexOf(q.value.toUpperCase())<0})}
q.oninput=show;
setInterval(function(){if(!q.value&&!side)location.reload()},300000);
document.querySelectorAll("th").forEach(function(h,i){var d=1;h.onclick=function(){
var b=document.querySelector("tbody");
Array.from(b.rows).sort(function(x,y){
var k=function(r){var c=r.cells[i];return c.dataset.v||c.textContent};
return d*k(x).localeCompare(k(y),undefined,{numeric:true})}).forEach(function(r){b.appendChild(r)});
d=-d}});
document.querySelectorAll("button").forEach(function(b){b.onclick=function(){
document.querySelector("button.on").className="";b.className="on";side=b.dataset.f;show()}});
</script></body></html>"""


def company_names():
    try:
        r = requests.get(NSE_LIST, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text))
        df.columns = df.columns.str.strip()
        return dict(zip(df["SYMBOL"].str.strip(), df["NAME OF COMPANY"].str.strip()))
    except Exception as e:
        print("Company names unavailable:", e)
        return {}


def index_list(name):
    url = f"https://nsearchives.nseindia.com/content/indices/{name}.csv"
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text))
        df.columns = df.columns.str.strip()
        df["Symbol"] = df["Symbol"].str.strip()
        print(name, len(df))
        return dict(zip(df["Symbol"], df["Industry"].str.strip()))
    except Exception as e:
        print(name, "unavailable:", e)
        return {}


# NSE sector names and Yahoo sector names -> short labels
SHORT = {
    "Financial Services": "FINANCE", "Healthcare": "HEALTHCARE",
    "Information Technology": "IT", "Technology": "IT",
    "Fast Moving Consumer Goods": "FMCG", "Consumer Defensive": "FMCG",
    "Automobile and Auto Components": "AUTO", "Capital Goods": "CAPITAL GOODS",
    "Industrials": "INDUSTRIALS", "Consumer Durables": "DURABLES",
    "Consumer Services": "CONSUMER", "Consumer Cyclical": "CONSUMER",
    "Oil Gas & Consumable Fuels": "OIL & GAS", "Oil, Gas & Consumable Fuels": "OIL & GAS",
    "Energy": "ENERGY", "Power": "POWER", "Utilities": "POWER",
    "Metals & Mining": "METALS", "Basic Materials": "MATERIALS",
    "Chemicals": "CHEMICALS", "Construction": "INFRA",
    "Construction Materials": "CEMENT & MATERIALS", "Realty": "REALTY",
    "Real Estate": "REALTY", "Telecommunication": "TELECOM",
    "Communication Services": "MEDIA & TELECOM",
    "Media Entertainment & Publication": "MEDIA", "Textiles": "TEXTILES",
    "Services": "SERVICES", "Diversified": "DIVERSIFIED",
}
# Finer labels taken from Yahoo's industry text (first match wins)
FINE = (("drug", "PHARMA"), ("biotech", "PHARMA"), ("bank", "BANK"),
        ("auto", "AUTO"), ("chemical", "CHEMICALS"), ("steel", "METALS"),
        ("metal", "METALS"), ("aluminum", "METALS"), ("textile", "TEXTILES"))


def short_sector(sym, sector):
    """Ask Yahoo only when NSE gave no sector, or for healthcare (to spot pharma)."""
    industry = ""
    if not sector or sector == "Healthcare":
        try:
            info = yf.Ticker(sym + ".NS").info
            sector = sector or info.get("sector") or ""
            industry = (info.get("industry") or "").lower()
        except Exception as e:
            print(sym, "sector unavailable:", e)
    for word, label in FINE:
        if word in industry:
            return label
    return SHORT.get(sector, sector.upper()) or "NOT AVAILABLE"


def cap_and_sector(syms):
    """Cap comes from NSE index membership; sector from NSE, else Yahoo."""
    levels = [("NIFTY 50", index_list("ind_nifty50list")),
              ("LARGE CAP", index_list("ind_nifty100list")),
              ("MID CAP", index_list("ind_niftymidcap150list")),
              ("SMALL CAP", index_list("ind_niftysmallcap250list")),
              ("MICRO CAP", index_list("ind_niftymicrocap250_list"))]
    complete = all(members for _, members in levels)
    out = {}
    for sym in syms:
        cap, sector = "OUTSIDE TOP 750" if complete else "NOT AVAILABLE", ""
        for label, members in levels:
            if sym in members:
                cap, sector = label, members[sym]
                break
        out[sym] = (cap, short_sector(sym, sector))
    return out


def write_page(t):
    names = company_names()
    info = cap_and_sector(list(t.symbol))
    now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
    rows = ""
    for r in t.itertuples():
        gap = 100 * (r.latest_close / r.latest_sma400 - 1)
        up = r.cross == "ABOVE"
        link = "https://www.tradingview.com/chart/?symbol=NSE:" + quote(r.symbol.replace("&", "_").replace("-", "_"))
        name = names.get(r.symbol, "")
        cap, sector = info[r.symbol]
        day = pd.to_datetime(r.date).strftime("%d %b %Y")
        near = '<small>Near line</small>' if abs(gap) < 1 else ""
        find = escape(" ".join((r.symbol, name, cap, sector)).upper())
        rows += (f'<tr data-c="{r.cross}" data-s="{find}"><td data-v="{r.date}">{day}</td>'
                 f'<td data-v="{escape(r.symbol)}"><a href="{link}" target="_blank" rel="noopener">{escape(r.symbol)}</a>'
                 f'<small>{escape(name)}</small></td>'
                 f'<td>{escape(cap)}</td><td>{escape(sector)}</td>'
                 f'<td><span class="tag {"up" if up else "down"}">{"▲ Moved above" if up else "▼ Moved below"}</span></td>'
                 f'<td data-v="{r.close_on_cross}">₹{r.close_on_cross:,.2f}</td>'
                 f'<td data-v="{r.latest_close}">₹{r.latest_close:,.2f}</td>'
                 f'<td data-v="{r.latest_sma400}">₹{r.latest_sma400:,.2f}</td>'
                 f'<td data-v="{abs(gap):.4f}" style="color:{"#108a3e" if gap >= 0 else "#c8323c"}">{gap:+.2f}%{near}</td></tr>')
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
