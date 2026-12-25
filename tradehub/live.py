"""All-day live signal scanner → phone alerts for intraday, futures and index-options trades.

    python run.py watch            (started automatically at 9:14 by schedule_windows.bat / cron)

Every `live.interval_min` minutes from 9:30 to 15:00 IST it scans the WHOLE F&O universe, not just a
watchlist, in two stages so it stays fast:
  1. Movers: a batch 5-minute snapshot of every F&O stock → shortlist names that are moving with volume.
  2. Deep check on the shortlist with 5-minute indicators, the stock's daily trend (from last night's run),
     the market session (Nifty vs its VWAP), and live NSE OI spurts.

Signals (long shown; shorts mirror):
  • Opening-range breakout (15-min ORB) with volume, above VWAP
  • Previous-day-high breakout above VWAP
  • VWAP reclaim / pullback-hold in an established intraday trend (EMA 9 > 21, Supertrend up)
Score (0–100): trigger 25 · 5-min trend 20 · volume 20 · daily-trend agreement 20 · market session 15,
+10 when live OI confirms (price ↑ & OI ↑ = long build-up), minus penalties for chasing (>1 daily ATR
from the open), overextended RSI, or late entries (after 14:30). Only scores ≥ live.min_score alert.

Each alert is ready to execute: entry zone, stop, T1/T2, cash (MIS) quantity for your 1% risk × regime,
the futures version (lot, risk per lot, lots you can afford) and, for Nifty/Bank Nifty, a defined-risk
option spread with live premiums, net debit, max loss and lots. Buttons open the chart and Kite.

Data: Zerodha Kite (real-time) when configured; otherwise Yahoo 5-minute candles, ~15 min delayed
(the alert says so — treat delayed alerts as "check now", not "enter blindly").
Safety: per-symbol cooldown, max alerts per day, no new entries after 14:45, ban-list names skipped.
"""
from __future__ import annotations

import json
import math
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from . import notify
from .indicators import ema, rsi, supertrend, vwap

CTX_FILE = Path("data/live_context.json")
STATE_FILE = Path("data/live_state.json")
INDEX_YF = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK"}


# ------------------------------------------------------------------ context from the daily run
def save_context(ctx: dict):
    """Called by pipeline.run(): per-symbol daily facts the live scanner needs."""
    out = {"date": ctx["date"], "regime": {k: ctx["regime"][k] for k in ("label", "score", "bias", "size_multiplier")},
           "ban": ctx["fno"].get("ban", []), "symbols": {}}
    lots = {}
    fut = ctx.get("futures")
    bh = ctx["fno"].get("bhav")
    if bh is not None and len(bh):
        f = bh[bh["FinInstrmTp"].isin(["STF", "IDF"])].sort_values("XpryDt").groupby("TckrSymb").first()
        col = next((c for c in ("NewBrdLotQty", "MktLot", "LotSize") if c in f.columns), None)
        if col:
            lots = f[col].dropna().astype(int).to_dict()
    for sym, a in (ctx.get("analyses") or {}).items():
        d = a["df"]
        l = d.iloc[-1]
        out["symbols"][sym] = {"swing": a["swing"]["score"], "intraday": a["intraday"]["score"],
                               "atr": round(float(l["ATR"]), 2), "pdh": round(float(l["High"]), 2),
                               "pdl": round(float(l["Low"]), 2), "pdc": round(float(l["Close"]), 2),
                               "vol20": float(l["VolAvg20"]) if not pd.isna(l["VolAvg20"]) else None,
                               "lot": int(lots[sym]) if sym in lots else None}
    CTX_FILE.parent.mkdir(exist_ok=True)
    CTX_FILE.write_text(json.dumps(out))


def load_context() -> dict:
    try:
        return json.loads(CTX_FILE.read_text())
    except Exception:
        return {"regime": {"bias": "both", "size_multiplier": 0.5, "label": "UNKNOWN"}, "symbols": {}, "ban": []}


