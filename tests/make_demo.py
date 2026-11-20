"""Synthetic market data so the whole pipeline can be tested offline.
Numbers are RANDOM — the demo dashboard shows how the system works, not real signals."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tradehub.universe import BENCHMARKS, GLOBAL, all_symbols  # noqa: E402


def _series(n, start, drift, vol, rng, regimes=True):
    rets = rng.normal(drift, vol, n)
    if regimes:  # inject trend phases so scanners find setups
        for _ in range(4):
            a = rng.integers(0, n - 60)
            rets[a:a + 60] += rng.choice([-1, 1]) * vol * 0.35
    close = start * np.exp(np.cumsum(rets))
    hi = close * (1 + np.abs(rng.normal(0, vol * 0.6, n)))
    lo = close * (1 - np.abs(rng.normal(0, vol * 0.6, n)))
    op = np.clip(close * (1 + rng.normal(0, vol * 0.4, n)), lo, hi)
    volu = rng.lognormal(13, 0.5, n) * (1 + 2 * (np.abs(rets) > 2 * vol))
    return close, hi, lo, op, volu


def build_demo(data_dir: Path, n_days: int = 1500, seed: int = 7):
    rng = np.random.default_rng(seed)
    data_dir.mkdir(parents=True, exist_ok=True)
    idx = pd.bdate_range(end=datetime(2026, 11, 20), periods=n_days)
    out = {}
    for s in all_symbols() + list(BENCHMARKS.values()) + list(GLOBAL.values()):
        start = 25800 if s == "^NSEI" else 15 if s == "^INDIAVIX" else rng.uniform(150, 4000)
        vol = 0.045 if s == "^INDIAVIX" else rng.uniform(0.012, 0.028) if not s.startswith("^") else 0.009
        drift = 0 if s == "^INDIAVIX" else rng.normal(0.0004, 0.0005)
        c, h, l, o, v = _series(n_days, 1.0, drift, vol, rng, regimes=not s.startswith("^"))
        scale = start / c[-1]
        out[s] = pd.DataFrame({"Open": o * scale, "High": h * scale, "Low": l * scale, "Close": c * scale,
                               "Volume": v}, index=idx)
    pd.to_pickle(out, data_dir / "daily_ohlcv.pkl")

    fund = {}
    for s in all_symbols():
        fund[s] = {"marketCap": rng.uniform(5e10, 2e13), "trailingPE": rng.uniform(-5, 90), "forwardPE": rng.uniform(8, 60),
                   "priceToBook": rng.uniform(0.8, 15), "returnOnEquity": rng.uniform(-0.05, 0.35),
                   "returnOnAssets": rng.uniform(0, 0.15), "debtToEquity": rng.uniform(0, 250),
                   "profitMargins": rng.uniform(-0.05, 0.3), "operatingMargins": rng.uniform(0, 0.35),
                   "revenueGrowth": rng.uniform(-0.1, 0.4), "earningsGrowth": rng.uniform(-0.3, 0.6),
                   "dividendYield": rng.uniform(0, 4), "currentRatio": rng.uniform(0.6, 3), "freeCashflow": 0,
                   "heldPercentInsiders": rng.uniform(0, 0.75), "pegRatio": rng.uniform(0.5, 4),
                   "enterpriseToEbitda": rng.uniform(5, 50), "beta": rng.uniform(0.5, 1.6), "longName": s}
    pd.to_pickle(pd.DataFrame.from_dict(fund, orient="index"), data_dir / "fundamentals.pkl")

    # option chain (NIFTY) around 25,800
    spot = 25800.6
    data = []
    for k in range(24000, 27600, 50):
        dist = (k - spot) / 400
        ce_oi = int(rng.uniform(0.5, 1.5) * 4e6 * np.exp(-max(dist, -dist * 3) ** 2 / 6) * (3 if k == 26000 else 1))
        pe_oi = int(rng.uniform(0.5, 1.5) * 4e6 * np.exp(-max(-dist, dist * 3) ** 2 / 6) * (3 if k in (25000, 25400) else 1))
        data.append({"strikePrice": k, "expiryDate": "23-Nov-2026",
                     "CE": {"openInterest": ce_oi, "changeinOpenInterest": int(ce_oi * rng.normal(0.05, 0.1)),
                            "impliedVolatility": 15 + abs(dist), "lastPrice": max(1, spot - k) + 60 * np.exp(-dist ** 2)},
                     "PE": {"openInterest": pe_oi, "changeinOpenInterest": int(pe_oi * rng.normal(0.05, 0.1)),
                            "impliedVolatility": 16 + abs(dist), "lastPrice": max(1, k - spot) + 60 * np.exp(-dist ** 2)}})
    chain = {"records": {"underlyingValue": spot, "expiryDates": ["23-Nov-2026"], "data": data}}
    (data_dir / "oc_NIFTY.json").write_text(json.dumps(chain))

    # F&O bhavcopy (UDiFF columns used by fno.oi_buildup)
    rows = []
    for s in all_symbols()[:180] + ["NIFTY", "BANKNIFTY"]:
        px = rng.uniform(100, 4000)
        chg = rng.normal(0, 0.02)
        for xp in ("2026-11-23", "2026-12-29"):
            oi = rng.uniform(1e5, 5e7)
            rows.append({"FinInstrmTp": "IDF" if s in ("NIFTY", "BANKNIFTY") else "STF", "TckrSymb": s, "XpryDt": xp,
                         "ClsPric": px * (1 + chg), "PrvsClsgPric": px, "UndrlygPric": px * (1 + chg),
                         "OpnIntrst": oi, "ChngInOpnIntrst": oi * rng.normal(0.02, 0.08), "TtlTradgVol": rng.uniform(1e3, 1e5),
                         "NewBrdLotQty": int(rng.choice([75, 150, 300, 500, 1000, 1500]))})
    pd.DataFrame(rows).to_csv(data_dir / f"fo_bhav_{datetime.now():%Y%m%d}.csv", index=False)

    hist = pd.DataFrame({"date": [d.strftime("%d-%b-%Y") for d in pd.bdate_range(end="2026-11-20", periods=8)],
                         "fii": rng.normal(6000, 5000, 8).round(), "dii": rng.normal(-2000, 2500, 8).round()})
    hist.to_csv(data_dir / "fii_dii_history.csv", index=False)
    (data_dir / "fno_ban.csv").write_text("Securities in Ban\n1,DEMOSTOCK\n")
    news = [{"title": "DEMO: Banks rally as FIIs extend buying streak; HDFC Bank, Axis Bank surge", "link": "#", "source": "demo", "published": "", "summary": ""},
            {"title": "DEMO: Tata Steel falls on EU anti-dumping duty concerns", "link": "#", "source": "demo", "published": "", "summary": ""},
            {"title": "DEMO: RBI expected to hike repo rate in December as inflation breaches band", "link": "#", "source": "demo", "published": "", "summary": ""}]
    (data_dir / "news.json").write_text(json.dumps(news))
    build_ipo_fixtures(data_dir)
    build_market_fixtures(data_dir)
    print(f"Demo data written to {data_dir}")


if __name__ == "__main__":
    build_demo(Path(__file__).resolve().parents[1] / "data")


# ---------------------------------------------------------------- IPO fixtures (fictional companies)
IPO_GMP_HTML = """<html><body><h2>Latest IPO GMP</h2><table>
<thead><tr><th>IPO NAME</th><th>IPO GMP</th><th>TREND</th><th>PRICE BAND</th><th>EST. LISTING</th><th>DATE</th><th>TYPE</th><th>STATUS</th><th>LAST UPDATED</th></tr></thead><tbody>
<tr><td><a href="https://demo.local/alpha-agro-ipo/">Alpha Agro Sciences IPO</a></td><td>+₹38</td><td>↑</td><td>₹259 to ₹272</td><td>₹310 (13.97%)</td><td>19 to 23 Nov</td><td>Mainboard</td><td>Open</td><td>20 Nov 2026</td></tr>
<tr><td><a href="https://demo.local/beta-power-ipo/">Beta Power Grid IPO</a></td><td>+₹1</td><td>→</td><td>₹129 to ₹136</td><td>₹137 (0.74%)</td><td>19 to 23 Nov</td><td>Mainboard</td><td>Open</td><td>20 Nov 2026</td></tr>
<tr><td><a href="https://demo.local/gamma-rentals-ipo/">Gamma Rentals IPO</a></td><td>+₹67</td><td>→</td><td>₹232 to ₹245</td><td>₹312 (27.35%)</td><td>19 to 23 Nov</td><td>NSE Emerge</td><td>Open</td><td>20 Nov 2026</td></tr>
<tr><td><a href="https://demo.local/delta-foods-ipo/">Delta Foods IPO</a></td><td>₹0</td><td>→</td><td>₹130 to ₹142</td><td>₹142</td><td>25 to 27 Nov</td><td>Mainboard</td><td>Upcoming</td><td>20 Nov 2026</td></tr>
</tbody></table>
<h2>IPO GMP vs Listing Performance</h2><table><thead><tr><th>IPO Name</th><th>Type</th><th>Issue Price</th><th>GMP</th><th>Listing Price</th></tr></thead><tbody>
<tr><td>Old One IPO</td><td>Mainboard</td><td>₹100</td><td>₹20</td><td>₹118</td></tr>
<tr><td>Old Two IPO</td><td>SME</td><td>₹50</td><td>₹25</td><td>₹62</td></tr>
<tr><td>Old Three IPO</td><td>Mainboard</td><td>₹300</td><td>₹15</td><td>₹290</td></tr>
<tr><td>Old Four IPO</td><td>Mainboard</td><td>₹500</td><td>₹60</td><td>₹570</td></tr>
<tr><td>Old Five IPO</td><td>SME</td><td>₹80</td><td>₹40</td><td>₹95</td></tr>
</tbody></table></body></html>"""


def _detail(kpis, fin_rows, sub_rows, extra=""):
    k = "".join(f"<tr><td>{a}</td><td>{b}</td></tr>" for a, b in kpis)
    f = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in fin_rows)
    s = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in sub_rows)
    return (f"<html><body><p>{extra}</p><h3>Financial Information (₹ in Crore)</h3><table><thead><tr><th>Period</th>"
            f"<th>31 Mar 2024</th><th>31 Mar 2025</th><th>31 Mar 2026</th></tr></thead><tbody>{f}</tbody></table>"
            f"<h3>KPI</h3><table><thead><tr><th>KPI</th><th>Values</th></tr></thead><tbody>{k}</tbody></table>"
            f"<h3>Subscription Status</h3><table><thead><tr><th>Category</th><th>Subscription (times)</th></tr></thead><tbody>{s}</tbody></table></body></html>")


def build_ipo_fixtures(data_dir: Path):
    import re as _re
    d = data_dir / "ipo"
    d.mkdir(parents=True, exist_ok=True)
    (d / "gmp_table.html").write_text(IPO_GMP_HTML, encoding="utf-8")
    pages = {
        "https://demo.local/alpha-agro-ipo/": _detail(
            [("ROE:", "24.5%"), ("ROCE:", "27.1%"), ("Debt/Equity:", "0.35"), ("P/E (Post IPO):", "22.4"),
             ("EBITDA Margin:", "18.2%"), ("PAT Margin:", "11.4%"), ("Promoter holding post issue", "68%")],
            [("Revenue", "1,820", "2,240", "2,760"), ("Profit After Tax", "190", "248", "315"),
             ("Net Worth", "980", "1,190", "1,450"), ("Total Borrowing", "520", "470", "510")],
            [("QIB", "62.4"), ("NII", "28.1"), ("Retail", "9.6"), ("Total", "31.2")],
            "Issue size ₹455 crore. Fresh issue of ₹300 crore and offer for sale of ₹155 crore. Lot size 55 shares. "
            "Proceeds for capital expenditure on a new plant."),
        "https://demo.local/beta-power-ipo/": _detail(
            [("ROE:", "11.0%"), ("ROCE:", "12.5%"), ("Debt/Equity:", "1.4"), ("P/E (Post IPO):", "31.0"),
             ("PAT Margin:", "6.1%")],
            [("Revenue", "4,100", "4,350", "4,500"), ("Profit After Tax", "240", "260", "275"),
             ("Net Worth", "1,800", "1,950", "2,100"), ("Total Borrowing", "2,700", "2,800", "2,900")],
            [("QIB", "1.2"), ("NII", "0.8"), ("Retail", "1.1"), ("Total", "1.05")],
            "Issue size ₹1,200 crore. Entirely an offer for sale of ₹1,200 crore by the parent. Lot size 110 shares."),
        "https://demo.local/gamma-rentals-ipo/": _detail(
            [("ROE:", "38.0%"), ("ROCE:", "29.0%"), ("Debt/Equity:", "0.9"), ("P/E (Post IPO):", "17.5")],
            [("Revenue", "22", "41", "88"), ("Profit After Tax", "1.2", "4.0", "16.5"),
             ("Net Worth", "15", "20", "45"), ("Total Borrowing", "12", "18", "40")],
            [("QIB", "88.0"), ("NII", "240.0"), ("Retail", "120.0"), ("Total", "142.0")],
            "Issue size ₹49 crore. Fresh capital only. Lot size 600 shares."),
        "https://demo.local/delta-foods-ipo/": "<html><body><p>Details awaited.</p></body></html>",
    }
    for url, html in pages.items():
        key = "detail_" + _re.sub(r"[^a-z0-9]+", "_", url.lower())[-80:]
        (d / f"{key}.html").write_text(html, encoding="utf-8")


# ---------------------------------------------------------------- commodities / forex / crypto fixtures
DEMO_COINS = [("bitcoin", "btc", "Bitcoin", 98000), ("ethereum", "eth", "Ethereum", 3600), ("solana", "sol", "Solana", 210),
              ("ripple", "xrp", "XRP", 2.4), ("binancecoin", "bnb", "BNB", 720), ("cardano", "ada", "Cardano", 0.9),
              ("chainlink", "link", "Chainlink", 24), ("avalanche-2", "avax", "Avalanche", 42), ("aave", "aave", "Aave", 310),
              ("uniswap", "uni", "Uniswap", 14), ("hyperliquid", "hype", "Hyperliquid", 28), ("demo-new", "dnew", "Demo New Chain", 1.2),
              ("tether", "usdt", "Tether", 1.0)]


def build_market_fixtures(data_dir: Path, seed: int = 11):
    import json as _j
    from tradehub.markets import COMMODITIES, FX
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end=datetime(2026, 11, 20), periods=600)
    ohlcv = pd.read_pickle(data_dir / "daily_ohlcv.pkl")
    tick = [v[0] for v in COMMODITIES.values()] + [v[0] for v in FX.values()] + [f"{c[1].upper()}-USD" for c in DEMO_COINS] + ["DX-Y.NYB", "^TNX"]
    start = {"GC=F": 3585, "SI=F": 44, "CL=F": 84, "BZ=F": 88, "NG=F": 3.9, "HG=F": 5.1, "INR=X": 92.66, "EURINR=X": 101.2,
             "GBPINR=X": 118.4, "JPYINR=X": 0.61, "EURUSD=X": 1.092, "GBPUSD=X": 1.277, "JPY=X": 151.5,
             "DX-Y.NYB": 100.4, "^TNX": 4.35}
    for c in DEMO_COINS:
        start[f"{c[1].upper()}-USD"] = c[3]
    for t in list(start):                      # rescale series that already exist (e.g. global cues)
        if t in ohlcv:
            k = start[t] / ohlcv[t]["Close"].iloc[-1]
            ohlcv[t][["Open", "High", "Low", "Close"]] *= k
    for t in tick:
        if t in ohlcv:
            continue
        fx = t.endswith("=X")
        vol = 0.004 if fx else rng.uniform(0.012, 0.035)
        c, h, l, o, v = _series(len(idx), 1.0, rng.normal(0.0003, 0.0004), vol, rng)
        k = start.get(t, rng.uniform(5, 500)) / c[-1]
        ohlcv[t] = pd.DataFrame({"Open": o * k, "High": h * k, "Low": l * k, "Close": c * k, "Volume": 0 if fx else v}, index=idx)
    pd.to_pickle(ohlcv, data_dir / "daily_ohlcv.pkl")
    md = data_dir / "markets"
    md.mkdir(parents=True, exist_ok=True)
    coins = []
    for i, (cid, sym, name, px) in enumerate(DEMO_COINS):
        mcap = px * rng.uniform(1e8, 2e10) * (20 if cid == "bitcoin" else 1)
        coins.append({"id": cid, "symbol": sym, "name": name, "current_price": px, "market_cap": mcap,
                      "market_cap_rank": i + 1 if cid != "demo-new" else 240, "fully_diluted_valuation": mcap * rng.choice([1.0, 1.2, 4.0]),
                      "total_volume": mcap * rng.uniform(0.01, 0.2), "price_change_percentage_24h": rng.normal(0, 3),
                      "price_change_percentage_7d_in_currency": rng.normal(0, 8), "price_change_percentage_30d_in_currency": rng.normal(2, 15),
                      "price_change_percentage_200d_in_currency": rng.normal(10, 40), "price_change_percentage_1y_in_currency": rng.normal(20, 60),
                      "circulating_supply": 1e9 * rng.uniform(0.2, 1), "total_supply": 1e9, "max_supply": 1e9,
                      "ath_change_percentage": -rng.uniform(5, 90), "ath_date": "2026-09-01T00:00:00Z" if cid == "demo-new" else "2025-03-01T00:00:00Z",
                      "atl_date": "2026-07-01T00:00:00Z" if cid == "demo-new" else "2022-11-01T00:00:00Z", "last_updated": "2026-11-20T17:00:00Z"})
    (md / "cg_markets.json").write_text(_j.dumps(coins))
    (md / "cg_trending.json").write_text(_j.dumps({"coins": [{"item": {"id": "solana"}}, {"item": {"id": "hyperliquid"}}]}))
    (md / "cg_global.json").write_text(_j.dumps({"data": {"market_cap_percentage": {"btc": 58.2}, "market_cap_change_percentage_24h_usd": -1.4,
                                                         "total_market_cap": {"usd": 3.41e12}}}))
    (md / "fng.json").write_text(_j.dumps({"data": [{"value": str(v), "value_classification": "Fear" if v < 45 else "Neutral"} for v in (38, 41, 44, 47, 52, 50, 49, 46)]}))
    (md / "llama_protocols.json").write_text(_j.dumps([{"gecko_id": "aave", "tvl": 3.2e10, "change_7d": 4.0, "category": "Lending"},
                                                       {"gecko_id": "uniswap", "tvl": 5.1e9, "change_7d": -2.0, "category": "Dexes"},
                                                       {"gecko_id": "hyperliquid", "tvl": 2.0e9, "change_7d": 12.0, "category": "Derivatives"}]))
    (md / "llama_fees.json").write_text(_j.dumps({"protocols": [{"gecko_id": "aave", "name": "Aave", "total30d": 9.5e7, "change_1m": 12},
                                                                {"gecko_id": "uniswap", "name": "Uniswap", "total30d": 8.0e7, "change_1m": -5},
                                                                {"gecko_id": "hyperliquid", "name": "Hyperliquid", "total30d": 1.1e8, "change_1m": 30}]}))
    # CFTC positioning
    rows = []
    dates = pd.date_range(end="2026-11-17", periods=60, freq="7D")
    for name, (_, _, _, _, keys, _) in COMMODITIES.items():
        base = rng.uniform(-10, 30)
        for j, d_ in enumerate(dates):
            oi = 500000
            net = (base + 0.3 * j + rng.normal(0, 3)) / 100 * oi
            rows.append({"Market_and_Exchange_Names": keys[0] + " (DEMO)", "Report_Date_as_YYYY-MM-DD": d_.strftime("%Y-%m-%d"),
                         "Open_Interest_All": oi, "M_Money_Positions_Long_All": max(net, 0) + 50000,
                         "M_Money_Positions_Short_All": max(-net, 0) + 50000, "date": d_})
    pd.DataFrame(rows).to_pickle(md / "cot.pkl")
