"""Sector rotation — Relative Rotation Graph (RRG) style quadrants.

RS-Ratio    = sector price / Nifty, normalised to 100 (above 100 = outperforming)
RS-Momentum = rate of change of RS-Ratio (above 100 = improving)

Quadrants: LEADING (both >100) → WEAKENING → LAGGING → IMPROVING → LEADING ...
Trade longs in Leading/Improving sectors, shorts in Lagging/Weakening.
"""
from __future__ import annotations

import pandas as pd

from .universe import SECTORS


def _rrg(series: pd.Series, bench: pd.Series, n: int = 50, m: int = 10):
    b = bench.reindex(series.index).ffill()
    rs = 100 * series / b
    ratio = 100 + (rs - rs.rolling(n).mean()) / rs.rolling(n).std()
    mom = 100 + (ratio - ratio.shift(m)) / ratio.rolling(n).std().replace(0, 1)
    return float(ratio.iloc[-1]), float(mom.iloc[-1])


def quadrant(r, m):
    if r >= 100 and m >= 100:
        return "LEADING"
    if r >= 100:
        return "WEAKENING"
    if m >= 100:
        return "IMPROVING"
    return "LAGGING"


def sector_table(stocks: dict[str, pd.DataFrame], nifty: pd.DataFrame) -> pd.DataFrame:
    """Builds equal-weight sector baskets from member stocks (works even without index tickers)."""
    rows = []
    bench = nifty["Close"]
    for sec, syms in SECTORS.items():
        closes = [stocks[s]["Close"] / stocks[s]["Close"].iloc[0] for s in syms if s in stocks and len(stocks[s]) > 80]
        if len(closes) < 2:
            continue
        basket = pd.concat(closes, axis=1).ffill().mean(axis=1)
        try:
            r, m = _rrg(basket, bench)
        except Exception:
            continue
        members = [stocks[s].iloc[-1] for s in syms if s in stocks]
        rows.append({
            "Sector": sec, "1D%": round(basket.pct_change().iloc[-1] * 100, 2),
            "1W%": round((basket.iloc[-1] / basket.iloc[-6] - 1) * 100, 2),
            "1M%": round((basket.iloc[-1] / basket.iloc[-21] - 1) * 100, 2),
            "3M%": round((basket.iloc[-1] / basket.iloc[-63] - 1) * 100, 2),
            "RS-Ratio": round(r, 1), "RS-Mom": round(m, 1), "Quadrant": quadrant(r, m),
            "%>50EMA": round(100 * sum(x["Close"] > x["EMA50"] for x in members) / max(len(members), 1)),
            "Stocks": len(members),
        })
    df = pd.DataFrame(rows)
    if len(df):
        order = {"LEADING": 0, "IMPROVING": 1, "WEAKENING": 2, "LAGGING": 3}
        df["_o"] = df["Quadrant"].map(order)
        df = df.sort_values(["_o", "1M%"], ascending=[True, False]).drop(columns="_o")
    return df.reset_index(drop=True)
