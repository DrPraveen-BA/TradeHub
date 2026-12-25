"""One-tap trade approval on your phone via Telegram → order on Kite.

Flow
  live scanner finds a strong setup → Telegram message with the full plan and buttons:
      [✅ Approve]  [½ size]  [❌ Skip]
  you tap Approve → the bot re-checks price, risk limits and margin, then places the LIMIT entry on Kite;
  when it fills it places the stop + target (or a GTT OCO for swing trades) and tells you every step.
  No tap = nothing happens. Each approval expires after `approval.expiry_min` minutes.

Why Telegram (not a web link): the bot "long-polls" Telegram from your PC/VPS, so nothing on your
computer is exposed to the internet, and only YOUR chat id is obeyed.

Chat commands:  /status  /pnl  /pause  /resume  /killswitch (asks for confirmation)  /help
Run:  python run.py autotrade      (it also runs the live scanner in the same process)
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

PENDING = Path("data/pending_trades.json")


class Telegram:
    def __init__(self, token: str, chat_id: str):
        self.base = f"https://api.telegram.org/bot{token}"
        self.chat = str(chat_id)
        self.offset = None

    def _post(self, method, **data):
        import requests
        try:
            r = requests.post(f"{self.base}/{method}", json=data, timeout=35)
            return r.json()
        except Exception as e:
            print(f"  ! telegram {method} failed: {e}")
            return {}

    def send(self, text, buttons=None):
        payload = {"chat_id": self.chat, "text": text[:4000], "disable_web_page_preview": True}
        if buttons:
            payload["reply_markup"] = {"inline_keyboard": buttons}
        return self._post("sendMessage", **payload)

    def edit(self, msg_id, text):
        return self._post("editMessageText", chat_id=self.chat, message_id=msg_id, text=text[:4000])

    def answer(self, cb_id, text=""):
        return self._post("answerCallbackQuery", callback_query_id=cb_id, text=text[:190])

    def updates(self, timeout=25):
        data = {"timeout": timeout, "allowed_updates": ["message", "callback_query"]}
        if self.offset is not None:
            data["offset"] = self.offset
        res = self._post("getUpdates", **data).get("result", [])
        if res:
            self.offset = res[-1]["update_id"] + 1
        return res


def _load():
    try:
        return json.loads(PENDING.read_text())
    except Exception:
        return {}


def _save(p):
    PENDING.parent.mkdir(exist_ok=True)
    PENDING.write_text(json.dumps(p, default=str))


def _tick(x: float) -> float:
    return round(round(x / 0.05) * 0.05, 2)


def make_pending(sig: dict, size: dict, cfg: dict, kind: str = "stock", spread: dict | None = None) -> dict:
    """Turn a live-scanner signal into an executable, expiring trade ticket (saved to data/pending_trades.json)."""
    exp = (datetime.now() + timedelta(minutes=cfg.get("approval", {}).get("expiry_min", 5))).isoformat()
    buy = sig["side"] == "LONG"
    t = {"id": uuid.uuid4().hex[:8], "kind": kind, "side": sig["side"], "horizon": "intraday",
         "score": sig["score"], "trigger": sig["trigger"], "bar_time": sig.get("time"), "expires": exp, "created": datetime.now().isoformat()}
    if kind == "spread":
        t.update(exchange="NFO", tradingsymbol=None, underlying=spread["index"], expiry=spread["expiry"],
                 k_buy=spread["k1"], k_sell=spread["k2"], opt=spread["opt"],
                 buy_label=f"{spread['index']} {spread['buy']}", sell_label=f"{spread['index']} {spread['sell']}",
                 buy_limit=_tick(spread["p_buy"] * 1.03), sell_limit=_tick(max(spread["p_sell"] * 0.97, 0.05)),
                 lot=spread["lot"], lots=spread["lots"], entry=sig["price"], stop=sig["stop"], t1=sig["t1"],
                 max_entry=None, max_loss=spread["max_loss_lot"] * spread["lots"],
                 margin_est=spread["max_loss_lot"] * spread["lots"] * 1.05)
    else:
        chase = _tick(sig["price"] + (1 if buy else -1) * 0.15 * sig["risk"])
        t.update(exchange="NSE", tradingsymbol=sig["symbol"], underlying=sig["symbol"], entry=sig["price"],
                 max_entry=chase, stop=_tick(sig["stop"]), t1=_tick(sig["t1"]), t2=sig.get("t2"),
                 qty=size.get("qty", 0), lot=size.get("lot"), lots=size.get("lots", 0),
                 margin_est=round(sig["price"] * size.get("qty", 0) / cfg["account"].get("intraday_leverage", 5)),
                 fut_margin_est=size.get("fut_margin_est", 0))
    p = _load()
    for k in [k for k, v in p.items() if datetime.fromisoformat(v["expires"]) < datetime.now() - timedelta(hours=12)]:
        p.pop(k)
    p[t["id"]] = t
    _save(p)
    return t


def ticket_text(t: dict, body: str) -> str:
    return (f"{body}\n\nApprove within {max(1, int((datetime.fromisoformat(t['expires']) - datetime.now()).total_seconds() // 60))} min. "
            f"Ticket {t['id']}.")


def buttons(t: dict):
    row = [{"text": "✅ Approve", "callback_data": f"ok:{t['id']}"},
           {"text": "½ size", "callback_data": f"half:{t['id']}"}]
    if t["kind"] == "stock" and (t.get("lots") or 0) >= 1:
        row.append({"text": f"Futures ×{t['lots']}", "callback_data": f"fut:{t['id']}"})
    return [row, [{"text": "❌ Skip", "callback_data": f"no:{t['id']}"}]]


class ApprovalBot:
    def __init__(self, cfg):
        a = cfg.get("alerts", {})
        if not (a.get("telegram_bot_token") and a.get("telegram_chat_id")):
            raise RuntimeError("Set alerts.telegram_bot_token and alerts.telegram_chat_id in config.yaml (see README → One-tap trading).")
        self.cfg = cfg
        self.tg = Telegram(a["telegram_bot_token"], a["telegram_chat_id"])
        self.live = cfg["broker"].get("mode") == "live"
        self.paused = False
        self.exec = None
        if self.live:
            from .execution import KiteExec
            self.exec = KiteExec(cfg)
            self.gates = self.exec.gates
        else:
            from .gates import Checklist, PaperSource
            self.gates = Checklist(cfg, PaperSource(cfg))
        self._confirm_kill = None

    # called by the live scanner
    def offer(self, t: dict, body: str) -> bool:
        """Runs the 7 gates, then sends the ticket. Blocked tickets are logged and get no Approve button."""
        if self.paused:
            return False
        from .gates import describe
        if t["kind"] == "spread" and self.exec:          # the gates need the real contracts
            try:
                t = {**t, "buy_symbol": self.exec.resolve_option(t["underlying"], t["expiry"], t["k_buy"], t["opt"])[0],
                     "sell_symbol": self.exec.resolve_option(t["underlying"], t["expiry"], t["k_sell"], t["opt"])[0]}
            except Exception as e:
                print(f"  gates: {t['underlying']} spread dropped, contracts not found ({e})")
                return False
        res = self.gates.run(t, t["lots"] * t["lot"] if t["kind"] == "spread" else t["qty"], stage="signal")
        if not res["ok"]:
            print(f"  gates: {t['underlying']} {t['side']} blocked. {describe(res)}")
            return False
        body += "\n\n" + describe(res)
        mode = "" if self.live else "\n(PAPER mode — approving records a paper trade; set broker.mode: live to trade.)"
        self.tg.send(ticket_text(t, body) + mode, buttons(t))
        return True

    def _handle_cb(self, cb):
        if str(cb["message"]["chat"]["id"]) != self.tg.chat:
            return
        action, tid = cb["data"].split(":", 1)
        p = _load()
        t = p.get(tid)
        mid = cb["message"]["message_id"]
        if action == "kill":
            self.tg.answer(cb["id"])
            self.tg.edit(mid, self.exec.kill_switch() if self.exec else "Paper mode — nothing to kill.")
            return
        if action == "cancelkill":
            self.tg.answer(cb["id"], "Cancelled")
            self.tg.edit(mid, "Kill switch cancelled.")
            return
        if not t:
            self.tg.answer(cb["id"], "Ticket not found")
            return
        if action == "no":
            p.pop(tid, None)
            _save(p)
            self.tg.answer(cb["id"], "Skipped")
            self.tg.edit(mid, cb["message"]["text"].split("\n\nApprove")[0] + "\n\n❌ Skipped.")
            return
        if datetime.now() > datetime.fromisoformat(t["expires"]):
            self.tg.answer(cb["id"], "Expired")
            self.tg.edit(mid, cb["message"]["text"].split("\n\nApprove")[0] + "\n\n⌛ Expired — not placed (prices have moved).")
            return
        factor = 0.5 if action == "half" else 1.0
        if action == "fut":
            t = {**t, "kind": "futures", "exchange": "NFO", "margin_est": t.get("fut_margin_est", 0)}
        self.tg.answer(cb["id"], "Placing…")
        if self.exec:
            try:
                res = self.exec.execute(t, factor)
            except Exception as e:
                res = {"ok": False, "msg": f"Order failed: {e}"}
        else:
            from .broker import PaperBroker
            from .gates import describe
            unit = (t.get("lot") or 1) if t["kind"] != "stock" else 1
            n = int((t["lots"] if t["kind"] != "stock" else t["qty"]) * factor) * unit
            gate = self.gates.run(t, n, stage="order")
            if not gate["ok"]:
                res = {"ok": False, "msg": "Not placed. " + describe(gate)}
            elif t["kind"] == "spread":
                res = {"ok": True, "msg": f"Paper spread recorded: buy {t['buy_label']} @≤{t['buy_limit']}, "
                                          f"sell {t['sell_label']} @≥{t['sell_limit']}, {max(1, int(t['lots'] * factor))} lot(s)."}
            else:
                rec = PaperBroker(self.cfg).place(t["tradingsymbol"], t["side"], t["entry"], t["stop"], t["t1"], factor, intraday=True)
                res = {"ok": rec["accepted"], "msg": f"Paper {t['kind']} trade recorded: {rec['reason']}, qty {rec['qty']}."}
        p.pop(tid, None)
        _save(p)
        self.tg.edit(mid, cb["message"]["text"].split("\n\nApprove")[0] + ("\n\n✅ " if res["ok"] else "\n\n⚠ ") + res["msg"])

    def _handle_msg(self, m):
        if str(m["chat"]["id"]) != self.tg.chat:
            return
        txt = (m.get("text") or "").strip().lower()
        if txt in ("/start", "/help"):
            self.tg.send("TradeHub commands: /status /pnl /pause /resume /killswitch. Alerts arrive with Approve / ½ size / Skip.")
        elif txt in ("/status", "/pnl"):
            self.tg.send(self.exec.summary() if self.exec else "Paper mode: see journal/paper_orders.jsonl.")
        elif txt == "/pause":
            self.paused = True
            self.tg.send("⏸ Paused — no new trade tickets until /resume (open trades are still managed).")
        elif txt == "/resume":
            self.paused = False
            self.tg.send("▶ Resumed.")
        elif txt == "/killswitch":
            self.tg.send("Cancel ALL open orders and square off ALL intraday positions?",
                         [[{"text": "Yes, kill everything", "callback_data": "kill:all"},
                           {"text": "No", "callback_data": "cancelkill:x"}]])

    def poll_forever(self):
        last_sync = 0
        squared = False
        while True:
            for u in self.tg.updates(timeout=20):
                try:
                    if "callback_query" in u:
                        self._handle_cb(u["callback_query"])
                    elif "message" in u:
                        self._handle_msg(u["message"])
                except Exception as e:
                    print(f"  ! approval handler error: {e}")
            if self.exec and time.time() - last_sync > 10:
                for msg in self.exec.sync():
                    self.tg.send(msg)
                last_sync = time.time()
                n = datetime.now()
                if not squared and (n.hour, n.minute) >= (15, 12):
                    for msg in self.exec.square_off_intraday():
                        self.tg.send(msg)
                    squared = True

    def start_background(self):
        th = threading.Thread(target=self.poll_forever, daemon=True)
        th.start()
        return th
