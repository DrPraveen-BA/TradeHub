"""Trade journal (CSV) + performance analytics by setup, side, day-of-week.

Log trades with:  python run.py journal add --symbol SBIN --side LONG --setup "Breakout + volume"
                    --entry 1135 --stop 1110 --exit 1180 --qty 40 --kind intraday --notes "..."
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd

from .risk import costs

COLS = ["Date", "Symbol", "Side", "Setup", "Kind", "Qty", "Entry", "Stop", "Exit", "PnL", "R", "Notes"]
PATH = Path("journal/trades.csv")


def load() -> pd.DataFrame:
    if PATH.exists():
        return pd.read_csv(PATH)
    return pd.DataFrame(columns=COLS)


def add(symbol, side, setup, entry, stop, exit_, qty, kind="intraday", notes="", date=None):
    df = load()
    side = side.upper()
    gross = (exit_ - entry) * qty if side == "LONG" else (entry - exit_) * qty
    buy, sell = (entry * qty, exit_ * qty) if side == "LONG" else (exit_ * qty, entry * qty)
    net = gross - costs(buy, sell, kind)
    r = net / (abs(entry - stop) * qty) if entry != stop else 0
    row = {"Date": date or datetime.now().strftime("%Y-%m-%d"), "Symbol": symbol.upper(), "Side": side,
           "Setup": setup, "Kind": kind, "Qty": qty, "Entry": entry, "Stop": stop, "Exit": exit_,
           "PnL": round(net, 2), "R": round(r, 2), "Notes": notes}
    df = pd.concat([df, pd.DataFrame([row])], ignore_index=True)
    PATH.parent.mkdir(exist_ok=True)
    df.to_csv(PATH, index=False)
    return row


def analytics(df: pd.DataFrame | None = None) -> dict:
    df = load() if df is None else df
    if df.empty:
        return {"trades": 0}
    df["Date"] = pd.to_datetime(df["Date"])
    by_setup = df.groupby("Setup").agg(Trades=("R", "size"), WinRate=("PnL", lambda x: round(100 * (x > 0).mean())),
                                       AvgR=("R", "mean"), PnL=("PnL", "sum")).round(2).sort_values("PnL", ascending=False)
    by_dow = df.groupby(df["Date"].dt.day_name()).agg(Trades=("R", "size"), AvgR=("R", "mean"),
                                                       PnL=("PnL", "sum")).round(2)
    eq = df.sort_values("Date")["PnL"].cumsum()
    return {"trades": len(df), "win_rate%": round(100 * (df["PnL"] > 0).mean(), 1),
            "avg_R": round(df["R"].mean(), 2), "net_pnl": round(df["PnL"].sum()),
            "best_setup": by_setup.index[0] if len(by_setup) else None,
            "worst_setup": by_setup.index[-1] if len(by_setup) else None,
            "max_dd": round((eq - eq.cummax()).min()), "by_setup": by_setup, "by_dow": by_dow,
            "recent": df.sort_values("Date", ascending=False).head(15)}
