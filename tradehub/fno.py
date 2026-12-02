"""Futures & Options analytics.

1) OI build-up (from NSE F&O bhavcopy, all expiries aggregated so rollovers don't fool you):
     Price ↑ OI ↑  LONG BUILDUP     (fresh longs — bullish)
     Price ↓ OI ↑  SHORT BUILDUP    (fresh shorts — bearish)
     Price ↑ OI ↓  SHORT COVERING   (shorts exiting — bullish but weaker, often short-lived)
     Price ↓ OI ↓  LONG UNWINDING   (longs exiting — bearish but weaker)
2) Option chain: PCR, max pain, call/put OI walls (resistance/support), ATM IV, expected move.
3) Black-Scholes pricing + Greeks.
4) Strategy selector: picks a defined-risk options structure from regime × IV.

Reference: Zerodha Varsity modules 4-6 (Futures, Options Theory, Option Strategies);
Natenberg, "Option Volatility & Pricing".
"""
from __future__ import annotations

import math
from datetime import datetime

import numpy as np
import pandas as pd


# ------------------------------------------------------------ OI buildup
def oi_buildup(bhav: pd.DataFrame, min_oi_chg_pct: float = 2.0) -> pd.DataFrame:
    fut = bhav[bhav["FinInstrmTp"].isin(["STF", "IDF"])].copy()
    if fut.empty:
        return pd.DataFrame()
    near = fut.sort_values("XpryDt").groupby("TckrSymb").first()   # near-month for price change
    agg = fut.groupby("TckrSymb").agg(OI=("OpnIntrst", "sum"), OIchg=("ChngInOpnIntrst", "sum"),
                                       Vol=("TtlTradgVol", "sum"))
    df = agg.join(near[["ClsPric", "PrvsClsgPric", "UndrlygPric"]])
    df["Price%"] = 100 * (df["ClsPric"] / df["PrvsClsgPric"] - 1)
    df["OI%"] = 100 * df["OIchg"] / (df["OI"] - df["OIchg"]).replace(0, np.nan)
    df = df.dropna(subset=["Price%", "OI%"])

    def cls(r):
        if abs(r["OI%"]) < min_oi_chg_pct:
            return "NEUTRAL"
        if r["Price%"] >= 0 and r["OI%"] > 0:
            return "LONG BUILDUP"
        if r["Price%"] < 0 and r["OI%"] > 0:
            return "SHORT BUILDUP"
        if r["Price%"] >= 0 and r["OI%"] < 0:
            return "SHORT COVERING"
        return "LONG UNWINDING"

    df["Signal"] = df.apply(cls, axis=1)
    df["Strength"] = (df["Price%"].abs() * df["OI%"].abs()).round(1)
    out = df.reset_index().rename(columns={"TckrSymb": "Symbol", "UndrlygPric": "Spot"})
    out = out[["Symbol", "Spot", "Price%", "OI%", "OI", "Vol", "Signal", "Strength"]]
    out[["Price%", "OI%"]] = out[["Price%", "OI%"]].round(2)
    return out.sort_values("Strength", ascending=False).reset_index(drop=True)


def buildup_summary(b: pd.DataFrame) -> dict:
    if b is None or b.empty:
        return {}
    return b["Signal"].value_counts().to_dict()


# ------------------------------------------------------------ option chain
def analyse_chain(raw: dict, expiry: str | None = None) -> dict | None:
    """NSE option-chain JSON -> PCR, max pain, OI walls, ATM IV, expected move."""
    if not raw or "records" not in raw:
        return None
    rec = raw["records"]
    spot = rec.get("underlyingValue")
    expiry = expiry or rec["expiryDates"][0]
    rows = []
    for r in rec["data"]:
        if r.get("expiryDate") != expiry:
            continue
        ce, pe = r.get("CE", {}), r.get("PE", {})
        rows.append({"Strike": r["strikePrice"], "CE_OI": ce.get("openInterest", 0),
                     "CE_chgOI": ce.get("changeinOpenInterest", 0), "CE_IV": ce.get("impliedVolatility", 0),
                     "CE_LTP": ce.get("lastPrice", 0), "PE_OI": pe.get("openInterest", 0),
                     "PE_chgOI": pe.get("changeinOpenInterest", 0), "PE_IV": pe.get("impliedVolatility", 0),
                     "PE_LTP": pe.get("lastPrice", 0)})
    ch = pd.DataFrame(rows).sort_values("Strike")
    if ch.empty:
        return None
    return chain_metrics(ch, spot, expiry)


