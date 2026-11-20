"""Market regime: should you be aggressive, selective, or in cash?

Score (−100..+100) blends five independent reads:
  1. Trend     – Nifty vs 20/50/200 EMA and EMA slope
  2. Momentum  – Nifty RSI and 20-day return
  3. Breadth   – % of universe above 50-EMA and 200-EMA, advance/decline
  4. Volatility– India VIX level and 5-day change (high/rising VIX = risk-off)
  5. Flows     – FII + DII net cash flows (last 5 sessions)

The regime sets a position-size multiplier and tells each scanner which side to favour.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .indicators import enrich


def breadth(stocks: dict[str, pd.DataFrame]) -> dict:
    above50 = above200 = adv = dec = n = 0
    new_hi = new_lo = 0
    for df in stocks.values():
        if len(df) < 60:
            continue
        n += 1
        last = df.iloc[-1]
        above50 += last["Close"] > last["EMA50"]
        above200 += last["Close"] > last["EMA200"]
        adv += last["Ret1"] > 0
        dec += last["Ret1"] < 0
        new_hi += last["High"] >= last["Hi52"] * 0.999
        new_lo += last["Low"] <= last["Lo52"] * 1.001
    n = max(n, 1)
    return {"pct_above_50": 100 * above50 / n, "pct_above_200": 100 * above200 / n,
            "advances": int(adv), "declines": int(dec), "ad_ratio": adv / max(dec, 1),
            "new_52w_highs": int(new_hi), "new_52w_lows": int(new_lo), "count": n}


def _clip(x):
    return float(np.clip(x, -1, 1))


def compute_regime(nifty: pd.DataFrame, vix: pd.DataFrame | None, stocks: dict, flows: dict | None) -> dict:
    n = enrich(nifty) if "EMA20" not in nifty else nifty
    last = n.iloc[-1]
    c = last["Close"]

    trend = (0.25 * np.sign(c - last["EMA20"]) + 0.35 * np.sign(c - last["EMA50"]) +
             0.4 * np.sign(c - last["EMA200"]))
    slope50 = (n["EMA50"].iloc[-1] / n["EMA50"].iloc[-10] - 1) * 100
    trend = _clip(trend * 0.8 + np.clip(slope50, -2, 2) / 10)

    momentum = _clip((last["RSI"] - 50) / 25 * 0.6 + np.clip(last["Ret20"], -8, 8) / 8 * 0.4)

    b = breadth(stocks)
    breadth_score = _clip(((b["pct_above_50"] - 50) / 30) * 0.5 + ((b["pct_above_200"] - 50) / 30) * 0.3 +
                          np.clip(np.log(max(b["ad_ratio"], 0.05)), -1.5, 1.5) / 1.5 * 0.2)

    vix_level = vix_chg = None
    vol_score = 0.0
    if vix is not None and len(vix) > 6:
        vix_level = float(vix["Close"].iloc[-1])
        vix_chg = float((vix["Close"].iloc[-1] / vix["Close"].iloc[-6] - 1) * 100)
        # VIX 11 → +1, 15 → ~0, 22+ → −1 ; rising VIX subtracts
        vol_score = _clip((15 - vix_level) / 6 - np.clip(vix_chg, -30, 30) / 60)

    flow_score = 0.0
    if flows and flows.get("fii_5d") is not None:
        net = flows["fii_5d"] + 0.5 * flows.get("dii_5d", 0)
        flow_score = _clip(net / 15000)   # ₹15,000 cr in a week ≈ strong

    weights = {"trend": 0.30, "momentum": 0.15, "breadth": 0.25, "volatility": 0.15, "flows": 0.15}
    parts = {"trend": trend, "momentum": momentum, "breadth": breadth_score,
             "volatility": vol_score, "flows": flow_score}
    score = 100 * sum(weights[k] * parts[k] for k in weights)

    if score >= 40:
        label, bias, size = "STRONG BULL", "long", 1.0
    elif score >= 15:
        label, bias, size = "BULLISH", "long", 0.8
    elif score > -15:
        label, bias, size = "NEUTRAL / CHOPPY", "both", 0.5
    elif score > -40:
        label, bias, size = "BEARISH", "short", 0.6
    else:
        label, bias, size = "STRONG BEAR", "short", 0.4

    # divergence warnings
    warnings = []
    if trend > 0.5 and breadth_score < 0:
        warnings.append("Index up but breadth weak — rally is narrow; favour leaders, size down in small caps.")
    if vix_chg is not None and vix_chg > 15 and score > 0:
        warnings.append("VIX rising fast in an up-market — expect wider swings; widen stops or cut size.")
    if last["RSI"] > 75:
        warnings.append("Nifty RSI > 75 (overbought) — avoid chasing fresh index longs; buy dips instead.")
    if last["RSI"] < 25:
        warnings.append("Nifty RSI < 25 (oversold) — short-covering bounces likely; avoid fresh shorts.")

    return {
        "score": round(score, 1), "label": label, "bias": bias, "size_multiplier": size,
        "parts": {k: round(v * 100) for k, v in parts.items()},
        "nifty": {"close": round(c, 2), "chg%": round(last["Ret1"], 2), "rsi": round(last["RSI"], 1),
                  "ema20": round(last["EMA20"], 1), "ema50": round(last["EMA50"], 1),
                  "ema200": round(last["EMA200"], 1), "atr": round(last["ATR"], 1),
                  "ret20": round(last["Ret20"], 2),
                  "support": round(float(n["Low"].tail(10).min()), 1),
                  "resistance": round(float(n["High"].tail(10).max()), 1)},
        "vix": {"level": vix_level, "chg5d%": vix_chg},
        "breadth": b, "flows": flows or {}, "warnings": warnings,
    }


def parse_fii_dii(raw) -> dict | None:
    """NSE fiidiiTradeReact payload -> summary. NSE returns only the latest day."""
    if not raw:
        return None
    out = {}
    try:
        for row in raw:
            cat = row.get("category", "").upper()
            val = float(str(row.get("netValue", "0")).replace(",", ""))
            if "FII" in cat or "FPI" in cat:
                out["fii_today"] = val
            elif "DII" in cat:
                out["dii_today"] = val
            out["date"] = row.get("date")
    except Exception:
        return None
    # rolling history kept locally
    return out
