"""Every gate must fire, and every gate must fail closed. Run: python tests/test_gates.py
If someone loosens a gate or adds a try/except that returns "pass", this file goes red."""
import copy, json, os, shutil, sys, tempfile
from datetime import datetime, timedelta
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
work = Path(tempfile.mkdtemp()); os.chdir(work); (work / "data").mkdir(); (work / "journal").mkdir()
import pandas as pd
import yaml
from tradehub import freshness, gates
freshness._fetch_nse_holidays = lambda: set()

NOW = datetime(2026, 12, 23, 11, 0)
CFG = yaml.safe_load(open(ROOT / "config.yaml", encoding="utf-8"))
CTX = {"date": "Tue 22 Dec 2026", "ban": [], "symbols": {}, "regime": {}}
CASH, FUT = "NSE:RELIANCE", "NFO:RELFUT"


def outcomes(n, r, passed=True, gate=None):
    gates.OUTCOMES.write_text(json.dumps({str(i): {"ts": f"2026-12-01T10:{i:02}", "date": "2026-12-01", "symbol": "X", "setup": "PDH break",
        "passed": passed, "gate": gate, "reason": "", "result": "STOP", "r": r} for i in range(n)}))


def quote(px, **kw):
    return {"last_price": px, "timestamp": NOW, "volume": 5_000_000, "lower_circuit_limit": px * 0.9, "upper_circuit_limit": px * 1.1,
            "depth": {"buy": [{"price": px - 0.1, "quantity": 9000}], "sell": [{"price": px + 0.1, "quantity": 9000}]}, **kw}


class Src:
    strict = True
    def __init__(self):
        self.q = {CASH: quote(1300.5), FUT: quote(1306.5), "NSE:NIFTY 50": quote(24000), "NFO:B": quote(120), "NFO:S": quote(45)}
        self.b = {"day_pnl": 0, "trades": 0, "open": [], "open_risk": 0, "stopped": []}
        self.f = 400_000
    def quotes(self, keys): return {k: self.q[k] for k in keys if k in self.q}
    def book(self): return self.b
    def funds(self): return self.f


BASE = {"id": "t1", "kind": "stock", "side": "LONG", "exchange": "NSE", "tradingsymbol": "RELIANCE", "underlying": "RELIANCE", "entry": 1300.0,
        "max_entry": 1301.5, "stop": 1290.0, "t1": 1320.0, "qty": 400, "lot": 500, "lots": 1, "margin_est": 104_000, "trigger": "PDH break (1299)",
        "score": 95, "bar_time": "10:55", "expires": (NOW + timedelta(minutes=5)).isoformat()}
SPREAD = {**BASE, "kind": "spread", "exchange": "NFO", "tradingsymbol": None, "underlying": "NIFTY", "buy_symbol": "B", "sell_symbol": "S", "entry": 24000,
          "stop": 23950, "t1": 24075, "max_entry": None, "buy_limit": 123.6, "sell_limit": 43.65, "lot": 65, "lots": 1, "max_loss": 4875, "margin_est": 5118}
SHORT = {**BASE, "side": "SHORT", "stop": 1310.0, "t1": 1280.0, "max_entry": 1298.5}
FUTURE = {**BASE, "kind": "futures", "exchange": "NFO", "tradingsymbol": "RELFUT", "margin_est": 117_000}
n = 0


def check(label, want, ticket=BASE, qty=None, src=None, now=NOW, ctx=CTX, cfg=CFG, says="", mono=None, **over):
    """want = gate number that must reject, or None for a pass."""
    global n
    gates_ctx = work / "data/live_context.json"
    gates_ctx.write_text(json.dumps(ctx)) if ctx else gates_ctx.unlink(missing_ok=True)
    t = {**copy.deepcopy(ticket), **over}
    q = qty if qty is not None else (t["lots"] * t["lot"] if t["kind"] != "stock" else t["qty"])
    kw = {"monotonic": mono} if mono else {}
    r = gates.Checklist(cfg, src or Src(), clock=lambda: now, **kw).run(t, q, log=False)
    assert r["gate"] == want and says in r["reason"], f"{label}: wanted gate {want} '{says}', got {r['gate']}: {r['reason']}"
    n += 1
    print(f"ok  {label:52} {'pass' if r['ok'] else 'gate ' + str(r['gate']) + ': ' + r['reason']}")
    return r


def src(**kw):
    s = Src()
    for k, v in kw.items(): setattr(s, k, v)
    return s
def q(key=CASH, **kw):
    s = Src(); s.q[key].update(kw); return s
