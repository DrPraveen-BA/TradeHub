"""TradeHub daily home page — `reports/site/index.html`, rebuilt by every `daily` / `premarket` run.

The page itself is `site_template.html` (one self-contained file, fonts from Google). This module turns the
pipeline context into a small JSON payload and drops it into the template, so the page always shows the
latest run and says plainly when any critical data is stale.
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path

import pandas as pd

TEMPLATE = Path(__file__).with_name("site_template.html")


def _clean(x):
    """JSON-safe: numpy → python, NaN → None, dates → str."""
    if isinstance(x, dict):
        return {str(k): _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    if isinstance(x, pd.DataFrame):
        return _clean(x.to_dict("records"))
    if hasattr(x, "item") and not isinstance(x, (str, bytes)):
        try:
            x = x.item()
        except Exception:
            pass
    if isinstance(x, float):
        return None if math.isnan(x) or math.isinf(x) else round(x, 4)
    if isinstance(x, (int, str, bool)) or x is None:
        return x
    return str(x)


def _rows(df, cols, n):
    if df is None or not hasattr(df, "empty") or df.empty:
        return []
    keep = [c for c in cols if c in df.columns]
    return _clean(df[keep].head(n))


def _spark(ctx, sym, n=40):
    c = (ctx.get("charts") or {}).get(sym)
    try:
        return [round(float(v), 2) for v in c["s"]["Close"][-n:]]
    except Exception:
        return None


def _holidays():
    try:
        from .freshness import holidays
        return sorted(str(d) for d in holidays())
    except Exception:
        return []


def payload(ctx: dict) -> dict:
    reg = ctx.get("regime", {})
    fr = ctx.get("freshness")
    stale = [i["Source"] for i in getattr(fr, "items", []) if i["Status"] == "STALE"]
    tradeable = getattr(fr, "tradeable", True)
    best = ctx.get("best", {}) or {}
    nifty = ctx.get("nifty_df")

    def picks(key, n=8):
        out = []
        for r in (best.get(key) or [])[:n]:
            r = dict(r)
            r["spark"] = _spark(ctx, r.get("Symbol"))
            out.append(r)
        return out

    series = []
    if nifty is not None and len(nifty):
        t = nifty.tail(120)
        series = [{"d": i.strftime("%d %b"), "c": round(float(v), 2)} for i, v in zip(t.index, t["Close"])]

    fno = ctx.get("fno") or {}
    mk = ctx.get("markets") or {}
    com, fx, cr = mk.get("commodities") or {}, mk.get("forex") or {}, mk.get("crypto") or {}
    ipos = ctx.get("ipos") or {}
    live = ipos.get("live")
    ipo_rows = []
    if live is not None and hasattr(live, "empty") and not live.empty:
        for r in live.head(8).to_dict("records"):
            ipo_rows.append({k: r.get(k) for k in ("IPO", "Type", "Status", "Open", "Close", "PriceLo", "PriceHi", "GMP%",
                                                     "EstListing", "LT", "List", "Verdict", "Flags", "MinAmount", "sub")})
    fng = cr.get("fng") or (None, None)
    data = {
        "date": ctx.get("date"), "generated": ctx.get("generated"), "tradeable": tradeable, "stale": stale,
        "session": (str(nifty.index[-1].date()) if nifty is not None and len(nifty) else str(getattr(fr, "session", ""))), "demo": bool((ctx.get("cfg") or {}).get("_demo")),
        "regime": {k: reg.get(k) for k in ("score", "label", "bias", "size_multiplier", "parts", "vix", "breadth",
                                            "flows", "nifty", "warnings")},
        "series": series,
        "indices": _rows(ctx.get("indices"), ["Index", "Close", "1D%", "1M%"], 8),
        "global": _rows(ctx.get("global"), ["Market", "Last", "1D%", "1W%"], 10),
        "picks": {"intraday": picks("intraday"), "swing": picks("swing"), "long": picks("long")},
        "futures": _rows(ctx.get("futures"), ["Symbol", "Sector", "Side", "OI signal", "OI%", "Fut price", "Stop", "T1", "Lot",
                                              "Lots @ your risk", "Est. margin ₹", "Expiry", "Score", "Note"], 8),
        "options": fno.get("strategies") or {},
        "oi_summary": fno.get("summary") or {},
        "sectors": _rows(ctx.get("sectors"), ["Sector", "1D%", "1W%", "1M%", "Quadrant", "Stocks"], 20),
        "events": _clean((ctx.get("events") or [])[:8]),
        "ipos": _clean(ipo_rows),
        "commodities": _rows(com.get("table"), ["Commodity", "MCX", "Price $", "1D%", "1M%", "Score", "Action"], 8),
        "forex": _rows(fx.get("table"), ["Pair", "Legal in India", "Rate", "1D%", "1M%", "Score", "Action"], 8),
        "crypto": {"fng": fng[0], "fng_label": fng[1], "fng_week": cr.get("fng_week"), "btc_dom": cr.get("btc_dom"),
                   "mcap_t": cr.get("total_mcap_t"), "chg24": cr.get("mcap_chg24"),
                   "leaders": _rows(cr.get("leaders"), ["Coin", "Price $", "24h%", "7d%", "Score", "View"], 5),
                   "emerging": _rows(cr.get("emerging"), ["Coin", "Price $", "7d%", "Score", "View", "Red flags"], 3)},
        "holidays": _holidays(),
        "smart": {k: v for k, v in (ctx.get("smart") or {}).items() if k not in ("participants_prev",)}
                 | {"prev": (ctx.get("smart") or {}).get("participants_prev", [])},
        "dashboard_url": ((ctx.get("cfg") or {}).get("report") or {}).get("dashboard_url") or "../latest.html",
        "news": [{k: n.get(k) for k in ("title", "link", "source", "sentiment", "tickers")} for n in (ctx.get("news") or [])[:12]],
    }
    return _clean(data)


def render(ctx: dict, out_path: str = "reports/site/index.html") -> str:
    html = TEMPLATE.read_text(encoding="utf-8")
    blob = json.dumps(payload(ctx), ensure_ascii=False).replace("</", "<\\/")
    html = html.replace("__TRADEHUB_DATA__", blob)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return str(out)