# ------------------------------------------------------------------ data
class Feed:
    def __init__(self, cfg):
        self.cfg = cfg
        self.kite = None
        if cfg["data"].get("source") == "kite" and cfg["broker"].get("kite_api_key"):
            try:
                from .broker import KiteBroker
                self.kite = KiteBroker(cfg)
            except Exception as e:
                print(f"  ! Kite unavailable ({e}); using Yahoo (delayed)")
        self.delayed = self.kite is None
        self._nse = None
        self._oc_cache = {}

    def bars5(self, symbols: list[str]) -> dict[str, pd.DataFrame]:
        """2 days of 5-minute bars per symbol (index symbols allowed: NIFTY, BANKNIFTY)."""
        out = {}
        if not symbols:
            return out
        if self.kite:
            k = self.kite
            frm, to = datetime.now() - timedelta(days=4), datetime.now()
            for s in symbols:
                tok = k._token({"NIFTY": "NIFTY 50", "BANKNIFTY": "NIFTY BANK"}.get(s, s))
                if not tok:
                    continue
                k.throttle.wait()
                rows = k.kite.historical_data(tok, frm, to, "5minute")
                if rows:
                    df = pd.DataFrame(rows).rename(columns=str.title).set_index("Date")
                    df.index = pd.to_datetime(df.index).tz_localize(None)
                    out[s] = df[["Open", "High", "Low", "Close", "Volume"]]
            return out
        import yfinance as yf
        tick = {s: INDEX_YF.get(s, f"{s}.NS") for s in symbols}
        for i in range(0, len(symbols), 100):
            chunk = symbols[i:i + 100]
            try:
                df = yf.download([tick[s] for s in chunk], period="5d", interval="5m", group_by="ticker",
                                 progress=False, auto_adjust=True, threads=True)
            except Exception as e:
                print(f"  ! intraday download failed: {e}")
                continue
            for s in chunk:
                try:
                    d = df[tick[s]] if isinstance(df.columns, pd.MultiIndex) else df
                    d = d[["Open", "High", "Low", "Close", "Volume"]].dropna()
                    if d.index.tz is not None:
                        d.index = d.index.tz_convert("Asia/Kolkata").tz_localize(None)
                    if len(d):
                        out[s] = d
                except Exception:
                    pass
        return out

    def _nse_get(self, url):
        import requests
        if self._nse is None:
            from .data import NSE_HEADERS
            self._nse = requests.Session()
            self._nse.headers.update(NSE_HEADERS)
            self._nse.get("https://www.nseindia.com", timeout=10)
        r = self._nse.get(url, timeout=12)
        r.raise_for_status()
        return r.json()

    def oi_spurts(self) -> dict[str, float]:
        """Live NSE OI spurts → {symbol: OI % change today}. Empty if NSE blocks the request."""
        try:
            js = self._nse_get("https://www.nseindia.com/api/live-analysis-oi-spurts-underlyings")
        except Exception:
            return {}
        rows = js.get("data", js if isinstance(js, list) else [])
        out = {}
        for r in rows:
            sym = r.get("symbol") or r.get("underlying")
            pct = None
            for k in ("avgInOI", "pchangeinOI", "pChangeInOI", "changeInOIPct", "pchange"):
                if r.get(k) is not None:
                    try:
                        pct = float(r[k])
                        break
                    except (TypeError, ValueError):
                        pass
            if pct is None and r.get("latestOI") and r.get("prevOI"):
                try:
                    pct = 100 * (float(r["latestOI"]) / float(r["prevOI"]) - 1)
                except (TypeError, ValueError, ZeroDivisionError):
                    pass
            if sym and pct is not None:
                out[sym] = pct
        return out

    def option_chain(self, index: str):
        c = self._oc_cache.get(index)
        if c and time.time() - c[0] < 180:
            return c[1]
        try:
            js = self._nse_get(f"https://www.nseindia.com/api/option-chain-indices?symbol={index}")
        except Exception:
            return None
        self._oc_cache[index] = (time.time(), js)
        return js


# ------------------------------------------------------------------ signal evaluation
def _today(d: pd.DataFrame) -> pd.DataFrame:
    return d[d.index.date == d.index[-1].date()]


