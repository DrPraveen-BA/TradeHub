"""Commodities, Forex and Crypto research — every number has a live source and an "as of" date.

COMMODITIES  (prices: Yahoo futures; positioning: CFTC Commitments of Traders; news: Google News RSS)
  For each commodity: 12-strategy technical verdict (swing + long-term), "smart money" positioning
  (CFTC managed-money net position, its 1-year percentile and 4-week change), news sentiment from the
  last 48 h, macro drivers (US dollar index, US 10-year yield), INR parity price, and whether it trades
  on MCX. Composite score → verdict. Extreme positioning is treated as a contrarian warning.

FOREX  (only what Indian residents may legally trade: exchange-traded currency derivatives on NSE/BSE/MSE)
  USD/INR, EUR/INR, GBP/INR, JPY/INR and the crosses EUR/USD, GBP/USD, USD/JPY. Offshore/spot forex
  apps are illegal under FEMA (see the RBI Alert List). Technical verdict + dollar index + crude + FII
  flows (for INR) + central-bank news, with NSE lot sizes and risk per lot in ₹.

CRYPTO  (CoinGecko markets, trending & global data; DefiLlama TVL and fees; alternative.me Fear & Greed)
  Top coins by market cap scored on momentum vs BTC, trend, liquidity, fundamentals (protocol fees and
  TVL growth where they exist), and tokenomics (float, FDV/market-cap dilution) — with red flags.
  Buckets: performing well · weak · emerging (rank 100–500 with real usage) · newly listed · trending.
  India: 30% tax on gains + 1% TDS, no loss set-off; use FIU-registered exchanges.
"""
from __future__ import annotations

import io
import json
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from . import news as newsmod
from . import strategies

UA = {"User-Agent": "Mozilla/5.0 TradeHub/1.0", "Accept": "application/json"}

COMMODITIES = {
    # name: (yahoo, MCX symbol or None, INR unit, converter($ price, usdinr) -> ₹, CFTC name keywords, news query)
    "Gold": ("GC=F", "GOLD", "₹/10 g", lambda p, r: p * r / 31.1035 * 10, ["GOLD - COMMODITY EXCHANGE"], "gold price"),
    "Silver": ("SI=F", "SILVER", "₹/kg", lambda p, r: p * r / 31.1035 * 1000, ["SILVER - COMMODITY EXCHANGE"], "silver price"),
    "Crude oil (WTI)": ("CL=F", "CRUDEOIL", "₹/bbl", lambda p, r: p * r, ["CRUDE OIL, LIGHT SWEET", "WTI-PHYSICAL"], "crude oil price"),
    "Brent crude": ("BZ=F", None, "₹/bbl", lambda p, r: p * r, ["BRENT"], "brent crude"),
    "Natural gas": ("NG=F", "NATURALGAS", "₹/mmBtu", lambda p, r: p * r, ["NAT GAS NYME", "NATURAL GAS (NYME)", "HENRY HUB"], "natural gas price"),
    "Copper": ("HG=F", "COPPER", "₹/kg", lambda p, r: p * r * 2.20462, ["COPPER- #1", "COPPER #1"], "copper price demand"),
    "Aluminium": ("ALI=F", "ALUMINIUM", "₹/kg", lambda p, r: p * r / 1000, ["ALUMINUM"], "aluminium price"),
    "Platinum": ("PL=F", None, "₹/10 g", lambda p, r: p * r / 31.1035 * 10, ["PLATINUM"], "platinum price"),
    "Palladium": ("PA=F", None, "₹/10 g", lambda p, r: p * r / 31.1035 * 10, ["PALLADIUM"], "palladium price"),
    "Cotton": ("CT=F", "COTTON", "US¢/lb", None, ["COTTON NO. 2"], "cotton price"),
    "Wheat": ("ZW=F", None, "US¢/bu", None, ["WHEAT-SRW", "WHEAT - CHICAGO"], "wheat price"),
    "Corn": ("ZC=F", None, "US¢/bu", None, ["CORN - CHICAGO"], "corn price"),
    "Soybeans": ("ZS=F", None, "US¢/bu", None, ["SOYBEANS - CHICAGO"], "soybean price"),
    "Sugar": ("SB=F", None, "US¢/lb", None, ["SUGAR NO. 11"], "sugar price"),
    "Coffee": ("KC=F", None, "US¢/lb", None, ["COFFEE C"], "coffee price"),
}

