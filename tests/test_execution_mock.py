"""Offline test of one-tap trading: fake Kite + fake Telegram. Run: python tests/test_execution_mock.py"""
import sys, types, json, os, shutil, tempfile
from datetime import datetime, timedelta
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
work = Path(tempfile.mkdtemp()); os.chdir(work); (work / "data").mkdir(); (work / "data/kite_token.txt").write_text("tok")

class FakeKite:
    VARIETY_REGULAR = "regular"; GTT_TYPE_OCO = "two-leg"
    def __init__(self, api_key): self.orders_ = {}; self.n = 0; self.gtts = []; self.cancelled = []
    def set_access_token(self, t): pass
    def place_order(self, variety, **kw):
        self.n += 1; oid = f"O{self.n}"; self.orders_[oid] = {"order_id": oid, "status": "OPEN", "variety": variety, **kw}; return oid
    def orders(self): return list(self.orders_.values())
    def cancel_order(self, variety, order_id): self.orders_[order_id]["status"] = "CANCELLED"; self.cancelled.append(order_id)
    def place_gtt(self, **kw): self.gtts.append(kw); return {"trigger_id": 77}
    def ltp(self, ks): return {k: {"last_price": FakeKite.px} for k in ks}
    def margins(self): return {"equity": {"available": {"live_balance": 400000}}}
    def profile(self): return {"user_id": "AB1234", "user_name": "Praveen", "exchanges": ["NSE", "NFO"]}
    def positions(self): return {"net": []}
    def quote(self, ks):
        def one(k):
            px = {"NFO:RELIANCE26DECFUT": FakeKite.px + 6, "NSE:NIFTY 50": 1300.5, "NFO:NIFTY26D0124000CE": 120.0, "NFO:NIFTY26D0124200CE": 45.0}.get(k, FakeKite.px)
            return {"last_price": px, "timestamp": NOW, "volume": 5_000_000, "lower_circuit_limit": px * 0.9, "upper_circuit_limit": px * 1.1,
                    "depth": {"buy": [{"price": px - 0.05, "quantity": 9000}], "sell": [{"price": px + 0.05, "quantity": 9000}]}}
        return {k: one(k) for k in ks}
    def instruments(self, ex):
        e = (datetime.now() + timedelta(days=10)).date()
        return [{"tradingsymbol": "RELIANCE26DECFUT", "name": "RELIANCE", "expiry": e, "strike": 0, "instrument_type": "FUT", "lot_size": 500},
                {"tradingsymbol": "NIFTY26D0124000CE", "name": "NIFTY", "expiry": e, "strike": 24000, "instrument_type": "CE", "lot_size": 75},
                {"tradingsymbol": "NIFTY26D0124200CE", "name": "NIFTY", "expiry": e, "strike": 24200, "instrument_type": "CE", "lot_size": 75}]
FakeKite.px = 1300.5
sys.modules["kiteconnect"] = types.SimpleNamespace(KiteConnect=FakeKite)

NOW = datetime(2026, 12, 23, 11, 0)            # a Wednesday session; the gates' clock is pinned to it
from tradehub import freshness, gates
freshness._fetch_nse_holidays = lambda: set()
(work / "data/live_context.json").write_text(json.dumps({"date": "Tue 22 Dec 2026", "ban": [], "symbols": {}, "regime": {}}))
(work / "journal").mkdir()
gates.OUTCOMES.write_text(json.dumps({str(i): {"ts": f"2026-12-01T10:{i:02}", "date": "2026-12-01", "symbol": "X", "setup": "PDH break",
                                               "passed": True, "gate": None, "reason": "", "result": "TARGET", "r": 0.5} for i in range(20)}))

import yaml
cfg = yaml.safe_load(open(ROOT / "config.yaml"))
cfg["broker"].update(mode="live", kite_api_key="k", kite_api_secret="s", access_token_file="data/kite_token.txt")
cfg["alerts"].update(telegram_bot_token="T", telegram_chat_id="42")
from tradehub import approve
sent = []
class FakeTG:
    chat = "42"
    def send(self, text, buttons=None): sent.append((text, buttons)); return {}
    def edit(self, mid, text): sent.append(("EDIT", text))
    def answer(self, cid, text=""): pass
bot = approve.ApprovalBot(cfg); bot.tg = FakeTG()
ex = bot.exec; k = ex.kite; ex.gates.now = lambda: NOW

sig = {"symbol": "RELIANCE", "side": "LONG", "price": 1300.0, "risk": 10.0, "stop": 1290.0, "t1": 1320.0, "t2": 1330.0,
       "score": 88, "trigger": "PDH break", "time": "10:55"}