def prep(d: pd.DataFrame) -> pd.DataFrame:
    d = d.copy()
    d["EMA9"], d["EMA21"] = ema(d["Close"], 9), ema(d["Close"], 21)
    d["RSI"] = rsi(d["Close"], 14)
    d["ST"], d["STdir"] = supertrend(d, 7, 2.0)
    d["VWAP"] = vwap(d)
    return d


def session_bias(nifty5: pd.DataFrame | None) -> int:
    """+1 Nifty above VWAP with EMA9>21, −1 the opposite, 0 mixed."""
    if nifty5 is None or len(nifty5) < 10:
        return 0
    d = prep(nifty5).iloc[-1]
    if d["Close"] > d["VWAP"] and d["EMA9"] > d["EMA21"]:
        return 1
    if d["Close"] < d["VWAP"] and d["EMA9"] < d["EMA21"]:
        return -1
    return 0


def evaluate(sym: str, raw5: pd.DataFrame, info: dict, sess: int, oi_pct: float | None, now: datetime,
             cfg: dict, regime: dict) -> dict | None:
    if raw5 is None or len(raw5) < 30:
        return None
    d = prep(raw5)
    t = _today(d)
    if len(t) < 4:
        return None
    l, p = t.iloc[-1], t.iloc[-2]
    orh, orl = t["High"].iloc[:3].max(), t["Low"].iloc[:3].min()
    atr_d = info.get("atr") or (t["High"].max() - t["Low"].min())
    pdh, pdl = info.get("pdh"), info.get("pdl")
    bar_rv = l["Volume"] / max(t["Volume"].iloc[:-1].mean(), 1)
    vol20 = info.get("vol20")
    elapsed = max(1, len(t)) / 75                                   # fraction of the 375-min session
    pace = t["Volume"].sum() / (vol20 * elapsed) if vol20 else None
    best = None
    for side in (1, -1):
        trig, tname = 0, None
        c = l["Close"]
        above_vwap = (c > l["VWAP"]) if side > 0 else (c < l["VWAP"])
        if not above_vwap:
            continue
        # a break counts if it happened within the last 3 bars (covers the gap between scans)
        # and price hasn't run more than 0.3 × daily ATR past the level
        prev = t["Close"].iloc[:-3] if len(t) > 3 else t["Close"].iloc[:1]
        lvl_pd = pdh if side > 0 else pdl
        lvl_or = orh if side > 0 else orl
        def fresh(level, before):
            if level is None or len(before) == 0:
                return False
            crossed = (c > level and before.max() <= level) if side > 0 else (c < level and before.min() >= level)
            return crossed and abs(c - level) <= 0.3 * atr_d
        if fresh(lvl_pd, prev):
            trig, tname = 25, "previous-day " + ("high" if side > 0 else "low") + f" breakout ({lvl_pd})"
        elif len(t) > 3 and fresh(lvl_or, t["Close"].iloc[3:-3] if len(t) > 6 else t["Close"].iloc[3:4]):
            trig, tname = 20, "15-min opening-range " + ("breakout" if side > 0 else "breakdown") + f" ({round(float(lvl_or), 2)})"
        elif (side > 0 and p["Low"] <= p["VWAP"] * 1.001 and c > p["High"]) or (side < 0 and p["High"] >= p["VWAP"] * 0.999 and c < p["Low"]):
            trig, tname = 15, "VWAP " + ("pullback-hold" if side > 0 else "rejection")
        if not trig:
            continue
        trend = (10 if (l["EMA9"] - l["EMA21"]) * side > 0 else 0) + (10 if l["STdir"] == side else 0)
        vol = 20 if bar_rv >= 2.5 else 14 if bar_rv >= 1.8 else 7 if bar_rv >= 1.3 else 0
        if pace and pace >= 1.5:
            vol = min(20, vol + 5)
        ds = info.get("swing", 0) * side
        daily = 20 if ds >= 40 else 14 if ds >= 20 else 7 if ds >= 0 else 0
        sess_pts = 15 if sess == side else 7 if sess == 0 else 0
        score = trig + trend + vol + daily + sess_pts
        notes = []
        if oi_pct is not None and abs(oi_pct) >= 3:
            if oi_pct > 0:
                score += 10
                notes.append(f"live OI +{oi_pct:.1f}% → fresh {'long' if side > 0 else 'short'} build-up")
            else:
                notes.append(f"live OI {oi_pct:.1f}% → {'short covering' if side > 0 else 'long unwinding'} (weaker)")
        day_open = t["Open"].iloc[0]
        if (c - day_open) * side > atr_d:
            score -= 15
            notes.append("already moved > 1 daily ATR from the open (chasing)")
        if (side > 0 and l["RSI"] > 80) or (side < 0 and l["RSI"] < 20):
            score -= 10
            notes.append(f"5-min RSI {l['RSI']:.0f} overextended")
        if now.hour * 60 + now.minute > 14 * 60 + 30:
            score -= 10
            notes.append("late in the session")
        if regime.get("bias") == ("short" if side > 0 else "long"):
            score -= 5
        # levels
        swing_ext = t["Low"].iloc[-3:].min() if side > 0 else t["High"].iloc[-3:].max()
        stop = (max(l["VWAP"], swing_ext) if side > 0 else min(l["VWAP"], swing_ext))
        stop = stop - side * 0.05 * atr_d
        risk = abs(c - stop)
        if risk <= 0 or risk > 0.6 * atr_d:
            continue
        cand = {"symbol": sym, "side": "LONG" if side > 0 else "SHORT", "score": int(min(100, max(0, score))),
                "trigger": tname, "price": round(float(c), 2), "stop": round(float(stop), 2),
                "t1": round(float(c + side * 1.5 * risk), 2), "t2": round(float(c + side * 2.5 * risk), 2),
                "risk": float(risk), "vwap": round(float(l["VWAP"]), 2), "rsi": round(float(l["RSI"]), 1),
                "bar_rv": round(float(bar_rv), 1), "pace": round(float(pace), 1) if pace else None,
                "daily": info.get("swing", 0), "notes": notes, "time": t.index[-1].strftime("%H:%M")}
        if best is None or cand["score"] > best["score"]:
            best = cand
    return best


