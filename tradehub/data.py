"""Market data layer.

Sources
- Yahoo Finance via `yfinance` (free; EOD and ~15-min delayed intraday) — default.
- NSE public JSON endpoints (option chain, FII/DII, F&O ban list, bhavcopy) — needs
  a browser-like session; NSE rate-limits, so we cache aggressively.
- Zerodha Kite Connect (paid API, real-time) — see broker.py; enable with data.source: kite.

Everything is cached under data/ so re-runs are fast and work offline.
"""
from __future__ import annotations

import io
import json
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from .universe import yahoo

NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}


class DataStore:
    def __init__(self, cfg: dict, offline: bool = False):
        self.cfg = cfg
        self.dir = Path(cfg["data"].get("cache_dir", "data"))
        self.dir.mkdir(parents=True, exist_ok=True)
        self.cache_hours = cfg["data"].get("cache_hours", 6)
        self.offline = offline
        self._nse = None

    # ---------------- cache helpers ----------------
    def _fresh(self, path: Path, session: bool = True) -> bool:
        """Cache is reused only if written after the last market close (never across sessions).
        During market hours it is also capped at cache_hours so intraday re-runs pick up new candles."""
        if not path.exists():
            return False
        if self.offline:
            return True
        mtime = datetime.fromtimestamp(path.stat().st_mtime)
        if session:
            from .freshness import last_close_dt, expected_session
            if mtime < last_close_dt():
                return False
            _, live = expected_session()
            if live and datetime.now() - mtime > timedelta(minutes=30):
                return False
            return True
        return datetime.now() - mtime < timedelta(hours=self.cache_hours)

    # ---------------- price history ----------------
    def history(self, symbols: list[str], days: int | None = None, force: bool = False) -> dict[str, pd.DataFrame]:
        """Daily OHLCV for many symbols -> {symbol: DataFrame[Open,High,Low,Close,Volume]}."""
        days = days or self.cfg["data"].get("history_days", 400)
        path = self.dir / "daily_ohlcv.pkl"
        cached: dict[str, pd.DataFrame] = {}
        if path.exists():
            try:
                cached = pd.read_pickle(path)
            except Exception:
                cached = {}
        if not force and self._fresh(path) and all(s in cached for s in symbols):
            return {s: cached[s] for s in symbols}
        if self.offline:
            return {s: cached[s] for s in symbols if s in cached}

        if self.cfg["data"].get("source") == "kite":
            from .broker import KiteBroker
            fresh = KiteBroker(self.cfg).history(symbols, days)
        else:
            fresh = self._yf_download(symbols, days)
        fresh = self._patch_from_nse(fresh, symbols)
        cached.update(fresh)
        pd.to_pickle(cached, path)
        return {s: cached[s] for s in symbols if s in cached}

    def _patch_from_nse(self, data: dict, symbols: list) -> dict:
        """Yahoo sometimes lacks the latest session for some NSE stocks. Fill missing daily bars from NSE's own
        end-of-day file (sec_bhavdata_full), the same archive the smart-money module uses."""
        nse = [s for s in symbols if s in data and len(data[s]) and yahoo(s).endswith(".NS")]
        if not nse:
            return data
        newest = max(data[s].index[-1] for s in nse)
        behind = [s for s in nse if data[s].index[-1] < newest]
        if not behind:
            return data
        try:
            from .smartmoney import ARCH, Archive
            import io
            ar = Archive(self.cfg["data"].get("cache_dir", "data"), offline=self.offline)
            dates = sorted({d for s in behind for d in pd.bdate_range(data[s].index[-1] + pd.Timedelta(days=1), newest)})
            patched = 0
            for d in dates:
                t = ar.get(f"{ARCH}/products/content/sec_bhavdata_full_{d:%d%m%Y}.csv", f"deliv_{d:%Y%m%d}.csv")
                if not t:
                    continue
                b = pd.read_csv(io.StringIO(t))
                b.columns = [c.strip() for c in b.columns]
                b = b[b["SERIES"].astype(str).str.strip().isin(["EQ", "BE"])]
                b["SYMBOL"] = b["SYMBOL"].astype(str).str.strip()
                b = b.set_index("SYMBOL")
                for s in behind:
                    if s in b.index and data[s].index[-1] < d:
                        r = b.loc[s]
                        if isinstance(r, pd.DataFrame):
                            r = r.iloc[0]
                        g = lambda c: float(str(r[c]).strip().replace(",", ""))
                        row = pd.DataFrame([{"Open": g("OPEN_PRICE"), "High": g("HIGH_PRICE"), "Low": g("LOW_PRICE"),
                                             "Close": g("CLOSE_PRICE"), "Volume": g("TTL_TRD_QNTY")}],
                                           index=pd.DatetimeIndex([d], name=data[s].index.name))
                        data[s] = pd.concat([data[s], row])
                        patched += 1
            if patched:
                print(f"  · filled {patched} missing daily bars from NSE's end-of-day file")
        except Exception as e:
            print(f"  ! NSE end-of-day patch failed: {e}")
        return data

    def _yf_download(self, symbols, days):
        """Batch download, then retry (smaller, slower batches) any symbol that came back missing or a session behind.
        Yahoo rate-limits shared cloud IPs, which otherwise leaves some stocks a day stale."""
        import time
        out = self._yf_batch(symbols, days, 50, True)
        for attempt in range(2):
            lasts = pd.Series({s: d.index[-1] for s, d in out.items() if len(d)})
            if lasts.empty:
                break
            newest = lasts.max()
            redo = [s for s in symbols if s not in out or out[s].index[-1] < newest]
            if not redo:
                break
            print(f"  · retrying {len(redo)} symbols missing the {newest:%d %b} session (attempt {attempt + 1})")
            time.sleep(4 + 6 * attempt)
            got = self._yf_batch(redo, days, 10, False)
            for s, d in got.items():
                if s not in out or d.index[-1] >= out[s].index[-1]:
                    out[s] = d
        return out

    def _yf_batch(self, symbols, days, size, threads):
        import time
        import yfinance as yf
        out = {}
        tickers = {s: yahoo(s) for s in symbols}
        chunks = [symbols[i:i + size] for i in range(0, len(symbols), size)]
        for chunk in chunks:
            if not threads:
                time.sleep(1.5)
            yt = [tickers[s] for s in chunk]
            try:
                df = yf.download(yt, period=f"{days}d", interval="1d", group_by="ticker",
                                 auto_adjust=True, progress=False, threads=threads)
            except Exception as e:  # network hiccup: keep going
                print(f"  ! download failed for chunk: {e}")
                continue
            for s in chunk:
                t = tickers[s]
                try:
                    sub = df[t] if isinstance(df.columns, pd.MultiIndex) else df
                    sub = sub[["Open", "High", "Low", "Close", "Volume"]].dropna()
                    if len(sub) > 30:
                        out[s] = sub
                except Exception:
                    pass
            time.sleep(1)
        return out

    def intraday(self, symbol: str, interval: str = "5m", days: int = 5) -> pd.DataFrame:
        import yfinance as yf
        df = yf.download(yahoo(symbol), period=f"{days}d", interval=interval, auto_adjust=True, progress=False)
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        return df

    # ---------------- NSE endpoints ----------------
    def _nse_session(self):
        if self._nse is None:
            import requests
            s = requests.Session()
            s.headers.update(NSE_HEADERS)
            s.get("https://www.nseindia.com", timeout=10)  # sets cookies
            self._nse = s
        return self._nse

    def _nse_json(self, url: str, cache_name: str):
        path = self.dir / f"{cache_name}.json"
        if self._fresh(path):
            return json.loads(path.read_text())
        if self.offline:
            return None
        try:
            r = self._nse_session().get(url, timeout=15)
            r.raise_for_status()
            data = r.json()
            path.write_text(json.dumps(data))
            return data
        except Exception as e:
            print(f"  ! NSE fetch failed ({cache_name}): {e}")
            return json.loads(path.read_text()) if path.exists() else None

    def option_chain(self, index: str = "NIFTY"):
        return self._nse_json(f"https://www.nseindia.com/api/option-chain-indices?symbol={index}",
                              f"oc_{index}")

    def stock_option_chain(self, symbol: str):
        return self._nse_json(f"https://www.nseindia.com/api/option-chain-equities?symbol={symbol}",
                              f"oc_{symbol}")

    def fii_dii(self):
        raw = self._nse_json("https://www.nseindia.com/api/fiidiiTradeReact", "fii_dii")
        if raw:
            return raw
        # Fallback when NSE is unreachable: state/flows_today.json, same shape as NSE's payload, e.g.
        # [{"category":"FII/FPI","date":"02-Dec-2026","netValue":"-1234.5"},{"category":"DII","date":"02-Dec-2026","netValue":"987"}]
        # The cloud refresh fills it from the provisional figures NSE publishes each evening.
        f = Path("state/flows_today.json")
        if f.exists() and not self.offline:
            try:
                rows = json.loads(f.read_text())
                print("  · FII/DII from state/flows_today.json (NSE unreachable)")
                return rows
            except Exception as e:
                print(f"  ! bad state/flows_today.json: {e}")
        return None

    def fno_ban(self) -> list[str]:
        path = self.dir / "fno_ban.csv"
        if self._fresh(path):
            return [x for x in path.read_text().split() if x.isupper()]
        if self.offline:
            return []
        try:
            r = self._nse_session().get("https://nsearchives.nseindia.com/content/fo/fo_secban.csv", timeout=15)
            path.write_text(r.text)
            lines = r.text.strip().splitlines()[1:]
            return [ln.split(",")[-1].strip() for ln in lines if ln.strip()]
        except Exception as e:
            print(f"  ! ban list failed: {e}")
            return []

    def fno_bhavcopy(self, date: datetime) -> pd.DataFrame | None:
        """NSE UDiFF F&O bhavcopy for a date -> DataFrame (futures + options)."""
        tag = date.strftime("%Y%m%d")
        path = self.dir / f"fo_bhav_{tag}.csv"
        if path.exists():
            return pd.read_csv(path)
        if self.offline:
            return None
        url = (f"https://nsearchives.nseindia.com/content/fo/"
               f"BhavCopy_NSE_FO_0_0_0_{tag}_F_0000.csv.zip")
        try:
            r = self._nse_session().get(url, timeout=20)
            if r.status_code != 200:
                return None
            with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                df = pd.read_csv(z.open(z.namelist()[0]))
            df.to_csv(path, index=False)
            return df
        except Exception:
            return None

    def last_two_bhavcopies(self):
        """Most recent two available trading-day F&O bhavcopies (for OI change)."""
        found = []
        d = datetime.now()
        for _ in range(12):
            if d.weekday() < 5:
                df = self.fno_bhavcopy(d)
                if df is not None and len(df):
                    found.append((d, df))
                    if len(found) == 2:
                        break
            d -= timedelta(days=1)
        return found

    # ---------------- fundamentals ----------------
    def fundamentals(self, symbols: list[str]) -> pd.DataFrame:
        path = self.dir / "fundamentals.pkl"
        if path.exists():
            age = datetime.now() - datetime.fromtimestamp(path.stat().st_mtime)
            if age < timedelta(days=7) or self.offline:
                df = pd.read_pickle(path)
                if self.offline or set(symbols) <= set(df.index):
                    return df.loc[[s for s in symbols if s in df.index]]
        if self.offline:
            return pd.DataFrame()
        import yfinance as yf
        rows = {}
        keys = ["marketCap", "trailingPE", "forwardPE", "priceToBook", "returnOnEquity", "returnOnAssets",
                "debtToEquity", "profitMargins", "operatingMargins", "revenueGrowth", "earningsGrowth",
                "dividendYield", "currentRatio", "freeCashflow", "heldPercentInsiders", "pegRatio",
                "enterpriseToEbitda", "beta", "longName"]
        for i, s in enumerate(symbols):
            try:
                info = yf.Ticker(yahoo(s)).info
                rows[s] = {k: info.get(k) for k in keys}
            except Exception:
                continue
            if i % 20 == 19:
                time.sleep(2)
        df = pd.DataFrame.from_dict(rows, orient="index")
        pd.to_pickle(df, path)
        return df

    # ---------------- news ----------------
    def news(self, feeds: list[str]) -> list[dict]:
        path = self.dir / "news.json"
        if path.exists() and (self.offline or datetime.now() - datetime.fromtimestamp(path.stat().st_mtime)
                              < timedelta(minutes=60)):
            return json.loads(path.read_text())
        if self.offline:
            return []
        import feedparser
        items = []
        for url in feeds:
            try:
                f = feedparser.parse(url)
                for e in f.entries[:40]:
                    items.append({"title": e.get("title", ""), "link": e.get("link", ""),
                                  "published": e.get("published", ""), "source": f.feed.get("title", url),
                                  "summary": e.get("summary", "")[:400]})
            except Exception:
                continue
        path.write_text(json.dumps(items))
        return items
