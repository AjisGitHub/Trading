"""
Daily NSE breakout screener (web page version).

Finds stocks that today:
  1. closed above their ~52-week high (previous 250 sessions)
  2. traded at 2x or more of their 20-day average volume
  3. closed up 3% or more
  4. came out of a tight prior range (last 15 sessions within 10%)
  5. pass basic liquidity filters (price > 100, avg volume > 100k)

Universe: every NSE equity (series EQ), downloaded fresh from NSE's official
list each run. If NSE blocks that download, the last saved list is used, and
failing that, symbols.txt.

Data: Yahoo Finance first. Any symbol Yahoo can't supply is fetched from
NSE's official daily bhavcopy files (cached in ./bhav_cache).

Output (no email, no messaging):
  data/results.csv  every match, one row per stock per day (history)
  data/runs.csv     one row per scan run, with status and warnings
  docs/index.html   the results page (serve it with GitHub Pages)

Setup:  pip install yfinance pandas requests
Run:    python screener.py
"""

import html
import io
import sys
import time
import traceback
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests
import yfinance as yf

# ---- Rules (change these to tune the scan) ----
HIGH_LOOKBACK = 250      # sessions for the "52-week high"
VOL_MULTIPLE = 2.0       # volume vs 20-day average
MIN_DAY_GAIN = 0.03      # 3% up on the day
BASE_DAYS = 15           # length of the prior consolidation
MAX_BASE_RANGE = 0.10    # base must be within 10% (high-low)/low
MIN_PRICE = 100
MIN_AVG_VOLUME = 100_000
BATCH_SIZE = 50
MIN_COVERAGE = 0.8       # mark run INCOMPLETE if less than 80% of symbols have data

IST = timezone(timedelta(hours=5, minutes=30))

BHAV_DIR = Path("bhav_cache")
DATA_DIR = Path("data")
DOCS_DIR = Path("docs")
RESULTS_CSV = DATA_DIR / "results.csv"
RUNS_CSV = DATA_DIR / "runs.csv"
EQUITY_LIST_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
SYMBOLS_CACHE = DATA_DIR / "symbols_cache.csv"
BHAV_URL = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{d}.csv"
BHAV_COLS = ["SYMBOL", "SERIES", "DATE1", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE", "TTL_TRD_QNTY"]

RESULT_COLS = ["date", "symbol", "close", "gain_pct", "vol_x", "prior_high", "stop", "target", "risk_pct"]
RUN_COLS = ["run_time", "data_date", "status", "scanned", "total", "matches", "notes"]


# ---------------------------------------------------------------- symbols
def load_symbols(notes, fallback_path="symbols.txt"):
    """All NSE EQ-series symbols: live NSE list, else last saved list, else symbols.txt."""
    try:
        r = _nse_session().get(EQUITY_LIST_URL, timeout=30)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text), skipinitialspace=True)
        df.columns = [c.strip() for c in df.columns]
        df["SERIES"] = df["SERIES"].astype(str).str.strip()
        syms = sorted(set(df.loc[df["SERIES"] == "EQ", "SYMBOL"].astype(str).str.strip().str.upper()))
        if len(syms) < 1000:
            raise ValueError(f"NSE list had only {len(syms)} EQ symbols")
        DATA_DIR.mkdir(exist_ok=True)
        pd.Series(syms, name="symbol").to_csv(SYMBOLS_CACHE, index=False)
        return syms
    except Exception as e:
        print(f"Could not load NSE equity list: {e}", file=sys.stderr)

    if SYMBOLS_CACHE.exists():
        try:
            syms = pd.read_csv(SYMBOLS_CACHE)["symbol"].astype(str).tolist()
            if syms:
                notes.append("NSE stock list unavailable today; used the last saved list.")
                return syms
        except Exception:
            pass

    with open(fallback_path) as f:
        syms = sorted({l.strip().upper() for l in f if l.strip() and not l.startswith("#")})
    notes.append("NSE stock list unavailable; scanned only the stocks in symbols.txt.")
    return syms