FX = {
    # pair: (yahoo, legal-in-India, NSE lot units, quote currency, news query)
    "USD/INR": ("INR=X", True, 1000, "INR", "rupee dollar RBI"),
    "EUR/INR": ("EURINR=X", True, 1000, "INR", "euro rupee"),
    "GBP/INR": ("GBPINR=X", True, 1000, "INR", "pound rupee"),
    "JPY/INR": ("JPYINR=X", True, 100000, "INR", "yen rupee"),
    "EUR/USD": ("EURUSD=X", True, 1000, "USD", "EUR/USD ECB Fed"),
    "GBP/USD": ("GBPUSD=X", True, 1000, "USD", "GBP/USD Bank of England"),
    "USD/JPY": ("JPY=X", True, 1000, "JPY", "USD/JPY Bank of Japan"),
}

STABLE = {"usdt", "usdc", "dai", "fdusd", "tusd", "usde", "usds", "pyusd", "usdd", "frax", "busd", "gusd", "lusd",
          "usd1", "rlusd", "susde", "eurc", "usdb", "usdx", "bfusd"}
WRAPPED_HINT = ("wrapped", "staked", "bridged", "liquid staked", "restaked", "wbtc", "steth", "weth")


# ======================================================================= helpers
def _get_json(url, params=None, headers=None, tries=2):
    import requests
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers={**UA, **(headers or {})}, timeout=25)
            if r.status_code == 429 and i + 1 < tries:
                time.sleep(15)
                continue
            r.raise_for_status()
            return r.json()
        except Exception as e:
            err = e
    print(f"  ! fetch failed {url}: {err}")
    return None


def _cache(name, fn, max_age_h, offline):
    p = Path("data") / "markets" / f"{name}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists() and (offline or datetime.now() - datetime.fromtimestamp(p.stat().st_mtime) < timedelta(hours=max_age_h)):
        return json.loads(p.read_text())
    if offline:
        return None
    data = fn()
    if data is not None:
        p.write_text(json.dumps(data))
    elif p.exists():
        return json.loads(p.read_text())
    return data


def news_for(query: str, offline: bool, hours=48, n=6) -> tuple[float | None, list[dict]]:
    def fetch():
        import feedparser
        from urllib.parse import quote
        f = feedparser.parse(f"https://news.google.com/rss/search?q={quote(query)}+when:2d&hl=en-IN&gl=IN&ceid=IN:en")
        return [{"title": e.get("title", ""), "link": e.get("link", ""), "published": e.get("published", ""),
                 "source": (e.get("source") or {}).get("title", "")} for e in f.entries[:25]]
    items = _cache("news_" + "".join(ch for ch in query if ch.isalnum())[:40], fetch, 3, offline) or []
    cutoff = datetime.utcnow() - timedelta(hours=hours)
    keep = []
    for it in items:
        try:
            ts = pd.to_datetime(it["published"], utc=True).tz_convert(None)
            if ts < cutoff:
                continue
        except Exception:
            pass
        it["sentiment"] = newsmod.score_text(it["title"])
        keep.append(it)
    if not keep:
        return None, []
    return round(float(np.mean([k["sentiment"] for k in keep])), 2), keep[:n]


def _verdict(score):
    return ("STRONG BUY" if score >= 50 else "BUY" if score >= 20 else "NEUTRAL — WAIT" if score > -20 else
            "SELL" if score > -50 else "STRONG SELL")


