"""Candlestick pattern recognition (Nison, "Japanese Candlestick Charting Techniques").

Patterns only matter in context: a hammer at support in an uptrend is a signal; a hammer in
the middle of nowhere is noise. `detect()` returns the raw patterns; strategies.py weighs them
by location (near support/resistance, 20/50 EMA, Bollinger bands) and trend.
"""
from __future__ import annotations

import pandas as pd

BULL = "bullish"
BEAR = "bearish"


def detect(df: pd.DataFrame, lookback: int = 3) -> list[dict]:
    """Patterns completed on the last `lookback` candles: [{date, name, bias, strength}]."""
    o, h, l, c = df["Open"], df["High"], df["Low"], df["Close"]
    body = (c - o).abs()
    rng = (h - l).replace(0, 1e-9)
    upper = h - pd.concat([o, c], axis=1).max(axis=1)
    lower = pd.concat([o, c], axis=1).min(axis=1) - l
    avg_body = body.rolling(14).mean()
    trend_dn = c.shift(1) < c.shift(1).rolling(10).mean()
    trend_up = c.shift(1) > c.shift(1).rolling(10).mean()
    out = []
    n = len(df)
    for i in range(max(3, n - lookback), n):
        dt = df.index[i]
        bull, bear = c.iloc[i] > o.iloc[i], c.iloc[i] < o.iloc[i]
        pb, pbull, pbear = body.iloc[i - 1], c.iloc[i - 1] > o.iloc[i - 1], c.iloc[i - 1] < o.iloc[i - 1]
        add = lambda name, bias, s: out.append({"date": dt, "name": name, "bias": bias, "strength": s})
        if body.iloc[i] < 0.1 * rng.iloc[i]:
            add("Doji (indecision)", "neutral", 1)
        if lower.iloc[i] > 2 * body.iloc[i] and upper.iloc[i] < 0.5 * body.iloc[i] + 1e-9 and trend_dn.iloc[i]:
            add("Hammer", BULL, 2)
        if lower.iloc[i] > 2 * body.iloc[i] and upper.iloc[i] < 0.5 * body.iloc[i] + 1e-9 and trend_up.iloc[i]:
            add("Hanging man", BEAR, 1)
        if upper.iloc[i] > 2 * body.iloc[i] and lower.iloc[i] < 0.5 * body.iloc[i] + 1e-9 and trend_up.iloc[i]:
            add("Shooting star", BEAR, 2)
        if upper.iloc[i] > 2 * body.iloc[i] and lower.iloc[i] < 0.5 * body.iloc[i] + 1e-9 and trend_dn.iloc[i]:
            add("Inverted hammer", BULL, 1)
        if bull and pbear and c.iloc[i] >= o.iloc[i - 1] and o.iloc[i] <= c.iloc[i - 1] and body.iloc[i] > pb:
            add("Bullish engulfing", BULL, 3)
        if bear and pbull and o.iloc[i] >= c.iloc[i - 1] and c.iloc[i] <= o.iloc[i - 1] and body.iloc[i] > pb:
            add("Bearish engulfing", BEAR, 3)
        if bull and pbear and o.iloc[i] < l.iloc[i - 1] and c.iloc[i] > (o.iloc[i - 1] + c.iloc[i - 1]) / 2 and c.iloc[i] < o.iloc[i - 1]:
            add("Piercing line", BULL, 2)
        if bear and pbull and o.iloc[i] > h.iloc[i - 1] and c.iloc[i] < (o.iloc[i - 1] + c.iloc[i - 1]) / 2 and c.iloc[i] > o.iloc[i - 1]:
            add("Dark cloud cover", BEAR, 2)
        if body.iloc[i] > 1.8 * avg_body.iloc[i] and upper.iloc[i] < 0.05 * rng.iloc[i] and lower.iloc[i] < 0.05 * rng.iloc[i]:
            add("Bullish marubozu" if bull else "Bearish marubozu", BULL if bull else BEAR, 2)
        if h.iloc[i] < h.iloc[i - 1] and l.iloc[i] > l.iloc[i - 1]:
            add("Inside bar (breakout pending)", "neutral", 1)
        # three-candle patterns
        b2 = body.iloc[i - 1] < 0.4 * body.iloc[i - 2]
        if c.iloc[i - 2] < o.iloc[i - 2] and b2 and bull and c.iloc[i] > (o.iloc[i - 2] + c.iloc[i - 2]) / 2:
            add("Morning star", BULL, 3)
        if c.iloc[i - 2] > o.iloc[i - 2] and b2 and bear and c.iloc[i] < (o.iloc[i - 2] + c.iloc[i - 2]) / 2:
            add("Evening star", BEAR, 3)
        if all(c.iloc[j] > o.iloc[j] and c.iloc[j] > c.iloc[j - 1] for j in (i - 2, i - 1, i)) and \
                all(body.iloc[j] > 0.6 * rng.iloc[j] for j in (i - 2, i - 1, i)):
            add("Three white soldiers", BULL, 3)
        if all(c.iloc[j] < o.iloc[j] and c.iloc[j] < c.iloc[j - 1] for j in (i - 2, i - 1, i)) and \
                all(body.iloc[j] > 0.6 * rng.iloc[j] for j in (i - 2, i - 1, i)):
            add("Three black crows", BEAR, 3)
    return out


def markers(df: pd.DataFrame, bars: int = 120) -> list[dict]:
    """Pattern markers over the last `bars` candles for charting (strength ≥ 2 only)."""
    res = []
    sub = df.tail(bars + 3)
    for i in range(3, len(sub)):
        for p in detect(sub.iloc[: i + 1], lookback=1):
            if p["strength"] >= 2:
                res.append({"t": p["date"].strftime("%Y-%m-%d"), "n": p["name"], "b": p["bias"]})
    return res