def book(**kw):
    s = Src(); s.b.update(kw); return s
def broken(name):
    s = Src()
    def boom(*a): raise TimeoutError("read timed out")
    setattr(s, name, boom); return s


outcomes(20, 0.4)
check("clean long", None); check("clean short", None, SHORT); check("clean futures", None, FUTURE); check("clean spread", None, SPREAD)
# 1 session
check("Saturday", 1, now=datetime(2026, 12, 19, 11, 0), says="closed")
check("09:20 is too early", 1, now=NOW.replace(hour=9, minute=20), says="window")
check("14:50 is too late", 1, now=NOW.replace(hour=14, minute=50), expires="2026-12-23T15:00:00", says="window")
check("expired ticket", 1, expires=(NOW - timedelta(seconds=1)).isoformat(), says="expired")
check("stop above entry on a long", 1, stop=1305.0, says="sense")
check("zero quantity (half of one lot)", 1, FUTURE, qty=0, says="zero")
# 2 exit
check("F&O ban", 2, ctx={**CTX, "ban": ["RELIANCE"]}, says="ban")
check("no context file, so ban list unknown", 2, ctx=None, says="could not run")
check("near upper circuit", 2, src=q(upper_circuit_limit=1305.0), says="circuit")
check("stop beyond lower circuit", 2, src=q(lower_circuit_limit=1285.0), says="never fill")
check("short stop beyond upper circuit", 2, SHORT, src=q(upper_circuit_limit=1315.0), says="never fill")
check("circuit limits missing", 2, src=q(lower_circuit_limit=None), says="unavailable")
# 3 liquidity
check("wide spread", 3, src=q(depth={"buy": [{"price": 1298, "quantity": 9000}], "sell": [{"price": 1303, "quantity": 9000}]}), says="spread")
check("thin book", 3, src=q(depth={"buy": [{"price": 1300.4, "quantity": 9000}], "sell": [{"price": 1300.6, "quantity": 50}]}), says="on offer")
check("empty side", 3, src=q(depth={"buy": [{"price": 1300.4, "quantity": 9000}], "sell": [{"price": 0, "quantity": 0}]}), says="empty")
check("too big for the day's volume", 3, src=q(volume=20_000), says="volume")
check("depth missing", 3, src=q(depth=None), says="unavailable")
check("far option leg illiquid", 3, SPREAD, src=q("NFO:S", depth={"buy": [{"price": 40, "quantity": 9000}], "sell": [{"price": 50, "quantity": 9000}]}), says="spread")
# 4 exposure
check("4th trade", 4, src=book(trades=3), says="trades today")
check("too many open", 4, src=book(open=list("ABCDEF")), says="positions open")
check("already in this stock", 4, src=book(open=["RELIANCE"]), says="doubling")
check("portfolio heat", 4, src=book(open_risk=22_000), says="open risk")
check("not enough margin", 4, src=src(f=50_000), says="margin")
check("2 futures lots need 2x margin", 4, FUTURE, src=src(f=200_000), lots=2, qty=1000, says="234,000")
check("positions call times out", 4, src=broken("book"), says="could not run")
check("funds call times out", 4, src=broken("funds"), says="could not run")
# 5 history
check("daily loss limit", 5, src=book(day_pnl=-10_000), says="daily loss")
check("stopped out here already", 5, src=book(stopped=["RELIANCE"]), says="stopped you out")
outcomes(20, -0.2); check("losing setup, despite score 95", 5, says="averages")
outcomes(20, -0.2, passed=False, gate=3); assert check("rejects by other gates don't count as history", None)["size_factor"] == 0.5
outcomes(19, 0.4); assert check("unproven setup trades half size", None)["size_factor"] == 0.5
gates.OUTCOMES.write_text("{broken"); check("history file corrupt", 5, says="could not run")
outcomes(20, 0.4)
# 6 chase
check("price ran away", 6, src=q(last_price=1301.6), says="run past")
check("short ran away", 6, SHORT, src=q(last_price=1298.4), says="run past")
check("through the stop", 6, src=q(last_price=1290.0), says="stop")
check("too little left to target", 6, t1=1310.0, says="after charges")
check("spread got dearer", 6, SPREAD, src=q("NFO:B", depth={"buy": [{"price": 126, "quantity": 9000}], "sell": [{"price": 126.2, "quantity": 9000}]}), says="costs")
# 7 freshness
check("47 s old quote", 7, src=q(timestamp=NOW - timedelta(seconds=47)), says="47s old")
check("stale futures quote, fresh cash quote", 7, FUTURE, src=q(FUT, timestamp=NOW - timedelta(seconds=47)), says="RELFUT")
check("quote without a timestamp", 7, src=q(timestamp=None), says="no timestamp")
check("wrong clock or time zone", 7, src=q(timestamp=NOW + timedelta(hours=5)), says="clock")
check("15-min delayed signal", 7, bar_time="10:40", says="signal bar")
check("signal time missing", 7, bar_time=None, says="unavailable")
check("daily levels a session old", 7, ctx={**CTX, "date": "Mon 21 Dec 2026"}, says="premarket")
ticks = iter([0.0, 11.0]); check("checks took 11 s", 7, mono=lambda: next(ticks), says="took")
# network down
check("quote call times out", 2, src=broken("quotes"), says="could not run")
check("symbol missing from the reply", 2, src=src(q={}), says="no quote")

