"""Pre-trade checklist: seven gates every trade ticket must pass before an order exists.

Three rules
- Gates, not scores.  One failed gate kills the order; a 95-score signal cannot outvote it.
- Fail closed.        A timeout, an exception or a missing number is a NO, never a pass.
- Cheapest first.     Local checks run before anything that needs the network.

  1 SESSION    market open, inside the entry window, ticket not expired, stop/target on the right side
  2 EXIT       can you get OUT? not in F&O ban, stop reachable inside the circuit band
  3 LIQUIDITY  bid-ask spread, visible depth, your quantity vs the day's volume
  4 EXPOSURE   trades today, open positions, same stock already open, portfolio heat, margin
  5 HISTORY    daily loss limit, stock already stopped you out today, this setup's own track record
  6 CHASE      live price vs max entry and stop; reward:risk left AFTER charges
  7 FRESHNESS  the quote, the signal bar and the daily context are all recent and real

When they run: once when the scanner raises a ticket, and again after you tap Approve (the run that counts).
Every decision is appended to journal/gate_log.jsonl. `python run.py gates audit` then replays what the
price did next, so you can see which gates save money and which only cost you winners.

Paper mode without a Kite login has only a delayed price. Checks that need the exchange's quote are then
reported as "not checked" (never as passed). In live mode the same gap is a rejection.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from .risk import costs

LOG = Path("journal/gate_log.jsonl")
OUTCOMES = Path("journal/gate_outcomes.json")

DEFAULTS = {
    "entry_from": "09:30",            # no trades in the first 15 minutes
    "circuit_buffer_pct": 1.0,        # price and stop must stay this far inside the circuit band
    "max_spread_pct": 0.10,           # bid-ask spread, cash and futures
    "max_option_spread_pct": 2.0,     # bid-ask spread, each option leg
    "min_depth_cover": 1.0,           # visible depth on your side of the book / your quantity
    "max_volume_share_pct": 1.0,      # your quantity as % of volume traded so far today
    "max_trades_day": 3,
    "min_setup_history": 20,          # resolved signals before a setup counts as proven
    "min_setup_avg_r": 0.0,           # a proven setup must average more than this
    "unproven_size_factor": 0.5,      # live size for a setup without enough history
    "min_net_rr": 1.0,                # reward:risk to T1 from the live price, after charges
    "max_quote_age_sec": 10,
    "max_signal_age_min": 12,         # signal bar's start time; ~15-min delayed data fails this in live mode
    "paper_quote_age_min": 30,        # paper mode on delayed data
    "paper_signal_age_min": 45,
}
NAMES = ["SESSION", "EXIT", "LIQUIDITY", "EXPOSURE", "HISTORY", "CHASE", "FRESHNESS"]
INDEX_KITE = {"NIFTY": "NIFTY 50", "BANKNIFTY": "NIFTY BANK", "FINNIFTY": "NIFTY FIN SERVICE"}


class Reject(Exception):
    """A gate said no."""


def settings(cfg) -> dict:
    s = {**DEFAULTS, **(cfg.get("gates") or {})}
    unknown = set(s) - set(DEFAULTS)
    if unknown:                       # a typo in config must not silently leave a limit at its default
        raise ValueError(f"unknown gates setting(s) in config.yaml: {', '.join(sorted(unknown))}")
    return s


def cash_key(underlying: str) -> str:
    return "NSE:" + INDEX_KITE.get(underlying, underlying)


def setup_key(trigger: str) -> str:
    """'previous-day high breakout (1300.0)' → 'previous-day high breakout'."""
    return (trigger or "unknown").split("(")[0].strip()


# ------------------------------------------------------------------ where the facts come from
class KiteSource:
    """Live facts from Kite. Errors propagate on purpose: the runner turns them into a rejection."""
    strict = True

    def __init__(self, ex):
        self.ex = ex

    def quotes(self, keys):
        return self.ex.kite.quote(keys)

    def funds(self) -> float:
        return float(self.ex.kite.margins()["equity"]["available"]["live_balance"])

    def book(self) -> dict:
        items = list(self.ex.trades["items"].values())
        opened = [r for r in items if r["status"] in ("ENTRY_SENT", "OPEN")]
        # the broker's own day P&L also covers open losses and trades placed outside TradeHub
        day_pnl = sum(float(p["m2m"]) for p in self.ex.kite.positions()["net"])
        return {"day_pnl": day_pnl,
                "trades": sum(r["status"] not in ("REJECTED", "CANCELLED", "EXPIRED") for r in items),
                "open": [r["t"]["underlying"] for r in opened],
                "open_risk": sum(r["risk_amt"] for r in opened),
                "stopped": [r["t"]["underlying"] for r in items if r["status"] == "STOP HIT"]}


class PaperSource:
    """Paper mode without Kite: delayed Yahoo price; limits counted from the paper journal."""
    strict = False

    def __init__(self, cfg, feed=None):
        self.cfg, self._feed = cfg, feed

    def quotes(self, keys):
        if self._feed is None:
            from .live import Feed
            self._feed = Feed(self.cfg)
        back = {v: k for k, v in INDEX_KITE.items()}
        names = {k: back.get(k.split(":", 1)[1], k.split(":", 1)[1]) for k in keys if k.startswith("NSE:")}
        bars = self._feed.bars5(list(names.values()))
        return {k: {"last_price": float(bars[s]["Close"].iloc[-1]), "timestamp": bars[s].index[-1].to_pydatetime()}
                for k, s in names.items() if s in bars and len(bars[s])}

    def funds(self):
        return None

    def book(self) -> dict:
        path, today, recs = Path("journal/paper_orders.jsonl"), date.today().isoformat(), []
        if path.exists():
            recs = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
        recs = [r for r in recs if r["ts"][:10] == today and r["accepted"] and r.get("intraday")]
        out = {k: v for k, v in _outcomes().items() if v["date"] == today}
        return {"day_pnl": None, "trades": len(recs), "open": [r["symbol"] for r in recs],
                "open_risk": sum(r.get("risk_amt", 0) for r in recs),
                "stopped": [v["symbol"] for v in out.values() if v["result"] == "STOP" and v["passed"]]}


# ------------------------------------------------------------------ the checklist
class Checklist:
    """run() returns {ok, gate, reason, notes, size_factor, ...}. It never raises and never places orders."""

    def __init__(self, cfg, source, clock=datetime.now, monotonic=time.monotonic):
        self.cfg, self.src, self.now, self.mono = cfg, source, clock, monotonic
        self.s = settings(cfg)
        self._lock = threading.Lock()

    def run(self, t: dict, qty: int, stage: str = "order", log: bool = True) -> dict:
        with self._lock:                  # the scanner and your Telegram tap run on different threads
            return self._run(t, qty, stage, log)

    def _run(self, t, qty, stage, log) -> dict:
        self.t, self.qty, self.notes, self.size_factor = t, qty, [], 1.0
        self.buy = t.get("side") == "LONG"
        self._q, self._q_at, self._book, self._ctx = None, None, None, None
        res = {"ok": True, "gate": None, "reason": "all 7 gates passed"}
        for i, name in enumerate(NAMES, 1):
            try:
                getattr(self, "_" + name.lower())()
            except Reject as e:
                res = {"ok": False, "gate": i, "reason": str(e)}
                break
            except Exception as e:        # the gate itself broke → that is a NO
                res = {"ok": False, "gate": i, "reason": f"check could not run ({type(e).__name__}: {e})"}
                break
        res.update(name=NAMES[res["gate"] - 1] if res["gate"] else None, notes=self.notes,
                   size_factor=self.size_factor, stage=stage, strict=self.src.strict)
        if log:
            self._log(res)
        return res

    # ---- plumbing
    def _unknown(self, what: str):
        """A fact is missing. Live: reject. Paper: carry on, but say it was not checked."""
        if self.src.strict:
            raise Reject(f"{what} unavailable")
        self.notes.append(f"not checked in paper mode: {what}")

    def _orders(self) -> list[tuple[str, bool]]:
        """[(quote key, is it a buy?)] for each instrument that will actually be traded."""
        t = self.t
        if t["kind"] == "spread":
            if not self.src.strict:       # contracts are only resolved with a Kite login
                return []
            return [(f"NFO:{t['buy_symbol']}", True), (f"NFO:{t['sell_symbol']}", False)]
        if not self.src.strict:           # paper futures are priced off the cash stock
            return [(cash_key(t["underlying"]), self.buy)]
        return [(f"{t['exchange']}:{t['tradingsymbol']}", self.buy)]

    def _quote(self, key: str) -> dict:
        if self._q is None:
            keys = list(dict.fromkeys([cash_key(self.t["underlying"])] + [k for k, _ in self._orders()]))
            self._q_at = self.mono()      # stamped before the call, so a slow reply counts as age
            self._q = self.src.quotes(keys)
        if key not in self._q:
            raise Reject(f"no quote for {key}")
        return self._q[key]

    def _price(self) -> float:
        px = float(self._quote(cash_key(self.t["underlying"]))["last_price"])
        if not px > 0:
            raise Reject("live price is zero or missing")
        return px

    def _context(self) -> dict:
        if self._ctx is None:
            from .live import CTX_FILE
            self._ctx = json.loads(CTX_FILE.read_text())     # missing file raises → reject
        return self._ctx

    def _books(self) -> dict:
        if self._book is None:
            self._book = self.src.book()
        return self._book

    def risk_amt(self) -> float:
        t = self.t
        if t["kind"] == "spread":
            return t["max_loss"] * self.qty / (t["lots"] * t["lot"])
        return abs(t["entry"] - t["stop"]) * self.qty

    # ---- 1
    def _session(self):
        from .freshness import is_trading_day
        t, now = self.t, self.now()
        if self.qty < 1:
            raise Reject("quantity is zero")
        if t["side"] not in ("LONG", "SHORT"):
            raise Reject(f"unknown side {t['side']}")
        if not (t["stop"] < t["entry"] < t["t1"] if self.buy else t["stop"] > t["entry"] > t["t1"]):
            raise Reject(f"levels don't make sense: entry {t['entry']}, stop {t['stop']}, target {t['t1']}")
        if now > datetime.fromisoformat(t["expires"]):
            raise Reject("ticket expired")
        if not is_trading_day(now.date()):
            raise Reject("NSE is closed today")
        first, last = self.s["entry_from"], self.cfg.get("live", {}).get("last_entry", "14:45")
        if not first <= now.strftime("%H:%M") <= last:
            raise Reject(f"outside the entry window {first}–{last}")

    # ---- 2
    def _exit(self):
        t = self.t
        if t["underlying"] in self._context()["ban"]:
            raise Reject(f"{t['underlying']} is in the F&O ban list")
        if t["kind"] == "spread":
            return                        # both legs are bought/sold at limits; loss is capped at the debit
        key, _ = self._orders()[0]
        q, px = self._quote(key), self._price()
        lo, hi = q.get("lower_circuit_limit"), q.get("upper_circuit_limit")
        if not lo or not hi:
            return self._unknown("circuit limits")
        own = float(q["last_price"])
        stop = t["stop"] + (own - px)     # futures trade at a basis to the cash price the stop is quoted in
        b = self.s["circuit_buffer_pct"] / 100
        if not lo * (1 + b) < own < hi * (1 - b):
            raise Reject(f"price {own} is within {self.s['circuit_buffer_pct']}% of a circuit limit ({lo}–{hi})")
        if (self.buy and stop <= lo * (1 + b)) or (not self.buy and stop >= hi * (1 - b)):
            raise Reject(f"stop {stop:.2f} sits at or beyond the circuit limit; it might never fill")

    # ---- 3
    def _liquidity(self):
        s, spread_kind = self.s, self.t["kind"] == "spread"
        if not self._orders():
            return self._unknown("option leg quotes")
        for key, is_buy in self._orders():
            q = self._quote(key)
            depth, vol = q.get("depth"), q.get("volume")
            if not depth or vol is None:
                self._unknown("order book depth")
                continue
            bids = [x for x in depth["buy"] if x["quantity"] > 0 and x["price"] > 0]
            asks = [x for x in depth["sell"] if x["quantity"] > 0 and x["price"] > 0]
            if not bids or not asks:
                raise Reject(f"{key}: one side of the order book is empty")
            bid, ask = max(x["price"] for x in bids), min(x["price"] for x in asks)
            pct, cap = 100 * (ask - bid) / ((ask + bid) / 2), s["max_option_spread_pct" if spread_kind else "max_spread_pct"]
            if pct > cap:
                raise Reject(f"{key}: bid-ask spread {pct:.2f}% > {cap}%")
            seen = sum(x["quantity"] for x in (asks if is_buy else bids))
            if seen < self.qty * s["min_depth_cover"]:
                raise Reject(f"{key}: only {seen} on offer for your {self.qty}")
            if self.qty > vol * s["max_volume_share_pct"] / 100:
                raise Reject(f"{key}: {self.qty} is over {s['max_volume_share_pct']}% of today's volume ({vol})")

    # ---- 4
    def _exposure(self):
        a, b, t = self.cfg["account"], self._books(), self.t
        if b["trades"] >= self.s["max_trades_day"]:
            raise Reject(f"already {b['trades']} trades today (max {self.s['max_trades_day']})")
        if len(b["open"]) >= a["max_open_positions"]:
            raise Reject(f"{len(b['open'])} positions open (max {a['max_open_positions']})")
        if t["underlying"] in b["open"]:
            raise Reject(f"already in {t['underlying']} today; no doubling up")
        heat, cap = b["open_risk"] + self.risk_amt(), a["capital"] * a["max_portfolio_heat_pct"] / 100
        if heat > cap:
            raise Reject(f"open risk would be ₹{heat:,.0f} (max ₹{cap:,.0f})")
        funds = self.src.funds()
        if funds is None:
            return self._unknown("available margin")
        # the ticket's estimate covers: stock = whole quantity, futures = ONE lot, spread = all lots
        covers = {"stock": t.get("qty"), "futures": t.get("lot"), "spread": (t.get("lots") or 0) * (t.get("lot") or 0)}[t["kind"]]
        per_unit = t.get("margin_est", 0) / max(1, covers or 0)
        need = per_unit * self.qty
        if not need > 0:
            raise Reject("no margin estimate on the ticket")
        if need > funds:
            raise Reject(f"needs about ₹{need:,.0f} margin, ₹{funds:,.0f} available")

    # ---- 5
    def _history(self):
        a, b, t = self.cfg["account"], self._books(), self.t
        lim = a["capital"] * a["daily_loss_limit_pct"] / 100
        if b["day_pnl"] is None:
            self._unknown("today's P&L")
        elif b["day_pnl"] <= -lim:
            raise Reject(f"daily loss limit hit (₹{b['day_pnl']:,.0f}); done for the day")
        if t["underlying"] in b["stopped"]:
            raise Reject(f"{t['underlying']} already stopped you out today")
        n, avg = setup_stats(setup_key(t.get("trigger")))
        if n < self.s["min_setup_history"]:            # no history is not a clean history
            if self.src.strict:
                self.size_factor = self.s["unproven_size_factor"]
            self.notes.append(f"unproven setup ({n}/{self.s['min_setup_history']} resolved signals)"
                              + (f", size ×{self.size_factor}" if self.src.strict else ""))
        elif avg <= self.s["min_setup_avg_r"]:
            raise Reject(f"this setup averages {avg:+.2f}R over its last {n} signals")

    # ---- 6
    def _chase(self):
        t, px = self.t, self._price()
        sign = 1 if self.buy else -1
        # spreads carry no max_entry: allow the same 15%-of-risk chase on the index level
        cap = t.get("max_entry") or t["entry"] + 0.15 * (t["entry"] - t["stop"])
        if (px - cap) * sign > 0:
            raise Reject(f"price {px} has run past max entry {round(cap, 2)}")
        if (px - t["stop"]) * sign <= 0:
            raise Reject(f"price {px} is already through the stop {t['stop']}")
        if t["kind"] == "spread":
            if not self._orders():
                return self._unknown("live spread debit")
            (bk, _), (sk, _) = self._orders()
            debit = min(x["price"] for x in self._quote(bk)["depth"]["sell"] if x["price"] > 0) \
                - max(x["price"] for x in self._quote(sk)["depth"]["buy"] if x["price"] > 0)
            if debit > t["buy_limit"] - t["sell_limit"]:
                raise Reject(f"spread now costs {debit:.2f}, limit was {t['buy_limit'] - t['sell_limit']:.2f}")
            return
        fill = px if t["kind"] == "futures" else (max if self.buy else min)(px, t["entry"])
        c = costs(fill * self.qty, fill * self.qty, "futures" if t["kind"] == "futures" else "intraday")
        reward, risk = abs(t["t1"] - fill) * self.qty - c, abs(fill - t["stop"]) * self.qty + c
        if reward / risk < self.s["min_net_rr"]:
            raise Reject(f"only {reward / risk:.2f}R left to target after charges (min {self.s['min_net_rr']})")

    # ---- 7 (last on purpose: it checks that the answers above were real)
    def _freshness(self):
        from .freshness import last_close_dt
        s, now, live = self.s, self.now(), self.src.strict
        for key in dict.fromkeys([cash_key(self.t["underlying"])] + [k for k, _ in self._orders()]):
            ts = self._quote(key).get("timestamp")
            if not ts:
                raise Reject(f"{key}: quote has no timestamp")
            ts = ts if isinstance(ts, datetime) else datetime.fromisoformat(str(ts))
            age, cap = (now - ts.replace(tzinfo=None)).total_seconds(), s["max_quote_age_sec"] if live else s["paper_quote_age_min"] * 60
            if age < -5:
                raise Reject(f"{key}: quote is from the future; check this computer's clock and IST time zone")
            if age > cap:
                raise Reject(f"{key}: quote is {age:.0f}s old (max {cap}s)")
        bar = self.t.get("bar_time")
        if not bar:
            self._unknown("signal bar time")
        else:
            age = (now - datetime.combine(now.date(), datetime.strptime(bar, "%H:%M").time())).total_seconds() / 60
            cap = s["max_signal_age_min"] if live else s["paper_signal_age_min"]
            if not 0 <= age <= cap:
                raise Reject(f"signal bar {bar} is {age:.0f} min old (max {cap})")
        ctx_day, need = datetime.strptime(self._context()["date"], "%a %d %b %Y").date(), last_close_dt(now).date()
        if ctx_day < need:
            raise Reject(f"daily levels are from {ctx_day}, need {need}; run premarket")
        took = self.mono() - self._q_at
        if took > s["max_quote_age_sec"] and live:
            raise Reject(f"checks took {took:.0f}s; the quote is no longer current")

    def _log(self, res):
        t, px = self.t, None
        if self._q:
            px = self._q.get(cash_key(t["underlying"]), {}).get("last_price")
        rec = {"ts": self.now().isoformat(timespec="seconds"), "id": t.get("id"), "stage": res["stage"],
               "symbol": t.get("underlying"), "kind": t.get("kind"), "side": t.get("side"), "setup": setup_key(t.get("trigger")),
               "score": t.get("score"), "qty": self.qty, "entry": t.get("entry"), "stop": t.get("stop"), "t1": t.get("t1"),
               "price": px, **{k: res[k] for k in ("ok", "gate", "name", "reason", "notes", "strict")}}
        LOG.parent.mkdir(exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")


def describe(res: dict) -> str:
    if res["ok"]:
        skipped = [n for n in res["notes"] if n.startswith("not checked")]
        head = "✅ Gates 7/7" if not skipped else f"🟡 Gates passed, {len(skipped)} item(s) not checked"
        return head + ("\n" + "\n".join("  · " + n for n in res["notes"]) if res["notes"] else "")
    return f"🚫 Gate {res['gate']} {res['name']}: {res['reason']}"


# ------------------------------------------------------------------ reject audit
def _outcomes() -> dict:
    return json.loads(OUTCOMES.read_text(encoding="utf-8")) if OUTCOMES.exists() else {}


def _decisions() -> dict:
    """Final decision per ticket (the order-stage run replaces the signal-stage run)."""
    out = {}
    if LOG.exists():
        for line in LOG.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                out[r["id"]] = r
    return out


def setup_stats(setup: str, last: int = 60) -> tuple[int, float]:
    """(count, average R) for a setup, over signals that cleared the gates or were blocked only by Gate 5.
    Keeping the Gate 5 rejects lets a benched setup earn its way back."""
    rs = [v["r"] for v in sorted(_outcomes().values(), key=lambda v: v["ts"])
          if v["setup"] == setup and (v["passed"] or v["gate"] == 5)][-last:]
    return len(rs), (sum(rs) / len(rs) if rs else 0.0)


def replay(d: dict, bars) -> dict | None:
    """What a trade taken at decision time would have done by 15:10. Stop wins if one bar touches both."""
    ts, buy = datetime.fromisoformat(d["ts"]), d["side"] == "LONG"
    entry = float(d["price"] or d["entry"])
    risk = (entry - d["stop"]) * (1 if buy else -1)
    if risk <= 0:
        return None                       # already through the stop: there was no trade to take
    end = datetime.combine(ts.date(), datetime.strptime("15:10", "%H:%M").time())
    after = bars[(bars.index > ts) & (bars.index < end)]
    if not len(after):
        return None
    for _, b in after.iterrows():
        if (b["Low"] <= d["stop"]) if buy else (b["High"] >= d["stop"]):
            return {"result": "STOP", "r": -1.0}
        if (b["High"] >= d["t1"]) if buy else (b["Low"] <= d["t1"]):
            return {"result": "TARGET", "r": round(abs(d["t1"] - entry) / risk, 2)}
    last = float(after["Close"].iloc[-1])
    return {"result": "TIME", "r": round((last - entry) * (1 if buy else -1) / risk, 2)}


def resolve(cfg, feed=None, now: datetime | None = None) -> int:
    """Work out what happened after each logged decision. 5-min history is short, so run it at least twice a week."""
    now, done = now or datetime.now(), _outcomes()
    todo = [d for d in _decisions().values() if d["id"] not in done
            and now >= datetime.fromisoformat(d["ts"]).replace(hour=15, minute=35, second=0)
            and now - datetime.fromisoformat(d["ts"]) < timedelta(days=6)]
    if not todo:
        return 0
    if feed is None:
        from .live import Feed
        feed = Feed(cfg)
    bars, n = feed.bars5(sorted({d["symbol"] for d in todo})), 0
    for d in todo:
        res = replay(d, bars[d["symbol"]]) if d["symbol"] in bars else None
        if res:
            done[d["id"]] = {"ts": d["ts"], "date": d["ts"][:10], "symbol": d["symbol"], "setup": d["setup"],
                             "passed": d["ok"], "gate": d["gate"], "reason": d["reason"], **res}
            n += 1
    OUTCOMES.parent.mkdir(exist_ok=True)
    OUTCOMES.write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
    return n


def audit(days: int = 7, now: datetime | None = None) -> str:
    since = ((now or datetime.now()) - timedelta(days=days)).isoformat()
    dec = [d for d in _decisions().values() if d["ts"] >= since]
    out = [v for v in _outcomes().values() if v["ts"] >= since]
    if not dec:
        return f"No gate decisions in the last {days} days."
    ran, leaks = [v for v in out if not v["passed"] and v["r"] > 0], [v for v in out if v["passed"] and v["result"] == "STOP"]
    lines = [f"Gate audit, last {days} days: {len(dec)} tickets, {sum(d['ok'] for d in dec)} passed, "
             f"{sum(not d['ok'] for d in dec)} rejected, {len(out)} with a known outcome", "",
             f"{'Gate':14}{'Rejected':>9}{'Resolved':>9}{'Would-be R':>11}   Verdict"]
    for i, name in enumerate(NAMES, 1):
        rej, res = [d for d in dec if d["gate"] == i], [v for v in out if v["gate"] == i]
        if rej:
            tot = sum(v["r"] for v in res)
            verdict = "too few to judge" if len(res) < 10 else "earning its keep" if tot <= 0 else "costing you winners, review the limit"
            lines.append(f"{i} {name:12}{len(rej):>9}{len(res):>9}{tot:>+11.1f}   {verdict}")
    ok = [v for v in out if v["passed"]]
    lines.append(f"{'  PASSED':14}{sum(d['ok'] for d in dec):>9}{len(ok):>9}{sum(v['r'] for v in ok):>+11.1f}   before charges")
    for title, rows in (("Rejected, then ran (what the checklist cost you)", sorted(ran, key=lambda v: -v["r"])),
                        ("Passed, then stopped out (the leaks)", leaks)):
        lines += ["", title] + ([f"  {v['ts'][:16]} {v['symbol']:12} {v['r']:+.1f}R  "
                                 + (f"gate {v['gate']}: {v['reason']}" if v["gate"] else v["setup"]) for v in rows[:15]] or ["  none"])
    return "\n".join(lines)