size = {"qty": 400, "lot": 500, "lots": 1, "fut_margin_est": 117000, "budget": 5000}
t = approve.make_pending(sig, size, cfg, "stock")
bot.offer(t, "BUY RELIANCE")
labels = [b["text"] for row in sent[-1][1] for b in row]; print("buttons:", labels)
assert "Futures ×1" in labels

def cb(action, tid): return {"id": "c", "data": f"{action}:{tid}", "message": {"chat": {"id": 42}, "message_id": 1, "text": "X\n\nApprove within 5 min."}}

# 1) price ran away → skipped
FakeKite.px = 1305.0
bot._handle_cb(cb("ok", t["id"])); print(sent[-1][1]); assert "Gate 6 CHASE" in sent[-1][1] and k.n == 0
# 2) normal approve
t = approve.make_pending(sig, size, cfg, "stock"); FakeKite.px = 1300.5
bot._handle_cb(cb("ok", t["id"])); print(sent[-1][1]); o = k.orders_["O1"]
assert o["order_type"] == "LIMIT" and o["price"] == 1301.5 and o["product"] == "MIS" and o["quantity"] == 400
# fill → SL-M + target
o.update(status="COMPLETE", average_price=1300.8); msgs = ex.sync(); print(msgs)
sl = k.orders_["O2"]; tg = k.orders_["O3"]
assert sl["order_type"] == "SL-M" and sl["market_protection"] == -1 and sl["trigger_price"] == 1290.0 and tg["price"] == 1320.0
tg.update(status="COMPLETE", average_price=1320.0); msgs = ex.sync(); print(msgs); assert "O2" in k.cancelled
# 3) futures button
t = approve.make_pending(sig, size, cfg, "stock")
bot._handle_cb(cb("fut", t["id"])); print(sent[-1][1]); fo = k.orders_["O4"]
assert fo["tradingsymbol"] == "RELIANCE26DECFUT" and fo["quantity"] == 500 and fo["order_type"] == "MARKET" and fo["market_protection"] == -1
fo.update(status="COMPLETE", average_price=1306.0); print(ex.sync())       # basis +6 → stop 1296, target 1326
assert k.orders_["O5"]["trigger_price"] == 1296.0 and k.orders_["O6"]["price"] == 1326.0
# 4) spread
sp = {"index": "NIFTY", "expiry": (datetime.now() + timedelta(days=10)).strftime("%d-%b-%Y"), "buy": "24000 CE", "sell": "24200 CE",
      "k1": 24000, "k2": 24200, "opt": "CE", "p_buy": 120.0, "p_sell": 45.0, "lot": 75, "lots": 1, "max_loss_lot": 5625, "debit": 75}
ts = approve.make_pending({**sig, "symbol": "NIFTY"}, {}, cfg, "spread", sp)
bot._handle_cb(cb("ok", ts["id"])); print(sent[-1][1]); b1 = k.orders_["O7"]
assert b1["tradingsymbol"] == "NIFTY26D0124000CE" and b1["price"] == 123.6
b1.update(status="COMPLETE", average_price=121); print(ex.sync()); assert k.orders_["O8"]["transaction_type"] == "SELL"
# 5) skip + expired
t = approve.make_pending(sig, size, cfg, "stock"); bot._handle_cb(cb("no", t["id"])); assert "Skipped" in sent[-1][1]
t = approve.make_pending(sig, size, cfg, "stock")
p = approve._load(); p[t["id"]]["expires"] = (datetime.now() - timedelta(minutes=1)).isoformat(); approve._save(p)
bot._handle_cb(cb("ok", t["id"])); assert "Expired" in sent[-1][1]
# 6) stranger chat ignored
n = len(sent); x = cb("ok", "zzz"); x["message"]["chat"]["id"] = 999; bot._handle_cb(x); assert len(sent) == n
# 7) square-off & kill switch
print(ex.square_off_intraday()); print(ex.kill_switch()); print(ex.summary())
# 8) paper mode
cfg2 = json.loads(json.dumps(cfg)); cfg2["broker"]["mode"] = "paper"
pb = approve.ApprovalBot(cfg2); pb.tg = FakeTG()
import pandas as pd
class FakeFeed:
    def bars5(self, syms): return {s: pd.DataFrame({"Close": [1300.5]}, index=[NOW - timedelta(minutes=20)]) for s in syms}
pb.gates = gates.Checklist(cfg2, gates.PaperSource(cfg2, FakeFeed()), clock=lambda: NOW)
t = approve.make_pending(sig, size, cfg2, "stock")
pb._handle_cb(cb("half", t["id"])); print(sent[-1][1]); assert "Paper" in sent[-1][1]
print("\nALL EXECUTION TESTS PASSED")
shutil.rmtree(work)
