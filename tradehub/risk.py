"""Risk management — the part that keeps you in the game.

Rules enforced:
- Fixed-fractional sizing: qty = (capital × risk% × regime multiplier) / (entry − stop)
- Position value capped at 25% of capital (delivery) to avoid concentration
- Portfolio heat (sum of open risk) ≤ max_portfolio_heat_pct
- Daily loss limit → kill switch (no new orders for the day)
- Zerodha-style cost model for realistic P&L (brokerage, STT, exchange, GST, stamp, SEBI)
"""
from __future__ import annotations

import math


def position_size(cfg, entry: float, stop: float, regime_mult: float = 1.0, intraday=False) -> dict:
    a = cfg["account"]
    cap = a["capital"]
    risk_amt = cap * a["risk_per_trade_pct"] / 100 * regime_mult
    per_share = abs(entry - stop)
    if per_share <= 0:
        return {"qty": 0, "reason": "stop equals entry"}
    qty = math.floor(risk_amt / per_share)
    max_val = cap * (a.get("intraday_leverage", 5) if intraday else 0.25)
    qty = min(qty, math.floor(max_val / entry))
    return {"qty": int(qty), "risk_amt": round(qty * per_share), "position_value": round(qty * entry),
            "pct_of_capital": round(100 * qty * entry / cap, 1)}


def costs(buy_value: float, sell_value: float, kind: str = "delivery") -> float:
    """Approximate Zerodha charges (2026 schedule; verify on zerodha.com/charges)."""
    turnover = buy_value + sell_value
    if kind == "delivery":
        brokerage = 0
        stt = 0.001 * turnover
        exch = 0.0000297 * turnover
        stamp = 0.00015 * buy_value
    elif kind == "intraday":
        brokerage = min(20, 0.0003 * buy_value) + min(20, 0.0003 * sell_value)
        stt = 0.00025 * sell_value
        exch = 0.0000297 * turnover
        stamp = 0.00003 * buy_value
    elif kind == "futures":
        brokerage = min(20, 0.0003 * buy_value) + min(20, 0.0003 * sell_value)
        stt = 0.0002 * sell_value
        exch = 0.0000173 * turnover
        stamp = 0.00002 * buy_value
    else:  # options (values = premium)
        brokerage = 40
        stt = 0.001 * sell_value
        exch = 0.0003503 * turnover
        stamp = 0.00003 * buy_value
    sebi = 0.000001 * turnover
    gst = 0.18 * (brokerage + exch + sebi)
    return round(brokerage + stt + exch + stamp + sebi + gst, 2)


class RiskGuard:
    """Stateful guard used by the broker layer before every order."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.realised_today = 0.0
        self.open_risk = 0.0
        self.open_positions = 0

    @property
    def killed(self) -> bool:
        lim = self.cfg["account"]["capital"] * self.cfg["account"]["daily_loss_limit_pct"] / 100
        return self.realised_today <= -lim

    def can_open(self, risk_amt: float) -> tuple[bool, str]:
        a = self.cfg["account"]
        if self.killed:
            return False, "Daily loss limit hit — kill switch ON"
        if self.open_positions >= a["max_open_positions"]:
            return False, "Max open positions reached"
        if self.open_risk + risk_amt > a["capital"] * a["max_portfolio_heat_pct"] / 100:
            return False, "Portfolio heat limit"
        return True, "ok"

    def on_open(self, risk_amt):
        self.open_positions += 1
        self.open_risk += risk_amt

    def on_close(self, risk_amt, pnl):
        self.open_positions = max(0, self.open_positions - 1)
        self.open_risk = max(0.0, self.open_risk - risk_amt)
        self.realised_today += pnl