# ---------------------------------------------------------------- Yahoo
def fetch_yahoo(symbols):
    result = {}
    for i in range(0, len(symbols), BATCH_SIZE):
        batch = symbols[i : i + BATCH_SIZE]
        tickers = [s + ".NS" for s in batch]
        try:
            data = yf.download(
                tickers, period="2y", interval="1d", group_by="ticker",
                auto_adjust=False, threads=True, progress=False,
            )
        except Exception as e:
            print(f"Yahoo batch {i} failed: {e}", file=sys.stderr)
            time.sleep(5)
            continue
        print(f"Yahoo: {min(i + BATCH_SIZE, len(symbols))}/{len(symbols)}", flush=True)
        time.sleep(1)
        for sym, tk in zip(batch, tickers):
            try:
                df = data[tk] if isinstance(data.columns, pd.MultiIndex) else data
                df = df[["High", "Low", "Close", "Volume"]].dropna()
                if df.empty:
                    continue
                idx = pd.DatetimeIndex(df.index)
                if idx.tz is not None:
                    idx = idx.tz_localize(None)
                df.index = idx.normalize()
                result[sym] = df.astype(float)
            except (KeyError, TypeError):
                continue
    return result


# ---------------------------------------------------------------- NSE fallback
def _nse_session():
    s = requests.Session()
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
        "Accept": "text/csv,*/*",
        "Referer": "https://www.nseindia.com/",
    })
    try:
        s.get("https://www.nseindia.com", timeout=20)  # picks up cookies
    except requests.RequestException:
        pass
    return s


def _fetch_bhav_day(session, d):
    path = BHAV_DIR / f"{d:%Y%m%d}.csv"
    r = session.get(BHAV_URL.format(d=f"{d:%d%m%Y}"), timeout=30)
    if r.status_code == 404:
        # Holiday (or file not published yet). Only remember it as a holiday
        # if it is clearly in the past.
        if d < date.today() - timedelta(days=2):
            path.write_text(",".join(BHAV_COLS) + "\n")
        return
    r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.text), skipinitialspace=True)
    df.columns = [c.strip() for c in df.columns]
    df["SERIES"] = df["SERIES"].astype(str).str.strip()
    df["SYMBOL"] = df["SYMBOL"].astype(str).str.strip()
    df = df[df["SERIES"] == "EQ"][BHAV_COLS]
    df.to_csv(path, index=False)


def fetch_nse(symbols, days=400):
    """Build daily history for symbols from NSE bhavcopy files (cached on disk)."""
    BHAV_DIR.mkdir(exist_ok=True)
    session = _nse_session()
    fails = 0
    cur, end = date.today() - timedelta(days=days), date.today()
    while cur <= end:
        path = BHAV_DIR / f"{cur:%Y%m%d}.csv"
        if cur.weekday() < 5 and not path.exists():
            try:
                _fetch_bhav_day(session, cur)
                fails = 0
                time.sleep(0.4)
            except Exception as e:
                fails += 1
                print(f"NSE {cur} failed: {e}", file=sys.stderr)
                if fails >= 5:
                    print("NSE blocking or down, giving up on fallback.", file=sys.stderr)
                    break
        cur += timedelta(days=1)

    frames = []
    for p in sorted(BHAV_DIR.glob("*.csv")):
        try:
            f = pd.read_csv(p)
            if not f.empty:
                frames.append(f)
        except Exception:
            continue
    if not frames:
        return {}
    allf = pd.concat(frames, ignore_index=True)
    allf["DATE1"] = pd.to_datetime(allf["DATE1"].astype(str).str.strip(), format="%d-%b-%Y", errors="coerce")
    allf = allf.dropna(subset=["DATE1"])
    allf = allf[allf["SYMBOL"].isin(symbols)]

    out = {}
    for sym, g in allf.groupby("SYMBOL"):
        g = g.sort_values("DATE1").set_index("DATE1")
        g = g.rename(columns={"HIGH_PRICE": "High", "LOW_PRICE": "Low",
                              "CLOSE_PRICE": "Close", "TTL_TRD_QNTY": "Volume"})
        g = g[["High", "Low", "Close", "Volume"]].apply(pd.to_numeric, errors="coerce").dropna()
        if not g.empty:
            out[sym] = g
    return out