def chain_metrics(ch: pd.DataFrame, spot: float, expiry: str) -> dict:
    pcr = ch["PE_OI"].sum() / max(ch["CE_OI"].sum(), 1)
    strikes = ch["Strike"].values
    pain = [(k, float((np.clip(k - strikes, 0, None) * ch["CE_OI"].values).sum() +
                      (np.clip(strikes - k, 0, None) * ch["PE_OI"].values).sum())) for k in strikes]
    max_pain = min(pain, key=lambda x: x[1])[0]
    above = ch[ch["Strike"] >= spot]
    below = ch[ch["Strike"] <= spot]
    call_wall = above.loc[above["CE_OI"].idxmax(), "Strike"] if len(above) else None
    put_wall = below.loc[below["PE_OI"].idxmax(), "Strike"] if len(below) else None
    atm = ch.iloc[(ch["Strike"] - spot).abs().argsort()[:1]]
    atm_iv = round(float((atm["CE_IV"].iloc[0] + atm["PE_IV"].iloc[0]) / 2), 1) or None
    straddle = float(atm["CE_LTP"].iloc[0] + atm["PE_LTP"].iloc[0])
    try:
        dte = max((datetime.strptime(expiry, "%d-%b-%Y") - datetime.now()).days, 0) + 1
    except Exception:
        dte = None
    exp_move = spot * (atm_iv / 100) * math.sqrt(dte / 365) if atm_iv and dte else straddle
    sentiment = ("Bullish (put writers active)" if pcr > 1.3 else "Mildly bullish" if pcr > 1.0 else
                 "Mildly bearish" if pcr > 0.7 else "Bearish (call writers active)")
    if pcr > 1.6:
        sentiment += " — but extreme PCR is contrarian-overbought"
    top_ce = [f"{int(k)} (+{int(v):,})" for k, v in ch.nlargest(3, "CE_chgOI")[["Strike", "CE_chgOI"]].values]
    top_pe = [f"{int(k)} (+{int(v):,})" for k, v in ch.nlargest(3, "PE_chgOI")[["Strike", "PE_chgOI"]].values]
    return {"expiry": expiry, "spot": spot, "pcr": round(pcr, 2), "max_pain": max_pain,
            "call_wall": call_wall, "put_wall": put_wall, "atm_iv": atm_iv, "atm_straddle": round(straddle, 1),
            "dte": dte, "expected_move": round(exp_move, 1) if exp_move else None,
            "range": (round(spot - exp_move), round(spot + exp_move)) if exp_move else None,
            "sentiment": sentiment, "fresh_call_writing": top_ce, "fresh_put_writing": top_pe,
            "chain": ch}


def _implied_vol(price, spot, strike, dte, kind):
    if not price or price <= 0:
        return 0.0
    lo, hi = 1.0, 200.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if bs(spot, strike, dte, mid, kind=kind)["price"] > price:
            hi = mid
        else:
            lo = mid
    return round((lo + hi) / 2, 1)


def chain_from_bhav(bhav: pd.DataFrame, index: str) -> dict | None:
    """End-of-day option chain from the F&O bhavcopy (used when NSE's live option-chain API is unreachable).
    Uses the nearest expiry that is still live after the bhavcopy date."""
    try:
        x = bhav[(bhav["TckrSymb"] == index) & (bhav["FinInstrmTp"] == "IDO")].copy()
        if x.empty:
            return None
        day = str(x["TradDt"].iloc[0])[:10]
        exps = sorted(e for e in x["XpryDt"].astype(str).unique() if e > day)
        if not exps:
            return None
        e = exps[0]
        x = x[x["XpryDt"].astype(str) == e]
        spot = float(x["UndrlygPric"].iloc[0])
        piv = {}
        for _, r in x.iterrows():
            k = float(r["StrkPric"])
            d = piv.setdefault(k, {"Strike": k, "CE_OI": 0, "CE_chgOI": 0, "CE_IV": 0.0, "CE_LTP": 0.0,
                                   "PE_OI": 0, "PE_chgOI": 0, "PE_IV": 0.0, "PE_LTP": 0.0})
            t = r["OptnTp"]
            d[f"{t}_OI"] = int(r["OpnIntrst"] or 0)
            d[f"{t}_chgOI"] = int(r["ChngInOpnIntrst"] or 0)
            d[f"{t}_LTP"] = float(r["ClsPric"] or 0)
        ch = pd.DataFrame(piv.values()).sort_values("Strike")
        ch = ch[(ch["Strike"] > spot * 0.85) & (ch["Strike"] < spot * 1.15)]
        exp_str = datetime.strptime(e, "%Y-%m-%d").strftime("%d-%b-%Y")
        dte = max((datetime.strptime(e, "%Y-%m-%d") - datetime.strptime(day, "%Y-%m-%d")).days, 1)
        i = (ch["Strike"] - spot).abs().idxmin()
        k = ch.at[i, "Strike"]
        ch.at[i, "CE_IV"] = _implied_vol(ch.at[i, "CE_LTP"], spot, k, dte, "CE")
        ch.at[i, "PE_IV"] = _implied_vol(ch.at[i, "PE_LTP"], spot, k, dte, "PE")
        m = chain_metrics(ch.reset_index(drop=True), spot, exp_str)
        m["source"] = f"end-of-day bhavcopy {day}"
        return m
    except Exception as ex:
        print(f"  ! bhavcopy chain for {index} failed: {ex}")
        return None