# config typo is an error, not a silent default
try: gates.settings({"gates": {"max_tradez_day": 1}}); raise SystemExit("typo accepted")
except ValueError as e: print("ok  config typo →", e)

# paper mode: gaps are reported, never shown as a clean pass; a missing price still rejects
class Feed:
    def __init__(self, bars): self.b = bars
    def bars5(self, syms): return {s: self.b for s in syms if self.b is not None}
bar = pd.DataFrame({"Close": [1300.5]}, index=[NOW - timedelta(minutes=20)])
r = check("paper on delayed data", None, src=gates.PaperSource(CFG, Feed(bar)), bar_time="10:40")
assert any("not checked" in x for x in r["notes"]) and "7/7" not in gates.describe(r)
check("paper with no price at all", 2, src=gates.PaperSource(CFG, Feed(None)), says="no quote")
gates.Path("journal/paper_orders.jsonl").write_text("".join(json.dumps({"ts": datetime.now().isoformat(), "symbol": s, "accepted": True, "intraday": True, "risk_amt": 1}) + "\n" for s in "ABC"))
check("paper trade cap survives a restart", 4, src=gates.PaperSource(CFG, Feed(bar)), bar_time="10:40", says="trades today")

# scanner thread and tap thread share one checklist: tickets must not mix
import threading, time as _time
class Slow(Src):
    def quotes(self, keys): _time.sleep(0.02); return super().quotes(keys)
shared, got = gates.Checklist(CFG, Slow(), clock=lambda: NOW), []
(work / "data/live_context.json").write_text(json.dumps(CTX))
def hit(t, want): got.append(shared.run(t, 400, log=False)["gate"] == want)
th = [threading.Thread(target=hit, args=a) for a in [(BASE, None), ({**BASE, "t1": 1310.0}, 6)] * 10]
[x.start() for x in th]; [x.join() for x in th]
assert all(got) and len(got) == 20; n += 1; print("ok  two threads, one checklist")

# audit replay
idx = pd.date_range(NOW - timedelta(minutes=5), periods=4, freq="5min")
def bars(hi, lo): return pd.DataFrame({"High": hi, "Low": lo, "Close": [1300] * 4}, index=idx)
d = {"ts": NOW.isoformat(), "side": "LONG", "price": 1300.0, "entry": 1300.0, "stop": 1290.0, "t1": 1320.0}
assert gates.replay(d, bars([1330, 1330, 1305, 1321], [1299] * 4))["result"] == "TARGET"      # bars up to decision time ignored
assert gates.replay(d, bars([1330, 1330, 1325, 1305], [1280, 1280, 1289, 1299])) == {"result": "STOP", "r": -1.0}   # both touched → stop
assert gates.replay(d, bars([1305] * 4, [1299] * 4)) == {"result": "TIME", "r": 0.0}
assert gates.replay({**d, "price": 1289}, bars([1305] * 4, [1299] * 4)) is None
gates.OUTCOMES.unlink()
c = gates.Checklist(CFG, book(trades=3), clock=lambda: NOW); (work / "data/live_context.json").write_text(json.dumps(CTX)); c.run(BASE, 400)
later = NOW.replace(hour=16)
assert gates.resolve(CFG, Feed(bars([1330, 1330, 1305, 1321], [1299] * 4)), now=later) == 1
assert gates.resolve(CFG, Feed(None), now=later) == 0
rep = gates.audit(now=later); print("\n" + rep); assert "EXPOSURE" in rep and "RELIANCE" in rep.split("then ran")[1]
print(f"\nALL {n} GATE CHECKS PASSED")
os.chdir(ROOT); shutil.rmtree(work)