# ---------------------------------------------------------------- rules
def check(df):
    """Return trade details if df's latest bar matches the breakout rules, else None."""
    if len(df) < 200:
        return None
    today, prev = df.iloc[-1], df.iloc[:-1]
    close, prev_close = float(today["Close"]), float(prev["Close"].iloc[-1])

    prior_high = float(prev["High"].tail(HIGH_LOOKBACK).max())
    avg_vol = float(prev["Volume"].tail(20).mean())
    base = prev.tail(BASE_DAYS)
    base_high, base_low = float(base["High"].max()), float(base["Low"].min())
    base_range = (base_high - base_low) / base_low

    if not (
        close > prior_high
        and avg_vol > 0
        and float(today["Volume"]) >= VOL_MULTIPLE * avg_vol
        and close >= prev_close * (1 + MIN_DAY_GAIN)
        and base_range <= MAX_BASE_RANGE
        and close >= MIN_PRICE
        and avg_vol >= MIN_AVG_VOLUME
    ):
        return None

    stop = base_high                          # top of the old range = breakout level
    target = close + (base_high - base_low)   # rough measured move
    return {
        "close": close,
        "gain_pct": (close / prev_close - 1) * 100,
        "vol_x": float(today["Volume"]) / avg_vol,
        "prior_high": prior_high,
        "stop": stop,
        "target": target,
        "risk_pct": (close - stop) / close * 100,
    }


# ---------------------------------------------------------------- storage
def _read(path, cols):
    if path.exists():
        try:
            return pd.read_csv(path, dtype=str).fillna("")
        except Exception:
            pass
    return pd.DataFrame(columns=cols)


def save_run(data_date, status, scanned, total, notes, hits):
    """Append this run to the CSV history and rebuild the web page."""
    DATA_DIR.mkdir(exist_ok=True)
    now = datetime.now(IST).strftime("%d %b %Y %H:%M IST")

    runs = _read(RUNS_CSV, RUN_COLS)
    runs.loc[len(runs)] = [now, data_date, status, str(scanned), str(total),
                           str(len(hits)), " | ".join(notes)]
    runs.tail(200).to_csv(RUNS_CSV, index=False)

    if data_date and status != "FAILED":
        res = _read(RESULTS_CSV, RESULT_COLS)
        res = res[res["date"] != data_date]   # re-running the same day replaces it
        rows = [{
            "date": data_date, "symbol": sym,
            "close": f"{r['close']:.2f}", "gain_pct": f"{r['gain_pct']:.1f}",
            "vol_x": f"{r['vol_x']:.1f}", "prior_high": f"{r['prior_high']:.2f}",
            "stop": f"{r['stop']:.2f}", "target": f"{r['target']:.2f}",
            "risk_pct": f"{r['risk_pct']:.1f}",
        } for sym, r in hits]
        if rows:
            res = pd.concat([res, pd.DataFrame(rows, columns=RESULT_COLS)], ignore_index=True)
        res.to_csv(RESULTS_CSV, index=False)

    build_page()


# ---------------------------------------------------------------- web page
PAGE_CSS = """
:root{--bg:#fafafa;--fg:#1a1a1a;--muted:#666;--card:#fff;--line:#e2e2e2;
--ok:#0a7d3e;--warn:#a15c00;--bad:#b3261e}
@media (prefers-color-scheme:dark){:root{--bg:#111;--fg:#eee;--muted:#9a9a9a;
--card:#1b1b1b;--line:#333;--ok:#4cc582;--warn:#e0a040;--bad:#ff7b72}}
*{box-sizing:border-box}
body{margin:0;padding:16px;background:var(--bg);color:var(--fg);
font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:900px;margin-inline:auto}
h1{font-size:1.3rem;margin:0 0 4px}h2{font-size:1.05rem;margin:24px 0 8px}
.muted{color:var(--muted);font-size:.85rem}
.box{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin:12px 0}
.badge{display:inline-block;padding:2px 10px;border-radius:99px;font-weight:600;font-size:.8rem;
border:1px solid currentColor}
.OK{color:var(--ok)}.INCOMPLETE{color:var(--warn)}.FAILED{color:var(--bad)}
.wrap{overflow-x:auto;border:1px solid var(--line);border-radius:10px;background:var(--card)}
table{border-collapse:collapse;width:100%;min-width:560px}
th,td{padding:8px 10px;text-align:right;border-bottom:1px solid var(--line);white-space:nowrap}
th:first-child,td:first-child{text-align:left}
th{font-size:.75rem;text-transform:uppercase;letter-spacing:.03em;color:var(--muted)}
tr:last-child td{border-bottom:none}
"""


