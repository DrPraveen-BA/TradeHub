"""Multi-strategy decision engine — how professional discretionary/systematic traders combine evidence.

No single indicator is reliable. Professionals use a small number of independent "lenses" and act
when they agree, sizing up only when the market regime suits the strategy. This module runs 12
strategies, each voting −1 … +1 with a reason, then weights them by the stock's own regime
(trending vs ranging, via ADX) and by horizon:

  #  Strategy                         Source / tradition                         Horizons
  1  EMA trend stack + ADX            classic trend following                    swing, long
  2  Donchian 20/55 breakout          Turtle Traders (Dennis/Eckhardt)           swing
  3  Supertrend + Parabolic SAR       ATR trailing-stop systems (Wilder)         intraday, swing
  4  Ichimoku cloud                   Goichi Hosoda                              swing, long
  5  Momentum (RSI/MACD/ROC)          Appel, Wilder                              swing
  6  Mean reversion (RSI2-style/BB)   Connors, Bollinger                         swing (ranging)
  7  Volatility squeeze release       Carter TTM squeeze, Bollinger/Keltner      swing
  8  Volume & money flow (OBV/MFI)    Granville, Quong & Soudack                 all
  9  Relative strength vs Nifty       O'Neil RS, Jegadeesh-Titman momentum       swing, long
 10  Candlestick at a key level       Nison                                      intraday, swing
 11  Trend template / 52w high        Minervini SEPA                             long
 12  Stochastic + CCI timing          Lane, Lambert                              intraday

Output per instrument and horizon: score −100…+100, action, confidence (how many lenses agree),
entry / stop / targets, and the reasons — so you can see WHY, not just WHAT.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import patterns
from .indicators import enrich, enrich_plus

TREND = {"trend", "donchian", "supertrend", "ichimoku", "momentum", "rs", "template"}
REVERT = {"meanrev", "stoch"}

HORIZON_WEIGHTS = {
    "intraday": {"supertrend": 1.5, "candle": 1.5, "stoch": 1.2, "volume": 1.2, "momentum": 0.8, "trend": 0.6,
                 "meanrev": 0.6, "squeeze": 0.6, "donchian": 0.5},
    "swing": {"trend": 1.0, "donchian": 1.2, "supertrend": 1.0, "ichimoku": 1.0, "momentum": 1.0, "meanrev": 0.8,
              "squeeze": 1.0, "volume": 1.0, "rs": 1.0, "candle": 0.8},
    "long": {"trend": 1.3, "ichimoku": 1.0, "rs": 1.3, "template": 1.5, "volume": 0.8, "momentum": 0.6},
}


def votes(d: pd.DataFrame) -> dict[str, tuple[float, str]]:
    l, p = d.iloc[-1], d.iloc[-2]
    c = l["Close"]
    v = {}
    # 1 trend stack
    sg = lambda a, b: 1 if a > b else -1 if a < b else 0
    stack = sg(c, l["EMA20"]) + sg(l["EMA20"], l["EMA50"]) + sg(l["EMA50"], l["EMA200"])
    s = stack / 3 * (1.0 if l["ADX"] > 20 else 0.6)
    v["trend"] = (float(np.clip(s, -1, 1)), f"EMA stack {'up' if stack > 0 else 'down' if stack < 0 else 'mixed'}, ADX {l['ADX']:.0f}")
    # 2 donchian
    if c >= d["Don55H"].iloc[-2]:
        v["donchian"] = (1.0, "new 55-day high (Turtle long)")
    elif c >= d["Don20H"].iloc[-2]:
        v["donchian"] = (0.6, "20-day breakout")
    elif c <= d["Don55L"].iloc[-2]:
        v["donchian"] = (-1.0, "new 55-day low (Turtle short)")
    elif c <= d["Don20L"].iloc[-2]:
        v["donchian"] = (-0.6, "20-day breakdown")
    else:
        pos = (c - l["Don20L"]) / max(l["Don20H"] - l["Don20L"], 1e-9)
        v["donchian"] = (float((pos - 0.5) * 0.6), f"inside 20-day range ({pos:.0%} of range)")
    # 3 supertrend + PSAR
    st, sar = l["STdir"], 1 if c > l["PSAR"] else -1
    flip = " (fresh flip)" if l["STdir"] != p["STdir"] else ""
    v["supertrend"] = ((st + sar) / 2, f"Supertrend {'up' if st > 0 else 'down'}{flip}, SAR {'below' if sar > 0 else 'above'} price")
    # 4 ichimoku
    top, bot = max(l["SpanA"], l["SpanB"]), min(l["SpanA"], l["SpanB"])
    if np.isnan(top):
        v["ichimoku"] = (0.0, "cloud n/a")
    else:
        iv = (0.6 if c > top else -0.6 if c < bot else 0) + (0.4 if l["Tenkan"] > l["Kijun"] else -0.4)
        v["ichimoku"] = (iv, f"price {'above' if c > top else 'below' if c < bot else 'inside'} cloud, TK {'bull' if l['Tenkan'] > l['Kijun'] else 'bear'}")
    # 5 momentum
    m = 0.0
    m += 0.4 if 55 <= l["RSI"] <= 75 else -0.4 if 25 <= l["RSI"] <= 45 else 0
    m += 0.3 if l["MACDhist"] > 0 else -0.3
    m += 0.3 if l["MACDhist"] > p["MACDhist"] else -0.3
    v["momentum"] = (m, f"RSI {l['RSI']:.0f}, MACD hist {'rising' if l['MACDhist'] > p['MACDhist'] else 'falling'}")
    # 6 mean reversion (only meaningful against the short-term move)
    mr = 0.0
    why = "no stretch"
    if l["RSI"] < 30 and c <= l["BBL"] * 1.01:
        mr, why = (0.8 if c > l["EMA200"] else 0.3), "oversold at lower band"
    elif l["RSI"] > 75 and c >= l["BBU"] * 0.99:
        mr, why = (-0.8 if c < l["EMA200"] else -0.3), "overbought at upper band"
    v["meanrev"] = (mr, why)
    # 7 squeeze
    was_sq = bool(d["Squeeze"].iloc[-6:-1].any())
    if was_sq and not bool(l["Squeeze"]):
        v["squeeze"] = (0.9 if l["MACDhist"] > 0 else -0.9, "squeeze just released " + ("up" if l["MACDhist"] > 0 else "down"))
    elif bool(l["Squeeze"]):
        v["squeeze"] = (0.0, "in squeeze — big move building")
    else:
        v["squeeze"] = (0.0, "no squeeze")
    # 8 volume / money flow
    fv = 0.4 * np.sign(l["OBVslope"]) + (0.3 if l["MFI"] > 60 else -0.3 if l["MFI"] < 40 else 0)
    if l["RelVol"] > 1.5:
        fv += 0.3 * np.sign(l["Ret1"])
    v["volume"] = (float(np.clip(fv, -1, 1)), f"OBV {'rising' if l['OBVslope'] > 0 else 'falling'}, MFI {l['MFI']:.0f}, vol {l['RelVol']:.1f}x")
    # 9 relative strength
    rs = l.get("RS55", np.nan)
    v["rs"] = (float(np.clip(rs / 15, -1, 1)) if not pd.isna(rs) else 0.0,
               f"{rs:+.1f}% vs Nifty (quarter)" if not pd.isna(rs) else "RS n/a")
    # 10 candlestick at a level
    pats = patterns.detect(d, lookback=2)
    near_sup = bool(min(abs(l["Low"] / x - 1) for x in (l["EMA20"], l["EMA50"], l["BBL"], l["Lo20"]) if x and not np.isnan(x)) < 0.015)
    near_res = bool(min(abs(l["High"] / x - 1) for x in (l["BBU"], l["Hi20"], l["Hi52"]) if x and not np.isnan(x)) < 0.015)
    cv, names = 0.0, []
    for pt in pats:
        if pt["bias"] == "bullish":
            cv += pt["strength"] / 3 * (1.0 if near_sup else 0.4)
        elif pt["bias"] == "bearish":
            cv -= pt["strength"] / 3 * (1.0 if near_res else 0.4)
        names.append(pt["name"])
    v["candle"] = (float(np.clip(cv, -1, 1)), ", ".join(names) + (" at support" if near_sup and cv > 0 else " at resistance" if near_res and cv < 0 else "") if names else "no pattern")
    # 11 trend template (Minervini)
    tt = [bool(c > l["EMA50"] > l["EMA200"]), bool(l["EMA200"] > d["EMA200"].iloc[-22]), bool(c >= 1.3 * l["Lo52"]), bool(c >= 0.75 * l["Hi52"])]
    v["template"] = ((sum(tt) - 2) / 2, f"{sum(tt)}/4 trend-template rules")
    # 12 stochastic + CCI timing
    sv = 0.0
    if l["StochK"] > l["StochD"] and p["StochK"] <= p["StochD"] and l["StochK"] < 30:
        sv += 0.6
    if l["StochK"] < l["StochD"] and p["StochK"] >= p["StochD"] and l["StochK"] > 70:
        sv -= 0.6
    sv += 0.4 if l["CCI"] > 100 else -0.4 if l["CCI"] < -100 else 0
    v["stoch"] = (sv, f"Stoch {l['StochK']:.0f}/{l['StochD']:.0f}, CCI {l['CCI']:.0f}")
    return v


def decide(d: pd.DataFrame, horizon: str, market_bias: str = "both", fundamental_score: float | None = None) -> dict:
    vt = votes(d)
    l = d.iloc[-1]
    trending = l["ADX"] > 25
    ranging = l["ADX"] < 18
    w = HORIZON_WEIGHTS[horizon]
    tot = wsum = 0.0
    contrib = []
    for k, wt in w.items():
        val, _ = vt[k]
        if trending and k in TREND:
            wt *= 1.3
        if trending and k in REVERT:
            wt *= 0.5
        if ranging and k in TREND:
            wt *= 0.7
        if ranging and k in REVERT:
            wt *= 1.4
        tot += wt * val
        wsum += wt
        contrib.append((wt, val))
    score = 100 * tot / wsum
    if horizon == "long" and fundamental_score is not None:
        score = 0.6 * score + 0.4 * (fundamental_score - 50) * 2
    if market_bias == "long":
        score += 5
    elif market_bias == "short":
        score -= 5
    score = float(np.clip(score, -100, 100))
    # confidence = weighted share of the evidence that points the same way as the score
    # (neutral strategies count against it: silence is not agreement)
    sgn = 1 if score >= 0 else -1
    conf = round(100 * sum(w_ * max(0.0, sgn * v_) for w_, v_ in contrib) / max(sum(w_ for w_, _ in contrib), 1e-9))
    if horizon == "long":
        action = ("ACCUMULATE" if score >= 30 else "BUY ON DIPS" if score >= 10 else "HOLD / WAIT" if score > -20 else
                  "REDUCE" if score > -45 else "AVOID / EXIT")
    else:
        action = ("STRONG BUY" if score >= 50 else "BUY" if score >= 20 else "NO EDGE — WAIT" if score > -20 else
                  "SELL / SHORT" if score > -50 else "STRONG SELL")
    c, a = l["Close"], l["ATR"]
    lv = {}
    if horizon == "intraday":
        long_side = score >= 0
        e = l["High"] * 1.001 if long_side else l["Low"] * 0.999
        stop = e - 0.6 * a / 2 if long_side else e + 0.6 * a / 2
        r = abs(e - stop)
        lv = {"Entry": e, "Stop": stop, "T1": e + r * (1 if long_side else -1) * 1.5, "T2": e + r * (1 if long_side else -1) * 2.5,
              "Rule": f"{'Buy above PDH' if long_side else 'Sell below PDL'} after 9:30 if price is on the right side of VWAP; square off 3:10 PM"}
    elif horizon == "swing":
        long_side = score >= 0
        stop = c - 1.5 * a if long_side else c + 1.5 * a
        r = abs(c - stop)
        lv = {"Entry": c, "Stop": stop, "T1": c + (1 if long_side else -1) * 2 * r, "T2": c + (1 if long_side else -1) * 3 * r,
              "Rule": "Enter on a close above today's high (long) / below today's low (short); trail stop to 20 EMA after T1"}
    else:
        lv = {"Entry": min(c, l["EMA20"]), "Stop": min(l["EMA200"] * 0.97, c - 3 * a), "T1": max(l["Hi52"], c + 3 * a), "T2": None,
              "Rule": "Accumulate in 3 tranches between 50 EMA and 20 EMA; review if weekly close < 200 EMA"}
    lv = {k: (round(float(x), 2) if isinstance(x, (int, float, np.floating)) and x is not None else x) for k, x in lv.items()}
    reasons = sorted(((k, *vt[k]) for k in w), key=lambda x: -abs(x[1]))
    return {"horizon": horizon, "score": round(score), "action": action, "confidence": conf,
            "regime": "trending" if trending else "ranging" if ranging else "transitional",
            "levels": lv, "votes": [{"Strategy": k, "Vote": round(val, 2), "Reason": why} for k, val, why in reasons]}


def analyse(d_raw: pd.DataFrame, bench: pd.Series | None, market_bias="both", fundamental_score=None) -> dict:
    d = d_raw if "Squeeze" in d_raw else enrich_plus(d_raw if "EMA200" in d_raw else enrich(d_raw, bench))
    return {"intraday": decide(d, "intraday", market_bias),
            "swing": decide(d, "swing", market_bias),
            "long": decide(d, "long", market_bias, fundamental_score),
            "patterns": patterns.detect(d, lookback=3), "df": d}


def performance(d: pd.DataFrame, bench: pd.Series | None = None) -> dict:
    c = d["Close"]
    out = {}
    for name, n in (("1W", 5), ("1M", 21), ("3M", 63), ("6M", 126), ("1Y", 250)):
        if len(c) > n:
            out[name] = round(100 * (c.iloc[-1] / c.iloc[-n - 1] - 1), 2)
            if bench is not None:
                b = bench.reindex(c.index).ffill()
                out[name + " vs Nifty"] = round(out[name] - 100 * (b.iloc[-1] / b.iloc[-n - 1] - 1), 2)
    yr = c.tail(250)
    out["Volatility (ann.)%"] = round(float(yr.pct_change().std() * np.sqrt(250) * 100), 1)
    out["Max drawdown 1Y%"] = round(float((yr / yr.cummax() - 1).min() * 100), 1)
    out["From 52w high%"] = round(float(100 * (c.iloc[-1] / d["High"].tail(250).max() - 1)), 1)
    return out