# ------------------------------------------------------------ Black-Scholes
def _N(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(spot, strike, dte_days, iv_pct, rate=0.065, kind="CE"):
    t = max(dte_days, 0.5) / 365
    v = iv_pct / 100
    d1 = (math.log(spot / strike) + (rate + v * v / 2) * t) / (v * math.sqrt(t))
    d2 = d1 - v * math.sqrt(t)
    pdf = math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi)
    if kind == "CE":
        price = spot * _N(d1) - strike * math.exp(-rate * t) * _N(d2)
        delta = _N(d1)
        theta = (-spot * pdf * v / (2 * math.sqrt(t)) - rate * strike * math.exp(-rate * t) * _N(d2)) / 365
    else:
        price = strike * math.exp(-rate * t) * _N(-d2) - spot * _N(-d1)
        delta = _N(d1) - 1
        theta = (-spot * pdf * v / (2 * math.sqrt(t)) + rate * strike * math.exp(-rate * t) * _N(-d2)) / 365
    gamma = pdf / (spot * v * math.sqrt(t))
    vega = spot * pdf * math.sqrt(t) / 100
    return {"price": round(price, 2), "delta": round(delta, 3), "gamma": round(gamma, 5),
            "theta": round(theta, 2), "vega": round(vega, 2)}


# ------------------------------------------------------------ strategy selector
def suggest_strategies(regime: dict, chain: dict | None, vix: float | None, underlying="NIFTY") -> list[dict]:
    """Defined-risk ideas only. IV regime from India VIX: <13 cheap, 13-18 normal, >18 rich."""
    if not chain:
        return []
    spot, step = chain["spot"], 50 if underlying == "NIFTY" else 100
    atm = round(spot / step) * step
    iv = vix or chain.get("atm_iv") or 15
    iv_state = "LOW" if iv < 13 else "HIGH" if iv > 18 else "NORMAL"
    bias = regime.get("bias", "both")
    cw, pw = chain.get("call_wall") or atm + 4 * step, chain.get("put_wall") or atm - 4 * step
    ideas = []
    if bias == "long":
        if iv_state == "HIGH":
            ideas.append({"name": "Bull Put Spread (credit)", "legs": f"Sell {pw} PE / Buy {pw - 2*step} PE",
                          "why": "Bullish + rich IV → collect premium below the put-OI wall."})
        else:
            ideas.append({"name": "Bull Call Spread (debit)", "legs": f"Buy {atm} CE / Sell {atm + 4*step} CE",
                          "why": "Bullish + cheap/normal IV → buy direction with capped cost."})
    elif bias == "short":
        if iv_state == "HIGH":
            ideas.append({"name": "Bear Call Spread (credit)", "legs": f"Sell {cw} CE / Buy {cw + 2*step} CE",
                          "why": "Bearish + rich IV → sell premium above the call-OI wall."})
        else:
            ideas.append({"name": "Bear Put Spread (debit)", "legs": f"Buy {atm} PE / Sell {atm - 4*step} PE",
                          "why": "Bearish + cheap IV → buy downside with capped cost."})
    else:
        if iv_state != "LOW":
            ideas.append({"name": "Iron Condor", "legs": f"Sell {cw} CE + {pw} PE; buy {cw + 2*step} CE + {pw - 2*step} PE",
                          "why": "Range-bound + decent IV → sell both OI walls, wings cap the risk."})
        else:
            ideas.append({"name": "Long Straddle / Strangle (pre-event)",
                          "legs": f"Buy {atm} CE + {atm} PE", "why": "Cheap IV before an event → own volatility."})
    ideas.append({"name": "Calendar note", "legs": "—",
                  "why": f"IV regime {iv_state} (VIX {iv:.1f}). Expected move to expiry ±{chain.get('expected_move')} pts; "
                         f"max pain {chain.get('max_pain')}. Avoid naked short options; size so max loss ≤ 1R."})
    return ideas