def _table(df, with_date):
    if df.empty:
        return '<div class="box muted">No matches.</div>'
    head = (["Date"] if with_date else []) + ["Stock", "Close", "Day %", "Volume x",
                                              "Prev 52w high", "Stop", "Target", "Risk %"]
    out = ['<div class="wrap"><table><tr>' + "".join(f"<th>{h}</th>" for h in head) + "</tr>"]
    for _, r in df.iterrows():
        cells = ([r["date"]] if with_date else []) + [
            r["symbol"], r["close"], "+" + r["gain_pct"], r["vol_x"] + "x",
            r["prior_high"], r["stop"], r["target"], r["risk_pct"]]
        out.append("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in cells) + "</tr>")
    out.append("</table></div>")
    return "".join(out)


def build_page():
    DOCS_DIR.mkdir(exist_ok=True)
    runs = _read(RUNS_CSV, RUN_COLS)
    res = _read(RESULTS_CSV, RESULT_COLS)

    if runs.empty:
        status_html = '<div class="box">No scan has run yet.</div>'
        latest_date = ""
    else:
        last = runs.iloc[-1]
        notes = "<br>".join(html.escape(n) for n in last["notes"].split(" | ") if n)
        status_html = (
            f'<div class="box"><span class="badge {html.escape(last["status"])}">'
            f'{html.escape(last["status"])}</span> '
            f'<span class="muted">last run {html.escape(last["run_time"])}; '
            f'scanned {html.escape(last["scanned"])} of {html.escape(last["total"])} stocks'
            f'{"; data dated " + html.escape(last["data_date"]) if last["data_date"] else ""}'
            f'</span>{"<p class=muted>" + notes + "</p>" if notes else ""}</div>'
        )
        ok = runs[runs["status"] != "FAILED"]
        latest_date = ok.iloc[-1]["data_date"] if not ok.empty else ""

    latest = res[res["date"] == latest_date] if latest_date else res.iloc[0:0]
    older = (res[res["date"] != latest_date].sort_values(["date", "symbol"], ascending=[False, True])
             .head(150))

    page = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Breakout screener</title><style>" + PAGE_CSS + "</style></head><body>"
        "<h1>NSE breakout screener</h1>"
        '<div class="muted">Close above 52-week high, volume 2x or more, up 3% or more, '
        "after a tight 15-day range.</div>"
        + status_html
        + f"<h2>Latest matches{' (' + html.escape(latest_date) + ')' if latest_date else ''}</h2>"
        + _table(latest, False)
        + "<h2>Earlier matches</h2>" + _table(older, True)
        + '<p class="muted">Stop is the top of the old range and target is a rough measured move. '
        "Screen output only, not advice. Check the chart before acting.</p></body></html>"
    )
    (DOCS_DIR / "index.html").write_text(page, encoding="utf-8")


# ---------------------------------------------------------------- main
def run():
    notes = []
    symbols = load_symbols(notes)

    data = fetch_yahoo(symbols)
    missing = [s for s in symbols if s not in data]
    if missing:
        notes.append(f"Yahoo had no data for {len(missing)} symbol(s); tried NSE fallback.")
        data.update(fetch_nse(missing))
        still = [s for s in symbols if s not in data]
        if still:
            notes.append(f"No data from either source: {', '.join(still[:15])}"
                         + (" ..." if len(still) > 15 else ""))

    if not data:
        raise RuntimeError("No price data from Yahoo or NSE.")

    coverage = len(data) / len(symbols)
    latest = max(df.index[-1] for df in data.values())
    fresh = {s: df for s, df in data.items() if df.index[-1] == latest}
    stale = len(data) - len(fresh)
    if stale:
        notes.append(f"{stale} symbol(s) skipped: latest bar older than {latest:%d %b %Y}.")
    if (datetime.now() - latest.to_pydatetime()).days > 4:
        notes.append(f"Latest data is dated {latest:%d %b %Y}, which looks old.")
    status = "OK"
    if coverage < MIN_COVERAGE:
        status = "INCOMPLETE"
        notes.append(f"Only {coverage:.0%} of symbols had usable data.")

    hits = []
    for sym, df in fresh.items():
        res = check(df)
        if res:
            hits.append((sym, res))
    hits.sort(key=lambda x: -x[1]["vol_x"])

    save_run(f"{latest:%Y-%m-%d}", status, len(fresh), len(symbols), notes, hits)
    print(f"{status}: {len(hits)} match(es), {len(fresh)}/{len(symbols)} scanned, data {latest:%d %b %Y}")


if __name__ == "__main__":
    try:
        run()
    except Exception:
        err = traceback.format_exc()
        print(err, file=sys.stderr)
        try:
            save_run("", "FAILED", 0, 0, [err.strip().splitlines()[-1]], [])
        except Exception as e2:
            print(f"Could not write failure status: {e2}", file=sys.stderr)
        sys.exit(1)
