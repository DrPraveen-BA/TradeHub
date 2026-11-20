"""Freshness guard — TradeHub never shows trade suggestions built on old data.

Rules
- Works out the latest COMPLETED NSE session (or today's live session during market hours) using the
  NSE trading-holiday list (fetched from NSE and cached monthly; holidays.csv is the fallback you can edit).
- Every data source is stamped with its "as of" time and checked against what it should be:
    prices (daily candles)  → must include the latest session
    F&O bhavcopy            → must be the latest session's file
    option chain            → must be from the latest session
    FII/DII                 → latest session or the one before (NSE publishes ~6 PM)
    IPO GMP                 → updated within 2 days
    news                    → items older than 48 h are dropped
    crypto / forex / commodities → last bar within 1–3 days (24×7 / 24×5 markets)
- A source that fails the check is marked STALE: its section shows a red banner, and trade ideas that
  depend on it are switched off (Best ideas, futures, options, live scanner) until a fresh run succeeds.
- Caches are reused only if written after the last session's close (15:30 IST), never across days.
"""
from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pandas as pd

HOLIDAYS_CSV = Path("holidays.csv")
CACHE = Path("data/nse_holidays.json")
MARKET_OPEN, MARKET_CLOSE = time(9, 15), time(15, 30)


def _fetch_nse_holidays() -> set[date]:
    try:
        if CACHE.exists() and datetime.now() - datetime.fromtimestamp(CACHE.stat().st_mtime) < timedelta(days=30):
            return {date.fromisoformat(d) for d in json.loads(CACHE.read_text())}
        import requests
        from .data import NSE_HEADERS
        s = requests.Session()
        s.headers.update(NSE_HEADERS)
        s.get("https://www.nseindia.com", timeout=10)
        js = s.get("https://www.nseindia.com/api/holiday-master?type=trading", timeout=12).json()
        days = set()
        for row in js.get("CM", js.get("FO", [])):
            try:
                days.add(datetime.strptime(row["tradingDate"], "%d-%b-%Y").date())
            except Exception:
                pass
        if days:
            CACHE.parent.mkdir(exist_ok=True)
            CACHE.write_text(json.dumps(sorted(d.isoformat() for d in days)))
        return days
    except Exception:
        return set()


def holidays() -> set[date]:
    days = _fetch_nse_holidays()
    if HOLIDAYS_CSV.exists():
        try:
            days |= set(pd.to_datetime(pd.read_csv(HOLIDAYS_CSV)["date"]).dt.date)
        except Exception:
            pass
    return days


def is_trading_day(d: date, hol: set[date] | None = None) -> bool:
    hol = holidays() if hol is None else hol
    return d.weekday() < 5 and d not in hol


def expected_session(now: datetime | None = None) -> tuple[date, bool]:
    """(session date whose data must be present, market_open_now)."""
    now = now or datetime.now()
    hol = holidays()
    d = now.date()
    if is_trading_day(d, hol) and now.time() >= MARKET_OPEN:
        return d, now.time() <= MARKET_CLOSE
    d -= timedelta(days=1)
    while not is_trading_day(d, hol):
        d -= timedelta(days=1)
    return d, False


def last_close_dt(now: datetime | None = None) -> datetime:
    d, live = expected_session(now)
    if live:   # during the session the last completed close is the previous trading day
        p = d - timedelta(days=1)
        hol = holidays()
        while not is_trading_day(p, hol):
            p -= timedelta(days=1)
        return datetime.combine(p, MARKET_CLOSE)
    return datetime.combine(d, MARKET_CLOSE)


class Report:
    """Collects per-source freshness checks for the dashboard banner."""

    def __init__(self, now: datetime | None = None):
        self.now = now or datetime.now()
        self.session, self.live = expected_session(self.now)
        self.items: list[dict] = []

    def check(self, source: str, as_of, required, critical=False, note="") -> bool:
        ok = as_of is not None and required is not None and pd.Timestamp(as_of).date() >= pd.Timestamp(required).date()
        self.items.append({"Source": source, "As of": str(pd.Timestamp(as_of).date()) if as_of is not None else "—",
                           "Required": str(pd.Timestamp(required).date()) if required is not None else "—",
                           "Status": "OK" if ok else "STALE", "Critical": critical, "Note": note})
        return ok

    def stale(self, source: str) -> bool:
        return any(i["Source"] == source and i["Status"] == "STALE" for i in self.items)

    @property
    def tradeable(self) -> bool:
        return not any(i["Critical"] and i["Status"] == "STALE" for i in self.items)

    def table(self) -> pd.DataFrame:
        return pd.DataFrame(self.items)
