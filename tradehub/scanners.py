"""Stock scanners: trend score, swing setups, intraday watchlist.

Every setup returns concrete numbers — entry trigger, stop, target, R:R — so it can be
journaled, back-tested and (optionally) automated.  Scores are 0-100.

Methods are standard, published approaches:
- Trend template: price > 50 > 150/200 EMA, near 52w high (Minervini, "Trade Like a Stock Market Wizard")
- Breakouts on volume from a tight base (O'Neil CAN SLIM / Darvas box)
- Pullback-to-20EMA in an uptrend ("buy the first pullback")
- ATR-based stops and position sizing (Van Tharp, "Trade Your Way to Financial Freedom")
- Opening-range / CPR / NR7 for intraday (Toby Crabel, "Day Trading with Short Term Price Patterns")
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .indicators import pivots_cpr
from .universe import SYMBOL_TO_SECTOR


def _liquid(last, cfg):
    sc = cfg["scanners"]
    return last["Close"] >= sc["min_price"] and last.get("TurnoverCr", 0) >= sc["min_avg_turnover_cr"]


# ---------------------------------------------------------------- trend score
def trend_score(d: pd.DataFrame) -> tuple[float, list[str]]:
    """−100 (strong bear) … +100 (strong bull) with reasons."""
    l = d.iloc[-1]
    s, why = 0.0, []
    c = l["Close"]
    checks = [
        (c > l["EMA20"], 10, "above 20EMA", "below 20EMA"),
        (c > l["EMA50"], 15, "above 50EMA", "below 50EMA"),
        (c > l["EMA200"], 15, "above 200EMA", "below 200EMA"),
        (l["EMA20"] > l["EMA50"], 10, "20>50EMA", "20<50EMA"),
        (l["EMA50"] > l["EMA200"], 10, "50>200EMA", "50<200EMA"),
        (l["STdir"] > 0, 10, "Supertrend up", "Supertrend down"),
        (l["MACDhist"] > 0, 5, "MACD+", "MACD−"),
    ]
    for cond, w, good, bad in checks:
        s += w if cond else -w
        why.append(good if cond else bad)
    if l["RSI"] > 60:
        s += 10; why.append(f"RSI {l['RSI']:.0f} strong")
    elif l["RSI"] < 40:
        s -= 10; why.append(f"RSI {l['RSI']:.0f} weak")
    if l["ADX"] > 25:
        s *= 1.1; why.append(f"ADX {l['ADX']:.0f} trending")
    if "RS55" in l and not np.isnan(l["RS55"]):
        s += np.clip(l["RS55"], -15, 15)
        why.append(f"RS vs Nifty {l['RS55']:+.1f}%")
    dist_hi = 100 * (c / l["Hi52"] - 1)
    if dist_hi > -5:
        s += 5; why.append("near 52w high")
    elif 100 * (c / l["Lo52"] - 1) < 5:
        s -= 5; why.append("near 52w low")
    return float(np.clip(s, -100, 100)), why


def trend_table(stocks: dict, cfg) -> pd.DataFrame:
    rows = []
    for sym, d in stocks.items():
        if len(d) < 210:
            continue
        l = d.iloc[-1]
        if not _liquid(l, cfg):
            continue
        sc, why = trend_score(d)
        rows.append({"Symbol": sym, "Sector": SYMBOL_TO_SECTOR.get(sym, ""), "Close": round(l["Close"], 2),
                     "1D%": round(l["Ret1"], 2), "1M%": round(l["Ret20"], 2), "3M%": round(l["Ret60"], 2),
                     "RSI": round(l["RSI"], 1), "ADX": round(l["ADX"], 1), "RelVol": round(l["RelVol"], 2),
                     "From52wHi%": round(100 * (l["Close"] / l["Hi52"] - 1), 1),
                     "Score": round(sc), "Why": ", ".join(why[:6]),
                     "View": ("STRONG BULLISH" if sc >= 60 else "BULLISH" if sc >= 25 else
                              "STRONG BEARISH" if sc <= -60 else "BEARISH" if sc <= -25 else "NEUTRAL")})
    return pd.DataFrame(rows).sort_values("Score", ascending=False).reset_index(drop=True) if rows else pd.DataFrame()


# ---------------------------------------------------------------- swing setups
def _plan(side, entry, stop, target_r):
    risk = abs(entry - stop)
    tgt = entry + target_r * risk if side == "LONG" else entry - target_r * risk
    return round(entry, 2), round(stop, 2), round(tgt, 2), round(100 * risk / entry, 2)


def swing_setups(stocks: dict, cfg, bias: str = "both") -> pd.DataFrame:
    p = cfg["scanners"]["swing"]
    rows = []
    for sym, d in stocks.items():
        if len(d) < 210:
            continue
        l, prev = d.iloc[-1], d.iloc[-2]
        if not _liquid(l, cfg):
            continue
        c, a = l["Close"], l["ATR"]
        uptrend = c > l["EMA50"] > l["EMA200"] and l["EMA50"] > d["EMA50"].iloc[-20]
        downtrend = c < l["EMA50"] < l["EMA200"] and l["EMA50"] < d["EMA50"].iloc[-20]
        base_tight = (d["High"].tail(15).max() / d["Low"].tail(15).min() - 1) < 0.12
        setups = []

        # 1) Volume breakout from 20-day high (Darvas/O'Neil)
        if uptrend and c > l["Hi20"] and l["RelVol"] >= p["volume_surge"]:
            stop = max(l["Lo20"], c - p["atr_stop_mult"] * a)
            setups.append(("Breakout + volume", "LONG", d["High"].iloc[-1] * 1.002, stop, 80 + 10 * base_tight))
        # 2) Pullback to 20EMA in uptrend, RSI cooled to 40-55, bullish close
        if uptrend and abs(l["Low"] / l["EMA20"] - 1) < 0.015 and 40 <= l["RSI"] <= 58 and c > l["Open"]:
            setups.append(("Pullback to 20EMA", "LONG", l["High"] * 1.002, min(l["Low"], l["EMA50"]) - 0.2 * a, 75))
        # 3) Volatility contraction near highs (VCP-like): BB width at 6-month low, within 8% of 52w high
        if uptrend and l["BBW"] <= d["BBW"].tail(120).min() * 1.05 and c > 0.92 * l["Hi52"]:
            setups.append(("Squeeze near highs (VCP)", "LONG", d["High"].tail(10).max() * 1.002,
                           d["Low"].tail(10).min(), 70))
        # 4) 52-week-high breakout
        if c >= l["Hi52"] * 0.998 and l["RelVol"] > 1.2 and prev["Close"] < prev["Hi52"]:
            setups.append(("52-week high breakout", "LONG", l["High"] * 1.002, c - p["atr_stop_mult"] * a, 72))
        # 5) Bearish breakdown below 20-day low on volume
        if downtrend and c < l["Lo20"] and l["RelVol"] >= p["volume_surge"]:
            setups.append(("Breakdown + volume", "SHORT", l["Low"] * 0.998,
                           min(l["Hi20"], c + p["atr_stop_mult"] * a), 78))
        # 6) Pullback-to-20EMA short in downtrend (dead-cat bounce fails)
        if downtrend and abs(l["High"] / l["EMA20"] - 1) < 0.015 and 42 <= l["RSI"] <= 60 and c < l["Open"]:
            setups.append(("Rally into 20EMA fails", "SHORT", l["Low"] * 0.998, max(l["High"], l["EMA50"]) + 0.2 * a, 70))
        # 7) Oversold mean-reversion bounce in a long-term uptrend
        if c > l["EMA200"] and l["RSI"] < 32 and c > l["Open"]:
            setups.append(("Oversold bounce (above 200EMA)", "LONG", l["High"] * 1.002, l["Low"] - 0.5 * a, 60))

        for name, side, entry, stop, base in setups:
            if bias == "long" and side == "SHORT":
                base -= 15
            if bias == "short" and side == "LONG":
                base -= 15
            if (side == "LONG" and stop >= entry) or (side == "SHORT" and stop <= entry):
                continue
            e, s, t, risk_pct = _plan(side, entry, stop, p["target_r"])
            if risk_pct > 10:
                continue
            rows.append({"Symbol": sym, "Sector": SYMBOL_TO_SECTOR.get(sym, ""), "Setup": name, "Side": side,
                         "Close": round(c, 2), "Entry": e, "Stop": s, "Target": t, "Risk%": risk_pct,
                         "RSI": round(l["RSI"], 1), "RelVol": round(l["RelVol"], 2),
                         "Score": int(base + min(10, max(0, l["ADX"] - 20) / 2))})
    df = pd.DataFrame(rows)
    return df.sort_values("Score", ascending=False).reset_index(drop=True) if len(df) else df


# ---------------------------------------------------------------- intraday
def intraday_watchlist(stocks: dict, cfg, bias="both") -> pd.DataFrame:
    """Next-session candidates: high ATR%, liquid, with a directional edge + levels to trade."""
    p = cfg["scanners"]["intraday"]
    rows = []
    for sym, d in stocks.items():
        if len(d) < 60:
            continue
        l = d.iloc[-1]
        if not _liquid(l, cfg) or l["ATR%"] < p["min_atr_pct"]:
            continue
        piv = pivots_cpr(l["High"], l["Low"], l["Close"])
        cpr_w = 100 * (piv["TC"] - piv["BC"]) / piv["P"]
        tags, score, side = [], 0, "BOTH"
        if l["NR7"]:
            tags.append("NR7 (range expansion due)"); score += 15
        if l["InsideDay"]:
            tags.append("Inside day"); score += 10
        if cpr_w < 0.25:
            tags.append("Narrow CPR (trend day likely)"); score += 15
        if l["RelVol"] > 1.8:
            tags.append(f"Volume {l['RelVol']:.1f}x"); score += 10
        if l["Close"] > l["EMA20"] > l["EMA50"] and l["Close"] >= l["High"] - 0.25 * (l["High"] - l["Low"]):
            side = "LONG"; tags.append("Closed near high in uptrend"); score += 20
        elif l["Close"] < l["EMA20"] < l["EMA50"] and l["Close"] <= l["Low"] + 0.25 * (l["High"] - l["Low"]):
            side = "SHORT"; tags.append("Closed near low in downtrend"); score += 20
        if bias == "long" and side == "LONG" or bias == "short" and side == "SHORT":
            score += 10
        score += min(20, (l["ATR%"] - p["min_atr_pct"]) * 5)
        if not tags:
            continue
        rows.append({"Symbol": sym, "Sector": SYMBOL_TO_SECTOR.get(sym, ""), "Close": round(l["Close"], 2),
                     "Side": side, "ATR%": round(l["ATR%"], 2), "RelVol": round(l["RelVol"], 2),
                     "PDH": round(l["High"], 2), "PDL": round(l["Low"], 2),
                     "Pivot": round(piv["P"], 2), "R1": round(piv["R1"], 2), "S1": round(piv["S1"], 2),
                     "CPR%": round(cpr_w, 2),
                     "Plan": ("Buy above PDH, stop below Pivot" if side == "LONG" else
                              "Sell below PDL, stop above Pivot" if side == "SHORT" else
                              "Trade the 15-min opening-range break, either side"),
                     "Tags": "; ".join(tags), "Score": int(score)})
    df = pd.DataFrame(rows)
    return df.sort_values("Score", ascending=False).head(p["top_n"]).reset_index(drop=True) if len(df) else df


def opening_scan(quotes: pd.DataFrame) -> pd.DataFrame:
    """9:20 AM scan from live quotes (columns: Symbol, Open, High, Low, LTP, PrevClose).
    Open=Low → bullish, Open=High → bearish (classic Indian intraday filter)."""
    q = quotes.copy()
    tol = 0.0005
    q["Gap%"] = 100 * (q["Open"] / q["PrevClose"] - 1)
    q["Signal"] = np.where((q["Open"] - q["Low"]).abs() / q["Open"] < tol, "OPEN=LOW (bullish)",
                           np.where((q["High"] - q["Open"]).abs() / q["Open"] < tol, "OPEN=HIGH (bearish)", ""))
    return q[q["Signal"] != ""].sort_values("Gap%", ascending=False)