# ======================================================================= CFTC positioning
def cot_table(offline: bool) -> pd.DataFrame | None:
    """Disaggregated futures-only COT, current + previous year (weekly, released Fridays)."""
    p = Path("data") / "markets" / "cot.pkl"
    if p.exists() and (offline or datetime.now() - datetime.fromtimestamp(p.stat().st_mtime) < timedelta(hours=24)):
        return pd.read_pickle(p)
    if offline:
        return None
    import requests
    frames = []
    yr = datetime.now().year
    for y in (yr - 1, yr):
        try:
            r = requests.get(f"https://www.cftc.gov/files/dea/history/fut_disagg_txt_{y}.zip", headers=UA, timeout=60)
            r.raise_for_status()
            with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                frames.append(pd.read_csv(z.open(z.namelist()[0]), low_memory=False))
        except Exception as e:
            print(f"  ! CFTC {y} download failed: {e}")
    if not frames:
        return pd.read_pickle(p) if p.exists() else None
    df = pd.concat(frames, ignore_index=True)
    keep = ["Market_and_Exchange_Names", "Report_Date_as_YYYY-MM-DD", "Open_Interest_All",
            "M_Money_Positions_Long_All", "M_Money_Positions_Short_All"]
    df = df[[c for c in keep if c in df.columns]].copy()
    df["date"] = pd.to_datetime(df["Report_Date_as_YYYY-MM-DD"])
    df.to_pickle(p)
    return df


def cot_signal(cot: pd.DataFrame | None, keys: list[str]) -> dict | None:
    if cot is None or cot.empty:
        return None
    names = cot["Market_and_Exchange_Names"].str.upper()
    m = cot[names.apply(lambda n: any(k.upper() in n for k in keys))]
    if m.empty:
        return None
    top = m.groupby("Market_and_Exchange_Names")["Open_Interest_All"].max().idxmax()   # most liquid contract
    s = m[m["Market_and_Exchange_Names"] == top].sort_values("date")
    net = (s["M_Money_Positions_Long_All"] - s["M_Money_Positions_Short_All"]) / s["Open_Interest_All"] * 100
    last = net.tail(52)
    pct = float((last <= last.iloc[-1]).mean() * 100)
    chg4 = float(net.iloc[-1] - net.iloc[-5]) if len(net) > 5 else 0.0
    # rising net longs = demand building (+); extreme crowding (>90th / <10th pct) = contrarian caution
    sig = np.clip(chg4 / 5, -1, 1) * 0.7 + (-0.3 if pct > 90 else 0.3 if pct < 10 else 0)
    return {"net_pct_oi": round(float(net.iloc[-1]), 1), "pctile_1y": round(pct), "chg_4w": round(chg4, 1),
            "signal": round(float(sig), 2), "as_of": s["date"].iloc[-1].date().isoformat(), "market": top.title()}


# ======================================================================= COMMODITIES
def commodities(cfg, store, fr, demo=False, offline=False) -> dict:
    tick = [v[0] for v in COMMODITIES.values()] + ["INR=X", "DX-Y.NYB", "^TNX"]
    data = store.history(tick, days=400)
    usdinr = float(data["INR=X"]["Close"].iloc[-1]) if "INR=X" in data else None
    dxy = data.get("DX-Y.NYB")
    dxy_trend = float(dxy["Close"].iloc[-1] / dxy["Close"].iloc[-21] - 1) * 100 if dxy is not None and len(dxy) > 21 else None
    tnx = data.get("^TNX")
    cot = cot_table(offline)
    rows, analyses, newsd = [], {}, {}
    latest = None
    for name, (yt, mcx, unit, conv, keys, q) in COMMODITIES.items():
        d = data.get(yt)
        if d is None or len(d) < 220:
            continue
        latest = max(latest or d.index[-1], d.index[-1])
        a = strategies.analyse(d, None)
        analyses[name] = a
        sw, lg = a["swing"], a["long"]
        cs = cot_signal(cot, keys)
        ns, items = news_for(q, offline)
        newsd[name] = items
        macro = 0.0
        if name in ("Gold", "Silver", "Platinum", "Copper") and dxy_trend is not None:
            macro = -np.clip(dxy_trend / 2, -1, 1)          # weaker dollar supports metals
        score = 0.55 * sw["score"] + 0.15 * lg["score"] + 20 * (cs["signal"] if cs else 0) + \
                20 * (ns or 0) + 10 * macro
        score = float(np.clip(score, -100, 100))
        px = float(d["Close"].iloc[-1])
        perf = strategies.performance(d)
        rows.append({
            "Commodity": name, "MCX": mcx or "—", "Price $": round(px, 2),
            "INR parity": round(conv(px, usdinr), 0) if conv and usdinr else None, "Unit": unit,
            "1D%": round(float(d["Close"].pct_change().iloc[-1] * 100), 2), "1W%": perf.get("1W"), "1M%": perf.get("1M"),
            "3M%": perf.get("3M"), "1Y%": perf.get("1Y"), "Swing": sw["score"], "Long": lg["score"],
            "Smart money net % OI": cs["net_pct_oi"] if cs else None, "Positioning pctile": cs["pctile_1y"] if cs else None,
            "4w change": cs["chg_4w"] if cs else None, "News": ns, "Score": round(score),
            "Action": _verdict(score), "Stop": sw["levels"].get("Stop"), "Target": sw["levels"].get("T1"),
            "As of": d.index[-1].date().isoformat(),
            "Why": "; ".join(v["Reason"] for v in sw["votes"][:2]) + (f"; COT {cs['net_pct_oi']}% net long ({cs['pctile_1y']}th pctile)" if cs else ""),
        })
    df = pd.DataFrame(rows).sort_values("Score", ascending=False) if rows else pd.DataFrame()
    need = (latest.date() if demo and latest is not None else (datetime.now() - timedelta(days=4)).date())
    fr.check("Commodity prices", latest.date() if latest is not None else None, need)
    if cot is not None and not cot.empty and not demo:
        fr.check("CFTC positioning (weekly)", cot["date"].max().date(), (datetime.now() - timedelta(days=11)).date())
    return {"table": df, "analyses": analyses, "news": newsd, "usdinr": usdinr,
            "dxy_1m%": round(dxy_trend, 2) if dxy_trend is not None else None,
            "us10y": round(float(tnx["Close"].iloc[-1]), 2) if tnx is not None else None}


