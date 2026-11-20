"""Event-driven daily backtester for the swing rules — test before you trust.

For each signal day t the trade enters on day t+1 only if price touches the entry trigger,
then exits at stop, target, or after `max_hold` days (time stop), whichever comes first.
Same-bar stop+target ambiguity is resolved pessimistically (stop first). Costs included.

Outputs: trade list + stats (win rate, avg R, expectancy, profit factor, max drawdown, CAGR).
Walk-forward: run on an in-sample period, then check the out-of-sample period separately —
if results collapse out-of-sample, the rule is curve-fit.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .indicators import enrich
from .risk import costs

STRATEGIES = {}


def strategy(name):
    def deco(fn):
        STRATEGIES[name] = fn
        return fn
    return deco


@strategy("breakout")
def sig_breakout(d, i, p):
    l = d.iloc[i]
    up = l["Close"] > l["EMA50"] > l["EMA200"]
    if up and l["Close"] > l["Hi20"] and l["RelVol"] >= p.get("volume_surge", 1.5):
        return "LONG", l["High"] * 1.002, max(l["Lo20"], l["Close"] - 1.5 * l["ATR"])
    return None


@strategy("pullback20")
def sig_pullback(d, i, p):
    l = d.iloc[i]
    up = l["Close"] > l["EMA50"] > l["EMA200"]
    if up and abs(l["Low"] / l["EMA20"] - 1) < 0.015 and 40 <= l["RSI"] <= 58 and l["Close"] > l["Open"]:
        return "LONG", l["High"] * 1.002, min(l["Low"], l["EMA50"]) - 0.2 * l["ATR"]
    return None


@strategy("breakdown")
def sig_breakdown(d, i, p):
    l = d.iloc[i]
    dn = l["Close"] < l["EMA50"] < l["EMA200"]
    if dn and l["Close"] < l["Lo20"] and l["RelVol"] >= p.get("volume_surge", 1.5):
        return "SHORT", l["Low"] * 0.998, min(l["Hi20"], l["Close"] + 1.5 * l["ATR"])
    return None


@strategy("supertrend")
def sig_supertrend(d, i, p):
    l, pr = d.iloc[i], d.iloc[i - 1]
    if l["STdir"] > 0 and pr["STdir"] < 0 and l["Close"] > l["EMA200"]:
        return "LONG", l["High"] * 1.001, l["ST"]
    return None


def run(stocks: dict, strat: str = "breakout", target_r: float = 2.0, max_hold: int = 15,
        risk_per_trade: float = 10000, start=None, end=None, params=None) -> tuple[pd.DataFrame, dict]:
    fn = STRATEGIES[strat]
    params = params or {}
    trades = []
    for sym, raw in stocks.items():
        d = raw if "EMA200" in raw else enrich(raw)
        if start:
            d = d[d.index >= pd.Timestamp(start) - pd.Timedelta(days=0)]
        if end:
            d = d[d.index <= pd.Timestamp(end)]
        if len(d) < 220:
            continue
        i, n = 200, len(d)
        while i < n - 1:
            sig = fn(d, i, params)
            if not sig:
                i += 1
                continue
            side, entry, stop = sig
            nxt = d.iloc[i + 1]
            triggered = nxt["High"] >= entry if side == "LONG" else nxt["Low"] <= entry
            if not triggered or (side == "LONG" and stop >= entry) or (side == "SHORT" and stop <= entry):
                i += 1
                continue
            fill = max(entry, nxt["Open"]) if side == "LONG" else min(entry, nxt["Open"])
            risk = abs(fill - stop)
            target = fill + target_r * risk if side == "LONG" else fill - target_r * risk
            exit_px, reason, j = None, "time", i + 1
            for j in range(i + 1, min(i + 1 + max_hold, n)):
                b = d.iloc[j]
                hit_stop = b["Low"] <= stop if side == "LONG" else b["High"] >= stop
                hit_tgt = b["High"] >= target if side == "LONG" else b["Low"] <= target
                if hit_stop:
                    exit_px, reason = (min(stop, b["Open"]) if side == "LONG" else max(stop, b["Open"])), "stop"
                    break
                if hit_tgt:
                    exit_px, reason = (max(target, b["Open"]) if side == "LONG" else min(target, b["Open"])), "target"
                    break
            if exit_px is None:
                exit_px = d.iloc[j]["Close"]
            qty = max(1, int(risk_per_trade / risk))
            gross = (exit_px - fill) * qty if side == "LONG" else (fill - exit_px) * qty
            kind = "delivery" if side == "LONG" else "futures"
            net = gross - costs(fill * qty, exit_px * qty, kind)
            trades.append({"Symbol": sym, "Side": side, "EntryDate": d.index[i + 1].date(), "Entry": round(fill, 2),
                           "Stop": round(stop, 2), "Target": round(target, 2), "ExitDate": d.index[j].date(),
                           "Exit": round(exit_px, 2), "Reason": reason, "Days": j - i,
                           "R": round(net / (risk * qty), 2), "PnL": round(net)})
            i = j + 1   # one position per symbol at a time
    tr = pd.DataFrame(trades)
    return tr, stats(tr, risk_per_trade)


def stats(tr: pd.DataFrame, risk_per_trade: float, capital: float = 1_000_000) -> dict:
    if tr.empty:
        return {"trades": 0}
    tr = tr.sort_values("ExitDate")
    wins = tr[tr["PnL"] > 0]
    losses = tr[tr["PnL"] <= 0]
    equity = capital + tr["PnL"].cumsum()
    dd = (equity / equity.cummax() - 1).min() * 100
    years = max((pd.Timestamp(tr["ExitDate"].max()) - pd.Timestamp(tr["EntryDate"].min())).days / 365, 0.25)
    cagr = ((equity.iloc[-1] / capital) ** (1 / years) - 1) * 100
    pf = wins["PnL"].sum() / abs(losses["PnL"].sum()) if len(losses) and losses["PnL"].sum() != 0 else np.inf
    out = {"trades": int(len(tr)), "win_rate%": round(100 * len(wins) / len(tr), 1),
            "avg_R": round(tr["R"].mean(), 2), "expectancy_R": round(tr["R"].mean(), 2),
            "avg_win_R": round(wins["R"].mean(), 2) if len(wins) else 0,
            "avg_loss_R": round(losses["R"].mean(), 2) if len(losses) else 0,
            "profit_factor": round(pf, 2), "net_pnl": int(tr["PnL"].sum()), "max_dd%": round(dd, 1),
            "cagr%_on_10L": round(cagr, 1), "avg_days": round(tr["Days"].mean(), 1),
            "verdict": ("EDGE — paper-trade it" if tr["R"].mean() > 0.25 and pf > 1.4 and len(tr) >= 30 else
                        "MARGINAL — refine" if tr["R"].mean() > 0 else "NO EDGE — don't trade")}
    return {k: (float(v) if isinstance(v, (np.floating,)) else v) for k, v in out.items()}
