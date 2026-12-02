"""Orchestrates a full research run and returns a context dict for the report."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from . import fno, freshness, fundamentals, futures, ipo, markets, news, regime, scanners, sectors, strategies
from .data import DataStore
from .indicators import enrich
from .universe import BENCHMARKS, GLOBAL, get_universe

EVENTS_FILE = Path("events.csv")


def _flows_history(store: DataStore, raw) -> dict | None:
    """Keeps a local rolling FII/DII history (NSE only serves the latest day)."""
    today = regime.parse_fii_dii(raw)
    path = Path("state/fii_dii_history.csv")       # kept in git so the 5-day sums survive fresh cloud clones
    path.parent.mkdir(exist_ok=True)
    hist = pd.read_csv(path) if path.exists() else pd.DataFrame(columns=["date", "fii", "dii"])
    if today and today.get("date") and today["date"] not in set(hist["date"]):
        hist = pd.concat([hist, pd.DataFrame([{"date": today["date"], "fii": today.get("fii_today", 0),
                                                "dii": today.get("dii_today", 0)}])], ignore_index=True)
        hist.to_csv(path, index=False)
    if hist.empty:
        return None
    last5 = hist.tail(5)
    return {"fii_today": float(hist["fii"].iloc[-1]), "dii_today": float(hist["dii"].iloc[-1]),
            "fii_5d": float(last5["fii"].sum()), "dii_5d": float(last5["dii"].sum()),
            "date": hist["date"].iloc[-1], "history": hist.tail(20).to_dict("records")}


def load_events() -> list[dict]:
    if not EVENTS_FILE.exists():
        return []
    ev = pd.read_csv(EVENTS_FILE)
    ev["date"] = pd.to_datetime(ev["date"])
    ev = ev[ev["date"] >= pd.Timestamp(datetime.now().date()) - timedelta(days=1)].sort_values("date")
    ev["date"] = ev["date"].dt.strftime("%a %d %b %Y")
    return ev.head(15).to_dict("records")


def run(cfg: dict, offline: bool = False, with_fundamentals: bool = True) -> dict:
    store = DataStore(cfg, offline=offline)
    syms = get_universe(cfg)
    print(f"[1/7] Price history for {len(syms)} stocks + benchmarks ...")
    fr = freshness.Report()
    demo = cfg.get("_demo", False)
    bench_raw = store.history(list(BENCHMARKS.values()) + list(GLOBAL.values()))
    stocks_raw = store.history(syms)
    need = fr.session
    last = bench_raw.get("^NSEI").index[-1].date() if "^NSEI" in bench_raw else None
    if not demo and not offline and (last is None or last < need):
        print(f"  ! cached prices end {last}, need {need} — forcing a fresh download")
        bench_raw = store.history(list(BENCHMARKS.values()) + list(GLOBAL.values()), force=True)
        stocks_raw = store.history(syms, force=True)
        last = bench_raw.get("^NSEI").index[-1].date() if "^NSEI" in bench_raw else None
    if demo:
        need = last
    fr.check("Prices (Nifty + stocks)", last, need, critical=True,
             note="live session — today's candle is partial" if fr.live else "")
    # drop individual stocks whose data stopped updating (suspended / delisted / failed download)
    stale_syms = [s for s, d in stocks_raw.items() if len(d) and d.index[-1].date() < need]
    for s in stale_syms:
        stocks_raw.pop(s, None)
    if stale_syms:
        print(f"  ! dropped {len(stale_syms)} stocks with out-of-date prices: {', '.join(stale_syms[:10])}")
    nifty = enrich(bench_raw["^NSEI"]) if "^NSEI" in bench_raw else None
    if nifty is None:
        raise SystemExit("No Nifty data — check internet / yfinance.")
    stocks = {s: enrich(df, nifty["Close"]) for s, df in stocks_raw.items() if len(df) > 60}

    print("[2/7] Flows & regime ...")
    flows = _flows_history(store, store.fii_dii())
    if flows and flows.get("date"):
        try:
            fdate = pd.to_datetime(flows["date"], dayfirst=True).date()
        except Exception:
            fdate = None
        prev_ok = need - timedelta(days=4)   # NSE publishes ~6 PM; allow previous session
        fr.check("FII/DII flows", fdate, prev_ok if not demo else fdate)
    vix = bench_raw.get("^INDIAVIX")
    reg = regime.compute_regime(nifty, vix, stocks, flows)

    print("[3/7] Sector rotation ...")
    sec = sectors.sector_table(stocks, nifty)

    print("[4/7] Scanners ...")
    trend = scanners.trend_table(stocks, cfg)
    swing = scanners.swing_setups(stocks, cfg, reg["bias"])
    intra = scanners.intraday_watchlist(stocks, cfg, reg["bias"])
    ban = store.fno_ban()

    print("[5/7] F&O & options ...")
    fo = {"buildup": pd.DataFrame(), "summary": {}, "chains": {}, "strategies": {}, "ban": ban}
    if cfg["fno"]["enabled"]:
        bh = store.last_two_bhavcopies()
        bh_ok = bool(bh) and (demo or fr.check("F&O bhavcopy (OI build-up)", bh[0][0].date(),
                                                need if not fr.live else need - timedelta(days=4), critical=False))
        if bh and not demo and not bh_ok:
            print("  ! F&O bhavcopy is not from the latest session — OI build-up and futures ideas disabled")
        if bh and bh_ok:
            fo["bhav_date"] = bh[0][0].strftime("%d %b %Y")
            fo["buildup"] = fno.oi_buildup(bh[0][1])
            fo["bhav"] = bh[0][1]
            fo["summary"] = fno.buildup_summary(fo["buildup"])
        for idx in cfg["fno"]["indices"]:
            raw_oc = store.option_chain(idx)
            ch = fno.analyse_chain(raw_oc)
            if ch and not demo:
                ts = (raw_oc or {}).get("records", {}).get("timestamp")
                ocd = pd.to_datetime(ts, dayfirst=True).date() if ts else None
                if not fr.check(f"{idx} option chain", ocd, need, critical=False):
                    ch = None
            if not ch and fo.get("bhav") is not None:      # NSE live chain unreachable → end-of-day chain from bhavcopy
                ch = fno.chain_from_bhav(fo["bhav"], idx)
                if ch:
                    print(f"  · {idx} chain from {ch['source']}")
            if ch:
                fo["chains"][idx] = ch
                fo["strategies"][idx] = fno.suggest_strategies(reg, ch, reg["vix"]["level"], idx)

    print("[5b] IPOs (GMP, fundamentals, scores) ...")
    ipos = {"live": pd.DataFrame()}
    if cfg.get("ipo", {}).get("enabled", True):
        try:
            ipos = ipo.run(cfg, reg["bias"], offline=offline, max_details=cfg.get("ipo", {}).get("max_details", 25))
        except Exception as e:
            ipos = {"live": pd.DataFrame(), "error": f"IPO module error: {e}"}

    print("[6/7] Long-term screen ...")
    lt = pd.DataFrame()
    if with_fundamentals:
        lt = fundamentals.longterm_screen(store.fundamentals(list(stocks)), stocks, cfg)

    print("[6b] Multi-strategy analysis, futures ideas, portfolio, charts ...")
    fscore = dict(zip(lt["Symbol"], lt["Score"])) if len(lt) else {}
    analyses = {}
    for sym, d in stocks.items():
        if len(d) < 210:
            continue
        try:
            analyses[sym] = strategies.analyse(d, nifty["Close"], reg["bias"], fscore.get(sym))
        except Exception as e:
            print(f"  ! analysis failed for {sym}: {e}")
    best = best_ideas(analyses, stocks, cfg, fscore)
    if not fr.tradeable:
        print("  ! critical data is STALE — trade ideas withheld (see the freshness banner)")
        best = {"intraday": [], "swing": [], "long": best.get("long", []), "stale": True}
    fut = futures.ideas(fo["buildup"], fo.get("bhav"), analyses, sec, reg, cfg, ban) if len(fo["buildup"]) else pd.DataFrame()
    port, port_alerts = portfolio(analyses, stocks)
    if len(intra):
        Path("reports").mkdir(exist_ok=True)
        intra.to_csv("reports/intraday_watch.csv", index=False)

    print("[7/7] News ...")
    items = news.process(store.news(cfg["news"]["feeds"])) if cfg["news"]["enabled"] else []
    if not demo:
        cutoff = datetime.now() - timedelta(hours=48)
        def _recent(it):
            try:
                return pd.to_datetime(it.get("published"), utc=True).tz_convert(None) >= cutoff
            except Exception:
                return True
        items = [it for it in items if _recent(it)]

    print("[7b] Commodities, forex, crypto ...")
    mkts = {}
    for name, fn in (("commodities", markets.commodities), ("forex", markets.forex), ("crypto", markets.crypto)):
        if cfg.get(name, {}).get("enabled", True):
            try:
                mkts[name] = fn(cfg, store, fr, demo=demo, offline=offline)
            except Exception as e:
                mkts[name] = {"error": f"{name} module error: {e}"}
    print("[7c] Smart money (FII/DII positioning, deals, delivery footprints) ...")
    smart = {}
    if cfg.get("smart_money", {}).get("enabled", True):
        try:
            from . import smartmoney
            from .freshness import holidays as _hol
            smart = smartmoney.run(cfg, _hol(), trend, best, reg.get("flows"), offline=offline, demo=demo)
        except Exception as e:
            smart = {"error": f"smart-money module error: {e}"}
            print(f"  ! {smart['error']}")
    tsent = news.ticker_sentiment(items)
    if len(trend):
        trend["News"] = trend["Symbol"].map(tsent)

    glob = []
    for name, t in GLOBAL.items():
        d = bench_raw.get(t)
        if d is not None and len(d) > 2:
            glob.append({"Market": name, "Last": round(float(d["Close"].iloc[-1]), 2),
                         "1D%": round(float(d["Close"].pct_change().iloc[-1] * 100), 2),
                         "1W%": round(float((d["Close"].iloc[-1] / d["Close"].iloc[-6] - 1) * 100), 2)})
    idx_rows = []
    for name, t in BENCHMARKS.items():
        d = bench_raw.get(t)
        if d is not None and len(d) > 2:
            idx_rows.append({"Index": name, "Close": round(float(d["Close"].iloc[-1]), 2),
                             "1D%": round(float(d["Close"].pct_change().iloc[-1] * 100), 2),
                             "1M%": round(float((d["Close"].iloc[-1] / d["Close"].iloc[-21] - 1) * 100), 2)})

    out = {"date": nifty.index[-1].strftime("%a %d %b %Y"), "generated": datetime.now().strftime("%d %b %Y %H:%M"),
            "cfg": cfg, "regime": reg, "nifty_df": nifty.tail(180), "sectors": sec, "trend": trend,
            "swing": swing, "intraday": intra, "fno": fo, "longterm": lt, "news": items[:60],
            "global": pd.DataFrame(glob), "indices": pd.DataFrame(idx_rows), "events": load_events(), "ipos": ipos,
            "freshness": fr, "markets": mkts, "smart": smart,
            "analyses": analyses, "best": best, "futures": fut, "portfolio": port, "portfolio_alerts": port_alerts,
            "charts": chart_payload(analyses, best, fut, port, bench_raw, nifty, cfg, mkts),
            "stocks": stocks}
    try:
        from . import live
        live.save_context(out)
    except Exception as e:
        print(f"  ! could not save live-scanner context: {e}")
    return out


# ------------------------------------------------------------------ helpers for 6b
def _row(sym, a, h, stocks):
    dcs = a[h]
    lv = dcs["levels"]
    return {"Symbol": sym, "Score": dcs["score"], "Action": dcs["action"], "Confidence": dcs["confidence"],
            "Regime": dcs["regime"], "Close": round(float(stocks[sym]["Close"].iloc[-1]), 2),
            "Entry": lv.get("Entry"), "Stop": lv.get("Stop"), "T1": lv.get("T1"), "T2": lv.get("T2"),
            "Rule": lv.get("Rule"), "Top reasons": "; ".join(v["Reason"] for v in dcs["votes"][:3])}


def best_ideas(analyses, stocks, cfg, fscore):
    sc = cfg["scanners"]
    liquid = {s for s, d in stocks.items() if d["Close"].iloc[-1] >= sc["min_price"]
              and d["TurnoverCr"].iloc[-1] >= sc["min_avg_turnover_cr"]}
    intra = [_row(s, a, "intraday", stocks) for s, a in analyses.items()
             if s in liquid and stocks[s]["ATR%"].iloc[-1] >= sc["intraday"]["min_atr_pct"]]
    swing = [_row(s, a, "swing", stocks) for s, a in analyses.items() if s in liquid]
    long_ = [dict(_row(s, a, "long", stocks), Fundamentals=fscore.get(s)) for s, a in analyses.items()]
    key = lambda r: (abs(r["Score"]) * (0.5 + r["Confidence"] / 200))
    return {"intraday": sorted([r for r in intra if abs(r["Score"]) >= 30], key=key, reverse=True)[:10],
            "swing": sorted([r for r in swing if abs(r["Score"]) >= 30], key=key, reverse=True)[:12],
            "long": sorted([r for r in long_ if r["Score"] >= 20], key=lambda r: r["Score"], reverse=True)[:12]}


def portfolio(analyses, stocks):
    p = Path("portfolio.csv")
    if not p.exists():
        return pd.DataFrame(), []
    df = pd.read_csv(p).dropna(subset=["Symbol"])
    rows, alerts = [], []
    for _, r in df.iterrows():
        sym = str(r["Symbol"]).upper()
        if sym not in stocks:
            continue
        px = float(stocks[sym]["Close"].iloc[-1])
        qty, avg = float(r["Qty"]), float(r["AvgPrice"])
        hz = str(r.get("Horizon", "swing")).lower()
        hz = hz if hz in ("intraday", "swing", "long") else "swing"
        a = analyses.get(sym)
        act = a[hz]["action"] if a else "n/a"
        sc = a[hz]["score"] if a else None
        rows.append({"Symbol": sym, "Horizon": hz, "Qty": qty, "Avg ₹": avg, "LTP ₹": round(px, 2),
                     "P&L ₹": round((px - avg) * qty), "P&L %": round(100 * (px / avg - 1), 2),
                     "Stop": r.get("Stop"), "Target": r.get("Target"), "Engine view": act, "Score": sc})
        if a and act in ("SELL / SHORT", "STRONG SELL", "REDUCE", "AVOID / EXIT"):
            alerts.append({"title": f"EXIT SIGNAL {sym}", "body": f"Your {hz} holding: engine now says {act} (score {sc}). "
                           f"P&L {100 * (px / avg - 1):+.1f}%.", "key": f"exit:{sym}:{act}"})
        if not pd.isna(r.get("Stop")) and px <= float(r["Stop"]):
            alerts.append({"title": f"STOP BROKEN {sym}", "body": f"Close {px:.2f} is below your stop {r['Stop']}.",
                           "key": f"stopclose:{sym}"})
    return pd.DataFrame(rows), alerts


def chart_payload(analyses, best, fut, port, bench_raw, nifty, cfg, mkts=None):
    from . import patterns
    from .indicators import enrich, enrich_plus
    want = list(cfg.get("charts", {}).get("watchlist", []) or [])
    for k in ("swing", "intraday", "long"):
        want += [r["Symbol"] for r in best.get(k, [])[:8]]
    if fut is not None and len(fut):
        want += fut["Symbol"].head(6).tolist()
    if port is not None and len(port):
        want += port["Symbol"].tolist()
    want = list(dict.fromkeys(["NIFTY 50"] + want))[: cfg.get("charts", {}).get("max_symbols", 60)]
    out = {}
    for sym in want:
        if sym == "NIFTY 50":
            d = enrich_plus(nifty)
            a = {"intraday": strategies.decide(d, "intraday"), "swing": strategies.decide(d, "swing"),
                 "long": strategies.decide(d, "long"), "df": d}
        else:
            a = analyses.get(sym)
            if a is None:
                continue
            d = a["df"]
        t = d.tail(260)
        cols = ["Open", "High", "Low", "Close", "Volume", "EMA20", "EMA50", "EMA200", "BBU", "BBL", "ST", "STdir",
                "PSAR", "RSI", "MACD", "MACDsig", "MACDhist", "VolAvg20"]
        series = {c: [None if pd.isna(x) else round(float(x), 2) for x in t[c]] for c in cols}
        series["t"] = [x.strftime("%Y-%m-%d") for x in t.index]
        out[sym] = {"s": series, "m": patterns.markers(d, 200),
                    "dec": {h: {k: a[h][k] for k in ("score", "action", "confidence", "regime", "levels")} for h in ("intraday", "swing", "long")},
                    "votes": a["swing"]["votes"], "perf": strategies.performance(d, nifty["Close"] if sym != "NIFTY 50" else None)}
    # commodities, forex and crypto instruments
    for group, label in (("commodities", "⛏"), ("forex", "💱"), ("crypto", "₿")):
        for name, a in ((mkts or {}).get(group, {}).get("analyses") or {}).items():
            d = a["df"]
            t = d.tail(260)
            cols = ["Open", "High", "Low", "Close", "Volume", "EMA20", "EMA50", "EMA200", "BBU", "BBL", "ST", "STdir",
                    "PSAR", "RSI", "MACD", "MACDsig", "MACDhist", "VolAvg20"]
            series = {c: [None if pd.isna(x) else round(float(x), 6 if group == "forex" else 2) for x in t[c]] for c in cols}
            series["t"] = [x.strftime("%Y-%m-%d") for x in t.index]
            out[f"{label} {name}"] = {"s": series, "m": patterns.markers(d, 200),
                                      "dec": {h: {k: a[h][k] for k in ("score", "action", "confidence", "regime", "levels")} for h in ("intraday", "swing", "long")},
                                      "votes": a["swing"]["votes"], "perf": strategies.performance(d)}
    return out
