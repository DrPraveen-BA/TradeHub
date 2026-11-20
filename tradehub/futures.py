"""Futures trade ideas — stock and index futures.

A futures idea needs four things to line up (this is how prop desks screen):
  1. Positioning: OI build-up agrees with the direction (long build-up / short covering for longs;
     short build-up / long unwinding for shorts) — from NSE's F&O bhavcopy.
  2. Price structure: the multi-strategy swing score agrees (trend, breakout, momentum, volume).
  3. Market & sector: the regime and sector rotation don't fight the trade.
  4. Affordable risk: with the lot size, a stop at 1.5×ATR must cost ≤ your per-trade risk.
     If even one lot is too much, the idea is shown with "use an option spread instead".

Margin shown is an ESTIMATE (≈18% of contract value for stocks, ≈12% for indices). Check the exact
SPAN + exposure margin in Zerodha's margin calculator before trading. Futures have unlimited loss
potential; always place the stop as an order, not in your head.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .universe import SYMBOL_TO_SECTOR

INDEX_FUT = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50"}
LONG_OI = {"LONG BUILDUP": 1.0, "SHORT COVERING": 0.6}
SHORT_OI = {"SHORT BUILDUP": 1.0, "LONG UNWINDING": 0.6}


def contract_meta(bhav: pd.DataFrame) -> pd.DataFrame:
    fut = bhav[bhav["FinInstrmTp"].isin(["STF", "IDF"])].copy()
    if fut.empty:
        return pd.DataFrame()
    fut = fut.sort_values("XpryDt")
    near = fut.groupby("TckrSymb").first()
    nxt = fut.groupby("TckrSymb").nth(1)
    out = pd.DataFrame(index=near.index)
    out["Expiry"] = near["XpryDt"]
    out["FutClose"] = near["ClsPric"]
    out["Spot"] = near["UndrlygPric"]
    lot_col = next((c for c in ("NewBrdLotQty", "MktLot", "LotSize") if c in near.columns), None)
    out["Lot"] = near[lot_col] if lot_col else np.nan
    out["Basis%"] = 100 * (out["FutClose"] / out["Spot"] - 1)
    if len(nxt):
        nxt = nxt.set_index("TckrSymb") if "TckrSymb" in nxt.columns else nxt
        out["NextOI"] = nxt["OpnIntrst"].reindex(out.index)
        out["Rollover%"] = 100 * out["NextOI"] / (out["NextOI"] + near["OpnIntrst"])
    return out


def ideas(buildup: pd.DataFrame, bhav: pd.DataFrame | None, analyses: dict, sectors: pd.DataFrame,
          regime: dict, cfg: dict, ban: list[str]) -> pd.DataFrame:
    if buildup is None or buildup.empty:
        return pd.DataFrame()
    meta = contract_meta(bhav) if bhav is not None else pd.DataFrame()
    lead = set(sectors[sectors["Quadrant"].isin(["LEADING", "IMPROVING"])]["Sector"]) if len(sectors) else set()
    lag = set(sectors[sectors["Quadrant"].isin(["LAGGING", "WEAKENING"])]["Sector"]) if len(sectors) else set()
    risk_budget = cfg["account"]["capital"] * cfg["account"]["risk_per_trade_pct"] / 100 * regime.get("size_multiplier", 1)
    rows = []
    for _, b in buildup.iterrows():
        sym = b["Symbol"]
        if sym in ban or sym not in analyses:
            continue
        a = analyses[sym]
        sw = a["swing"]
        sig = b["Signal"]
        side = "LONG" if sig in LONG_OI else "SHORT" if sig in SHORT_OI else None
        if side is None:
            continue
        oi_w = (LONG_OI if side == "LONG" else SHORT_OI)[sig]
        price_agree = sw["score"] if side == "LONG" else -sw["score"]
        if price_agree < 20:
            continue
        sec = SYMBOL_TO_SECTOR.get(sym, "")
        sec_pts = 10 if (side == "LONG" and sec in lead) or (side == "SHORT" and sec in lag) else \
            -10 if (side == "LONG" and sec in lag) or (side == "SHORT" and sec in lead) else 0
        reg_pts = 10 if regime.get("bias") == side.lower() else -10 if regime.get("bias") in ("long", "short") else 0
        score = 0.45 * price_agree + 30 * oi_w + min(15, abs(b["OI%"])) + sec_pts + reg_pts
        d = a["df"]
        l = d.iloc[-1]
        atr = l["ATR"]
        m = meta.loc[sym] if sym in meta.index else None
        px = float(m["FutClose"]) if m is not None and not pd.isna(m["FutClose"]) else float(l["Close"])
        if abs(px / l["Close"] - 1) > 0.05:   # stale/mismatched contract data: fall back to cash price
            px = float(l["Close"])
        stop = px - 1.5 * atr if side == "LONG" else px + 1.5 * atr
        risk_ps = abs(px - stop)
        lot = int(m["Lot"]) if m is not None and not pd.isna(m["Lot"]) else None
        lots = math.floor(risk_budget / (risk_ps * lot)) if lot else None
        margin_pct = 0.12 if sym in INDEX_FUT else 0.18
        rows.append({
            "Symbol": sym, "Sector": sec, "Side": side, "OI signal": sig, "OI%": b["OI%"], "Price%": b["Price%"],
            "Swing score": sw["score"], "Fut price": round(px, 2), "Stop": round(stop, 2),
            "T1": round(px + (2 if side == "LONG" else -2) * risk_ps, 2),
            "T2": round(px + (3 if side == "LONG" else -3) * risk_ps, 2),
            "Lot": lot, "Lots @ your risk": lots,
            "Risk/lot ₹": round(risk_ps * lot) if lot else None,
            "Contract ₹": round(px * lot) if lot else None,
            "Est. margin ₹": round(px * lot * margin_pct) if lot else None,
            "Basis%": round(float(m["Basis%"]), 2) if m is not None else None,
            "Rollover%": round(float(m["Rollover%"]), 1) if m is not None and "Rollover%" in m and not pd.isna(m.get("Rollover%")) else None,
            "Expiry": m["Expiry"] if m is not None else None,
            "Score": round(float(np.clip(score, 0, 100))),
            "Note": ("Too big for your risk at 1 lot — use a defined-risk option spread instead"
                     if lots == 0 else "Place stop as SL-M order immediately after entry"),
        })
    df = pd.DataFrame(rows)
    return df.sort_values("Score", ascending=False).reset_index(drop=True) if len(df) else df