# ======================================================================= FOREX
def forex(cfg, store, fr, demo=False, offline=False) -> dict:
    tick = [v[0] for v in FX.values()] + ["DX-Y.NYB", "BZ=F", "^TNX"]
    data = store.history(tick, days=400)
    usdinr = float(data["INR=X"]["Close"].iloc[-1]) if "INR=X" in data else 90.0
    jpyinr = float(data["JPYINR=X"]["Close"].iloc[-1]) if "JPYINR=X" in data else usdinr / 150
    dxy = data.get("DX-Y.NYB")
    brent = data.get("BZ=F")
    risk_budget = cfg["account"]["capital"] * cfg["account"]["risk_per_trade_pct"] / 100
    rows, analyses, newsd, latest = [], {}, {}, None
    for pair, (yt, legal, lot, quote, q) in FX.items():
        d = data.get(yt)
        if d is None or len(d) < 220:
            continue
        d = d.copy()
        d["Volume"] = d["Volume"].replace(0, 1)
        latest = max(latest or d.index[-1], d.index[-1])
        a = strategies.analyse(d, None)
        analyses[pair] = a
        sw = a["swing"]
        ns, items = news_for(q, offline)
        newsd[pair] = items
        drivers = []
        adj = 0.0
        if pair == "USD/INR":
            if brent is not None and len(brent) > 21:
                bc = float(brent["Close"].iloc[-1] / brent["Close"].iloc[-21] - 1) * 100
                adj += np.clip(bc / 10, -1, 1) * 10          # costlier oil → weaker rupee (USD/INR up)
                drivers.append(f"Brent {bc:+.1f}% 1M")
            if dxy is not None and len(dxy) > 21:
                dc = float(dxy["Close"].iloc[-1] / dxy["Close"].iloc[-21] - 1) * 100
                adj += np.clip(dc / 2, -1, 1) * 10
                drivers.append(f"Dollar index {dc:+.1f}% 1M")
            drivers.append("RBI actively smooths USD/INR — moves are small; use tight stops")
        score = float(np.clip(0.8 * sw["score"] + 15 * (ns or 0) + adj, -100, 100))
        px = float(d["Close"].iloc[-1])
        stop = sw["levels"].get("Stop")
        risk_units = abs(px - stop) if stop else None
        to_inr = 1 if quote == "INR" else usdinr if quote == "USD" else jpyinr if quote == "JPY" else 1
        rpl = risk_units * lot * to_inr if risk_units else None
        perf = strategies.performance(d)
        rows.append({"Pair": pair, "Legal in India": "NSE/BSE futures & options" if legal else "No",
                     "Rate": round(px, 4), "1D%": round(float(d["Close"].pct_change().iloc[-1] * 100), 2),
                     "1W%": perf.get("1W"), "1M%": perf.get("1M"), "3M%": perf.get("3M"),
                     "Vol (ann.)%": perf.get("Volatility (ann.)%"), "Swing": sw["score"], "News": ns,
                     "Score": round(score), "Action": _verdict(score), "Entry": round(px, 4),
                     "Stop": round(stop, 4) if stop else None,
                     "Target": round(sw["levels"]["T1"], 4) if sw["levels"].get("T1") else None,
                     "Lot": f"{lot:,} {pair[:3]}", "Risk/lot ₹": round(rpl) if rpl else None,
                     "Lots @ your risk": int(risk_budget // rpl) if rpl else None,
                     "As of": d.index[-1].date().isoformat(),
                     "Why": "; ".join([v["Reason"] for v in sw["votes"][:2]] + drivers)})
    df = pd.DataFrame(rows).sort_values("Score", key=lambda s: s.abs(), ascending=False) if rows else pd.DataFrame()
    need = latest.date() if demo and latest is not None else (datetime.now() - timedelta(days=4)).date()
    fr.check("Forex rates", latest.date() if latest is not None else None, need)
    return {"table": df, "analyses": analyses, "news": newsd}


# ======================================================================= CRYPTO
def crypto(cfg, store, fr, demo=False, offline=False) -> dict:
    c = cfg.get("crypto", {})
    key = c.get("coingecko_api_key") or ""
    hdr = {"x-cg-demo-api-key": key} if key else {}
    base = "https://api.coingecko.com/api/v3"
    n = int(c.get("universe", 250))

    def markets():
        out = []
        for page in range(1, (n - 1) // 250 + 2):
            js = _get_json(f"{base}/coins/markets", {"vs_currency": "usd", "order": "market_cap_desc", "per_page": 250,
                                                     "page": page, "price_change_percentage": "1h,24h,7d,30d,200d,1y"}, hdr)
            if not js:
                break
            out += js
            time.sleep(2)
        return out[:n] or None

    mk = _cache("cg_markets", markets, 1, offline)
    if not mk:
        fr.check("Crypto (CoinGecko)", None, datetime.now().date(), note="CoinGecko unreachable")
        return {"error": "CoinGecko data unavailable (offline or rate-limited). Add a free demo API key in config.yaml → crypto."}
    trending = _cache("cg_trending", lambda: _get_json(f"{base}/search/trending", headers=hdr), 1, offline) or {}
    glob = _cache("cg_global", lambda: _get_json(f"{base}/global", headers=hdr), 1, offline) or {}
    fng = _cache("fng", lambda: _get_json("https://api.alternative.me/fng/", {"limit": 8}), 3, offline) or {}
    protos = _cache("llama_protocols", lambda: _get_json("https://api.llama.fi/protocols"), 12, offline) or []
    fees = _cache("llama_fees", lambda: _get_json("https://api.llama.fi/overview/fees",
                                                  {"excludeTotalDataChart": "true", "excludeTotalDataChartBreakdown": "true"}), 12, offline) or {}

    tvl_by_gid, fee_by = {}, {}
    for p in protos:
        g = p.get("gecko_id")
        if g:
            t = tvl_by_gid.setdefault(g, {"tvl": 0.0, "chg7": [], "cat": p.get("category")})
            t["tvl"] += p.get("tvl") or 0
            if p.get("change_7d") is not None:
                t["chg7"].append(p["change_7d"])
    for p in fees.get("protocols", []):
        for k in filter(None, [p.get("gecko_id"), (p.get("slug") or "").lower(), (p.get("name") or "").lower()]):
            fee_by.setdefault(k, {"f30": p.get("total30d"), "chg1m": p.get("change_1m")})

    df = pd.DataFrame(mk)
    df["symbol"] = df["symbol"].str.lower()
    df = df[~df["symbol"].isin(STABLE)]
    df = df[~df["name"].str.lower().str.contains("|".join(WRAPPED_HINT))]
    btc = df[df["id"] == "bitcoin"]
    btc30 = float(btc["price_change_percentage_30d_in_currency"].iloc[0]) if len(btc) else 0
    pct = lambda s: s.rank(pct=True).fillna(0.5)

    df["r7"] = df.get("price_change_percentage_7d_in_currency")
    df["r30"] = df.get("price_change_percentage_30d_in_currency")
    df["r200"] = df.get("price_change_percentage_200d_in_currency")
    df["r1y"] = df.get("price_change_percentage_1y_in_currency")
    df["vs_btc30"] = df["r30"] - btc30
    df["vol_mcap"] = df["total_volume"] / df["market_cap"].replace(0, np.nan)
    df["fdv_mcap"] = df["fully_diluted_valuation"] / df["market_cap"].replace(0, np.nan)
    df["float"] = df["circulating_supply"] / df["max_supply"].where(df["max_supply"] > 0, df["total_supply"])

    def fund(row):
        t = tvl_by_gid.get(row["id"])
        f = fee_by.get(row["id"]) or fee_by.get(str(row["name"]).lower())
        pts, notes = 10.0, []
        if f and f.get("f30"):
            ann = f["f30"] * 12
            pf = row["market_cap"] / ann if ann else None
            if pf:
                pts = 25 if pf < 15 else 20 if pf < 40 else 14 if pf < 100 else 8
                notes.append(f"fees ${f['f30'] / 1e6:,.1f}M/30d (P/F {pf:,.0f}x)")
            if f.get("chg1m") is not None:
                pts += 3 if f["chg1m"] > 10 else -3 if f["chg1m"] < -20 else 0
        if t and t["tvl"] > 0:
            ch = np.mean(t["chg7"]) if t["chg7"] else 0
            pts += 2 if ch > 5 else -2 if ch < -10 else 0
            notes.append(f"TVL ${t['tvl'] / 1e9:,.2f}B ({ch:+.1f}% 7d)")
        return min(25, max(0, pts)), "; ".join(notes)

    fr_ = df.apply(fund, axis=1, result_type="expand")
    df["Fund pts"], df["Usage"] = fr_[0], fr_[1]
    df["Momentum"] = 25 * (0.6 * pct(df["vs_btc30"]) + 0.4 * pct(df["r7"]))
    df["Trend"] = 20 * (0.5 * (df["r200"] > 0).astype(float) + 0.5 * pct(df["r1y"].fillna(df["r200"])))
    df["Liquidity"] = 15 * np.clip(df["vol_mcap"] / 0.1, 0, 1) * (df["total_volume"] > 5e6)
    df["Tokenomics"] = 15 * (0.5 * np.clip(1.5 / df["fdv_mcap"].fillna(1), 0, 1) + 0.5 * df["float"].fillna(0.6).clip(0, 1))
    df["Score"] = (df["Momentum"] + df["Trend"] + df["Liquidity"] + df["Fund pts"] + df["Tokenomics"]).round()

    now = pd.Timestamp.utcnow().tz_localize(None)
    def flags(r):
        f = []
        if (r["fdv_mcap"] or 1) > 3:
            f.append(f"FDV {r['fdv_mcap']:.1f}x market cap (unlock/dilution overhang)")
        if r["total_volume"] < 5e6:
            f.append("thin volume < $5M")
        if (r["ath_change_percentage"] or 0) < -85 and (r["r30"] or 0) < 0:
            f.append("−85% from ATH and still falling")
        if (r["float"] or 1) < 0.3:
            f.append("low float < 30%")
        return "; ".join(f)
    df["Red flags"] = df.apply(flags, axis=1)
    atl = pd.to_datetime(df["atl_date"], errors="coerce", utc=True).dt.tz_convert(None)
    ath = pd.to_datetime(df["ath_date"], errors="coerce", utc=True).dt.tz_convert(None)
    df["New"] = ((now - atl).dt.days < 200) & ((now - ath).dt.days < 200)

    def bucket(r):
        if r["Red flags"] and r["Score"] < 55:
            return "AVOID / HIGH RISK"
        if r["Score"] >= 65 and (r["r30"] or 0) > 0 and not r["Red flags"]:
            return "PERFORMING WELL"
        if r["Score"] <= 35:
            return "WEAK"
        return "NEUTRAL"
    df["View"] = df.apply(bucket, axis=1)
    # technical verdicts for the largest non-stable coins (also used to veto "performing well")
    big = df.sort_values("market_cap_rank").head(int(c.get("chart_top", 20)))
    tick = {r["id"]: f"{r['symbol'].upper()}-USD" for _, r in big.iterrows()}
    hist = store.history(list(tick.values()), days=400)
    analyses, tech_rows = {}, []
    for cid, t in tick.items():
        d = hist.get(t)
        if d is None or len(d) < 220:
            continue
        a = strategies.analyse(d, None)
        nm = big[big["id"] == cid]["name"].iloc[0] + f" ({t[:-4]})"
        analyses[nm] = a
        tech_rows.append({"Coin": nm, "Price $": round(float(d["Close"].iloc[-1]), 4), "Swing": a["swing"]["score"],
                          "Swing action": a["swing"]["action"], "Long": a["long"]["score"], "Long action": a["long"]["action"],
                          "Stop": a["swing"]["levels"].get("Stop"), "Target": a["swing"]["levels"].get("T1"),
                          "As of": d.index[-1].date().isoformat()})
        if a["swing"]["score"] <= -20 and (df.loc[df["id"] == cid, "View"] == "PERFORMING WELL").any():
            df.loc[df["id"] == cid, "View"] = "NEUTRAL"
    show = lambda x: x.assign(**{
        "Coin": x["name"] + " (" + x["symbol"].str.upper() + ")", "Rank": x["market_cap_rank"],
        "Price $": x["current_price"], "MCap $B": (x["market_cap"] / 1e9).round(2),
        "24h%": x["price_change_percentage_24h"].round(1), "7d%": x["r7"].round(1), "30d%": x["r30"].round(1),
        "1y%": x["r1y"].round(1), "vs BTC 30d": x["vs_btc30"].round(1), "Vol/MCap": x["vol_mcap"].round(3),
        "FDV/MCap": x["fdv_mcap"].round(2), "From ATH%": x["ath_change_percentage"].round(0)})[
        ["Coin", "Rank", "Price $", "MCap $B", "24h%", "7d%", "30d%", "1y%", "vs BTC 30d", "Vol/MCap", "FDV/MCap",
         "From ATH%", "Usage", "Score", "View", "Red flags"]]
    top = df.sort_values("market_cap_rank")
    leaders = show(df[df["View"] == "PERFORMING WELL"].sort_values("Score", ascending=False).head(15))
    weak = show(df[df["View"].isin(["WEAK", "AVOID / HIGH RISK"])].sort_values("Score").head(15))
    emerging = show(df[(df["market_cap_rank"] > 100) & (df["Score"] >= 60) & (df["Red flags"] == "")
                       & (df["total_volume"] > 5e6)].sort_values("Score", ascending=False).head(12))
    new = show(df[df["New"] & (df["total_volume"] > 2e6)].sort_values("Score", ascending=False).head(10))
    tr_ids = [c["item"]["id"] for c in trending.get("coins", [])]
    trend_df = show(df[df["id"].isin(tr_ids)])

    upd = pd.to_datetime(df["last_updated"], errors="coerce", utc=True).max()
    need = upd.date() if demo else (datetime.utcnow() - timedelta(days=1)).date()
    fr.check("Crypto (CoinGecko)", upd.date() if pd.notna(upd) else None, need)
    gd = glob.get("data", {})
    fv = fng.get("data", [])
    return {"leaders": leaders, "weak": weak, "emerging": emerging, "new": new, "trending": trend_df,
            "technical": pd.DataFrame(tech_rows), "analyses": analyses, "all": show(top),
            "btc_dom": round(gd.get("market_cap_percentage", {}).get("btc", 0), 1) if gd else None,
            "mcap_chg24": round(gd.get("market_cap_change_percentage_24h_usd", 0), 2) if gd else None,
            "total_mcap_t": round(gd.get("total_market_cap", {}).get("usd", 0) / 1e12, 2) if gd else None,
            "fng": (int(fv[0]["value"]), fv[0]["value_classification"]) if fv else None,
            "fng_week": [int(x["value"]) for x in fv][::-1] if fv else [],
            "as_of": str(upd)}
