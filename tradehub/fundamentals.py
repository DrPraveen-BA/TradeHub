"""Long-term investing screen: Quality × Growth × Value × Momentum (a simple multi-factor model).

Factor evidence: Fama-French (value, profitability), Asness et al. "Quality Minus Junk",
Jegadeesh-Titman (12-1 momentum). Indian factor indices (Nifty200 Quality30, Momentum30,
Value30) are built on the same ideas.

Each factor is ranked as a percentile inside the universe, then blended:
  Quality 35% (ROE, margins, low debt) | Growth 25% (revenue & earnings growth)
  Value 20% (low PE / PB / EV-EBITDA)  | Momentum 20% (6- and 12-month return, above 200EMA)
Red flags (very high debt, negative earnings, falling knife) are listed, not hidden.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .universe import SYMBOL_TO_SECTOR

FIN_SECTORS = {"Banks", "Financials"}   # debt/equity is meaningless for lenders


def _pct(s: pd.Series, higher_better=True):
    r = s.rank(pct=True, na_option="keep")
    return (r if higher_better else 1 - r).fillna(0.4)


def longterm_screen(fund: pd.DataFrame, stocks: dict, cfg) -> pd.DataFrame:
    if fund is None or fund.empty:
        return pd.DataFrame()
    f = fund.copy()
    f["Sector"] = [SYMBOL_TO_SECTOR.get(s, "") for s in f.index]
    f["MCapCr"] = f["marketCap"] / 1e7
    f = f[f["MCapCr"] >= cfg["longterm"]["min_market_cap_cr"]]
    mom6, mom12, above200 = {}, {}, {}
    for s in f.index:
        d = stocks.get(s)
        if d is None or len(d) < 130:
            continue
        mom6[s] = d["Ret120"].iloc[-1]
        mom12[s] = (d["Close"].iloc[-21] / d["Close"].iloc[0] - 1) * 100 if len(d) > 240 else np.nan
        above200[s] = d["Close"].iloc[-1] > d["EMA200"].iloc[-1]
    f["Mom6M%"] = pd.Series(mom6)
    f["Mom12M%"] = pd.Series(mom12)
    f["Above200"] = pd.Series(above200)

    de = f["debtToEquity"].where(~f["Sector"].isin(FIN_SECTORS))
    quality = (_pct(f["returnOnEquity"]) * 0.45 + _pct(f["profitMargins"]) * 0.3 + _pct(de, False) * 0.25)
    growth = _pct(f["revenueGrowth"]) * 0.5 + _pct(f["earningsGrowth"]) * 0.5
    pe = f["trailingPE"].where(f["trailingPE"] > 0)
    value = _pct(pe, False) * 0.5 + _pct(f["priceToBook"], False) * 0.25 + _pct(f["enterpriseToEbitda"], False) * 0.25
    momentum = _pct(f["Mom6M%"]) * 0.5 + _pct(f["Mom12M%"]) * 0.3 + f["Above200"].fillna(False).astype(float) * 0.2
    f["Quality"] = (quality * 100).round()
    f["Growth"] = (growth * 100).round()
    f["Value"] = (value * 100).round()
    f["Momentum"] = (momentum * 100).round()
    f["Score"] = (0.35 * f["Quality"] + 0.25 * f["Growth"] + 0.2 * f["Value"] + 0.2 * f["Momentum"]).round(1)

    def flags(r):
        out = []
        if r["Sector"] not in FIN_SECTORS and (r["debtToEquity"] or 0) > 150:
            out.append("high debt")
        if (r["trailingPE"] or 0) <= 0:
            out.append("loss-making / no PE")
        if (r["trailingPE"] or 0) > 80:
            out.append("PE > 80")
        if r["Above200"] is False or r["Above200"] == 0:
            out.append("below 200EMA")
        if (r["earningsGrowth"] or 0) < -0.15:
            out.append("earnings falling")
        return ", ".join(out)

    f["RedFlags"] = f.apply(flags, axis=1)
    f["ROE%"] = (f["returnOnEquity"] * 100).round(1)
    f["RevGr%"] = (f["revenueGrowth"] * 100).round(1)
    f["EPSGr%"] = (f["earningsGrowth"] * 100).round(1)
    f["PE"] = f["trailingPE"].round(1)
    f["D/E"] = f["debtToEquity"].round(0)
    cols = ["Sector", "MCapCr", "PE", "ROE%", "RevGr%", "EPSGr%", "D/E", "Mom6M%",
            "Quality", "Growth", "Value", "Momentum", "Score", "RedFlags"]
    out = f[cols].copy()
    out["MCapCr"] = out["MCapCr"].round(0)
    out["Mom6M%"] = out["Mom6M%"].round(1)
    out = out.sort_values("Score", ascending=False)
    out.index.name = "Symbol"
    return out.reset_index()