def sizing(sig: dict, info: dict, cfg: dict, regime: dict) -> dict:
    budget = cfg["account"]["capital"] * cfg["account"]["risk_per_trade_pct"] / 100 * regime.get("size_multiplier", 1)
    qty = int(budget // sig["risk"])
    qty = min(qty, int(cfg["account"]["capital"] * cfg["account"].get("intraday_leverage", 5) // sig["price"]))
    out = {"budget": round(budget), "qty": qty}
    lot = info.get("lot")
    if lot:
        rpl = sig["risk"] * lot
        out.update({"lot": lot, "risk_per_lot": round(rpl), "lots": int(budget // rpl),
                    "fut_margin_est": round(sig["price"] * lot * 0.18)})
    return out


def option_spread(index: str, side: str, feed: Feed, cfg: dict, regime: dict) -> dict | None:
    js = feed.option_chain(index)
    if not js or "records" not in js:
        return None
    rec = js["records"]
    spot, expiry = rec.get("underlyingValue"), rec["expiryDates"][0]
    step = 50 if index == "NIFTY" else 100
    width = cfg.get("live", {}).get("spread_width_steps", 4) * step
    atm = round(spot / step) * step
    kind = "CE" if side == "LONG" else "PE"
    k1, k2 = atm, atm + width if side == "LONG" else atm - width
    px = {}
    for r in rec["data"]:
        if r.get("expiryDate") == expiry and r["strikePrice"] in (k1, k2) and kind in r:
            o = r[kind]
            px[r["strikePrice"]] = o.get("askPrice") or o.get("lastPrice") if r["strikePrice"] == k1 else o.get("bidPrice") or o.get("lastPrice")
    if k1 not in px or k2 not in px or not px[k1]:
        return None
    debit = float(px[k1]) - float(px[k2] or 0)
    if not (0.08 * width <= debit <= 0.7 * width):      # stale/illiquid quotes → don't suggest
        return None
    lot = cfg.get("live", {}).get("index_lots", {}).get(index, 65 if index == "NIFTY" else 30)
    budget = cfg["account"]["capital"] * cfg["account"]["risk_per_trade_pct"] / 100 * regime.get("size_multiplier", 1)
    max_loss = debit * lot
    return {"index": index, "expiry": expiry, "buy": f"{k1} {kind}", "sell": f"{k2} {kind}", "debit": round(debit, 1),
            "k1": k1, "k2": k2, "opt": kind, "p_buy": float(px[k1]), "p_sell": float(px[k2] or 0),
            "max_loss_lot": round(max_loss), "max_profit_lot": round((width - debit) * lot), "lot": lot,
            "lots": int(budget // max_loss) if max_loss > 0 else 0, "spot": spot}


# ------------------------------------------------------------------ alert text
def _links(sym):
    tv = "NSE:" + {"NIFTY": "NIFTY", "BANKNIFTY": "BANKNIFTY"}.get(sym, sym.replace("&", "_"))
    return [("Chart", f"https://www.tradingview.com/chart/?symbol={tv}"), ("Open Kite", "https://kite.zerodha.com/")]


def stock_alert(cfg, sig, size, delayed):
    s = sig
    verb = "BUY" if s["side"] == "LONG" else "SELL"
    title = f"{verb} {s['symbol']} @ {s['price']} · score {s['score']}"
    lines = [f"{s['trigger']} at {s['time']}" + (" (Yahoo ~15m delayed — confirm live price)" if delayed else ""),
             f"Entry {s['price']} (max {round(s['price'] + (1 if verb == 'BUY' else -1) * 0.15 * s['risk'], 2)}) · SL {s['stop']} · "
             f"T1 {s['t1']} · T2 {s['t2']}",
             f"Cash MIS qty {size['qty']} (risk ≈ ₹{size['budget']:,})"]
    if size.get("lot"):
        lines.append(f"Futures: lot {size['lot']}, risk/lot ₹{size['risk_per_lot']:,}, lots at your risk {size['lots']}"
                     + (f", margin ≈ ₹{size['fut_margin_est']:,}" if size['lots'] else " → trade cash instead"))
    why = [f"VWAP {s['vwap']}", f"5m RSI {s['rsi']}", f"bar volume {s['bar_rv']}x"]
    if s.get("pace"):
        why.append(f"day volume pace {s['pace']}x")
    why.append(f"daily trend score {s['daily']:+}")
    lines.append("Why: " + ", ".join(why) + ("; " + "; ".join(s["notes"]) if s["notes"] else ""))
    lines.append("Exit by 3:10 PM. Move SL to entry at T1.")
    return title, "\n".join(lines)


def option_alert(sig, sp, delayed):
    title = f"{sp['index']} {'BULL CALL' if sig['side'] == 'LONG' else 'BEAR PUT'} SPREAD · score {sig['score']}"
    body = (f"{sig['trigger']} at {sig['time']} (spot {sp['spot']})" + (" — Yahoo ~15m delayed" if delayed else "") + "\n"
            f"Buy {sp['buy']} / Sell {sp['sell']} · expiry {sp['expiry']}\n"
            f"Net debit ≈ {sp['debit']} → max loss ₹{sp['max_loss_lot']:,}/lot, max profit ₹{sp['max_profit_lot']:,}/lot\n"
            f"Lots at your risk: {sp['lots']} (lot {sp['lot']})\n"
            f"Exit: index back through VWAP {sig['vwap']} or 50% of max profit; don't hold to expiry day.")
    return title, body


# ------------------------------------------------------------------ main loop
class Scanner:
    def __init__(self, cfg):
        self.cfg = cfg
        self.lc = {"interval_min": 5, "min_score": 75, "max_alerts_day": 12, "cooldown_min": 45,
                   "max_per_cycle": 3, "last_entry": "14:45", "movers_pct": 1.0, "index_options": True,
                   **cfg.get("live", {})}
        self.ctx = load_context()
        self._check_context_fresh()
        self.feed = Feed(cfg)
        self.state = self._load_state()
        self.oi = {}
        self.oi_at = 0

    def _check_context_fresh(self):
        """The daily facts (trend scores, PDH/PDL, ATR) must come from the previous completed session."""
        from .freshness import last_close_dt
        try:
            ctx_day = datetime.strptime(self.ctx.get("date", ""), "%a %d %b %Y").date()
        except Exception:
            ctx_day = None
        need = last_close_dt().date()
        if ctx_day is None or ctx_day < need:
            msg = (f"Daily context is from {ctx_day or 'unknown'}, but the last completed session is {need}. "
                   f"Running `python run.py premarket` now to refresh it.")
            print("  ! " + msg)
            try:
                import yaml
                from . import pipeline
                pipeline.run(self.cfg, offline=False, with_fundamentals=False)
                self.ctx = load_context()
            except Exception as e:
                print(f"  ! refresh failed ({e}); the scanner will not alert on stale levels")
                self.ctx["symbols"] = {}

    def _load_state(self):
        try:
            s = json.loads(STATE_FILE.read_text())
            if s.get("date") == datetime.now().strftime("%Y-%m-%d"):
                return s
        except Exception:
            pass
        return {"date": datetime.now().strftime("%Y-%m-%d"), "count": 0, "last": {}}

    def _save(self):
        STATE_FILE.parent.mkdir(exist_ok=True)
        STATE_FILE.write_text(json.dumps(self.state))

    def _ok_to_alert(self, key, now):
        if self.state["count"] >= self.lc["max_alerts_day"]:
            return False
        last = self.state["last"].get(key)
        return not last or (now - datetime.fromisoformat(last)).total_seconds() / 60 >= self.lc["cooldown_min"]

    def _fire(self, key, title, body, prio, now, sym, ticket=None):
        bot = getattr(self, "bot", None)
        if bot and ticket:                                   # one-tap approval ticket on Telegram
            if not bot.offer(ticket, f"{title}\n{body}"):      # a gate said no → logged, no alert, cooldown applies
                self.state["last"][key] = now.isoformat()
                self._save()
                return
            if self.cfg.get("alerts", {}).get("ntfy_topic"):
                notify.send(self.cfg, title, "Approve / skip in Telegram.\n" + body, prio, key=None, tags="rotating_light",
                            actions=_links(sym), channels=("ntfy",))
            self.state["count"] += 1
        elif notify.send(self.cfg, title, body, prio, key=None, tags="rotating_light", actions=_links(sym)):
            self.state["count"] += 1
        self.state["last"][key] = now.isoformat()
        self._save()
        print(f"  → ALERT {title}")

    def cycle(self, now: datetime):
        syms = [s for s in self.ctx["symbols"] if s not in set(self.ctx.get("ban", []))]
        if not syms:
            print("  ! no daily context — run `python run.py daily` (or premarket) first")
            return
        regime = self.ctx["regime"]
        bars = self.feed.bars5(syms + ["NIFTY", "BANKNIFTY"])
        sess = session_bias(bars.get("NIFTY"))
        if time.time() - self.oi_at > 900:                     # refresh OI spurts every 15 min
            self.oi, self.oi_at = self.feed.oi_spurts(), time.time()
        # stage 1: movers
        movers = []
        for s in syms:
            d = bars.get(s)
            if d is None or len(d) < 30:
                continue
            t = _today(d)
            if len(t) < 4:
                continue
            pdc = self.ctx["symbols"][s].get("pdc") or t["Open"].iloc[0]
            chg = 100 * (t["Close"].iloc[-1] / pdc - 1)
            rv = t["Volume"].iloc[-1] / max(t["Volume"].iloc[:-1].mean(), 1)
            if abs(chg) >= self.lc["movers_pct"] or rv >= 2 or s in self.oi:
                movers.append(s)
        # stage 2: deep evaluation
        sigs = []
        for s in movers:
            info = self.ctx["symbols"][s]
            sig = evaluate(s, bars.get(s), info, sess, self.oi.get(s), now, self.cfg, regime)
            if sig and sig["score"] >= self.lc["min_score"]:
                sigs.append((sig, info))
        sigs.sort(key=lambda x: -x[0]["score"])
        fired = 0
        for sig, info in sigs:
            key = f"{sig['symbol']}:{sig['side']}"
            if fired >= self.lc["max_per_cycle"] or not self._ok_to_alert(key, now):
                continue
            size = sizing(sig, info, self.cfg, regime)
            title, body = stock_alert(self.cfg, sig, size, self.feed.delayed)
            ticket = None
            if getattr(self, "bot", None) and size["qty"] > 0:
                from .approve import make_pending
                ticket = make_pending(sig, size, self.cfg, "stock")
            self._fire(key, title, body, 5 if sig["score"] >= 85 else 4, now, sig["symbol"], ticket)
            fired += 1
        # index options
        if self.lc["index_options"]:
            for idx in ("NIFTY", "BANKNIFTY"):
                d = bars.get(idx)
                info = {"atr": None, "pdh": None, "pdl": None, "swing": regime.get("score", 0), "vol20": None}
                if d is not None and len(d) >= 30:
                    dd = d.copy()
                    dd["Volume"] = dd["Volume"].replace(0, 1)          # index volume is often zero on Yahoo
                    sig = evaluate(idx, dd, info, sess, None, now, self.cfg, regime)
                    if sig and sig["score"] >= self.lc["min_score"] - 5:
                        key = f"{idx}:{sig['side']}"
                        if self._ok_to_alert(key, now):
                            sp = option_spread(idx, sig["side"], self.feed, self.cfg, regime)
                            if sp and sp["lots"] >= 1:
                                title, body = option_alert(sig, sp, self.feed.delayed)
                                ticket = None
                                if getattr(self, "bot", None):
                                    from .approve import make_pending
                                    ticket = make_pending(sig, {}, self.cfg, "spread", sp)
                                self._fire(key, title, body, 4, now, idx, ticket)
        # your holdings: stop / target proximity
        pf = Path("portfolio.csv")
        if pf.exists():
            for _, r in pd.read_csv(pf).dropna(subset=["Symbol"]).iterrows():
                sym, d = str(r["Symbol"]).upper(), None
                d = bars.get(sym) if sym in bars else None
                if d is None:
                    continue
                px = float(d["Close"].iloc[-1])
                if not pd.isna(r.get("Stop")) and px <= float(r["Stop"]) * 1.01 and self._ok_to_alert(f"pf-stop:{sym}", now):
                    self._fire(f"pf-stop:{sym}", f"STOP NEAR {sym} @ {px:.2f}", f"Your stop {r['Stop']} is within 1%.", 5, now, sym)
                if not pd.isna(r.get("Target")) and px >= float(r["Target"]) and self._ok_to_alert(f"pf-tgt:{sym}", now):
                    self._fire(f"pf-tgt:{sym}", f"TARGET HIT {sym} @ {px:.2f}", f"Target {r['Target']} reached — book or trail.", 5, now, sym)
        print(f"{now:%H:%M} scanned {len(syms)} · movers {len(movers)} · signals ≥{self.lc['min_score']}: {len(sigs)} · "
              f"session {'+' if sess > 0 else '−' if sess < 0 else '='} · alerts today {self.state['count']}")


def run(cfg: dict, interval: int | None = None, bot=None):
    sc = Scanner(cfg)
    sc.bot = bot
    iv = interval or sc.lc["interval_min"]
    hh, mm = map(int, sc.lc["last_entry"].split(":"))
    print(f"Live scanner: {len(sc.ctx['symbols'])} F&O stocks + Nifty/Bank Nifty every {iv} min, "
          f"alerts at score ≥ {sc.lc['min_score']}, regime {sc.ctx['regime'].get('label')}"
          + (" · Yahoo data ~15 min delayed" if sc.feed.delayed else " · Kite real-time") + ". Ctrl+C to stop.")
    notify.send(cfg, "TradeHub live scanner started", f"Scanning every {iv} min until {sc.lc['last_entry']}. "
                f"Regime {sc.ctx['regime'].get('label')}.", 2, key="live-start")
    while True:
        now = datetime.now()
        mins = now.hour * 60 + now.minute
        if now.weekday() >= 5:
            print("Weekend — nothing to scan.")
            return
        if mins < 9 * 60 + 30:
            time.sleep(30)
            continue
        if mins > hh * 60 + mm:
            print("Past the last entry time — scanner stopped for today.")
            return
        try:
            sc.cycle(now)
        except Exception as e:
            print(f"  ! cycle error (continuing): {e}")
        time.sleep(max(30, iv * 60 - (datetime.now() - now).seconds))
