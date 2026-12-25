"""Execution layer: PaperBroker (default) and KiteBroker (Zerodha Kite Connect).

SAFETY
- mode: paper unless you explicitly set broker.mode: live in config.yaml
- Every order passes RiskGuard (position limits, portfolio heat, daily-loss kill switch)
- Orders are throttled to config broker.max_orders_per_sec (default 5 — SEBI's unregistered
  retail limit is 10/sec since 1 Apr 2026)
- Live orders are LIMIT orders with a bracket of stop-loss (SL-M) placed immediately after fill
- Kite needs: API key linked to a static IP registered with Zerodha + daily login (2FA) —
  run `python run.py kite-login` each morning before 9:15.

Docs: https://kite.trade/docs/connect/v3/
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from .risk import RiskGuard, position_size


class _Throttle:
    def __init__(self, per_sec: int):
        self.gap = 1.0 / max(per_sec, 1)
        self.last = 0.0

    def wait(self):
        dt = time.time() - self.last
        if dt < self.gap:
            time.sleep(self.gap - dt)
        self.last = time.time()


class PaperBroker:
    def __init__(self, cfg):
        self.cfg = cfg
        self.guard = RiskGuard(cfg)
        self.log = Path("journal/paper_orders.jsonl")
        self.log.parent.mkdir(exist_ok=True)

    def place(self, symbol, side, entry, stop, target, regime_mult=1.0, intraday=True, tag="tradehub"):
        size = position_size(self.cfg, entry, stop, regime_mult, intraday)
        ok, why = self.guard.can_open(size.get("risk_amt", 0))
        rec = {"ts": datetime.now().isoformat(timespec="seconds"), "mode": "paper", "symbol": symbol,
               "side": side, "intraday": intraday, "entry": entry, "stop": stop, "target": target, **size, "accepted": ok, "reason": why}
        if ok and size["qty"] > 0:
            self.guard.on_open(size["risk_amt"])
        with self.log.open("a") as f:
            f.write(json.dumps(rec) + "\n")
        return rec


class KiteBroker(PaperBroker):
    def __init__(self, cfg):
        super().__init__(cfg)
        from kiteconnect import KiteConnect  # pip install kiteconnect
        b = cfg["broker"]
        self.kite = KiteConnect(api_key=b["kite_api_key"])
        tok = Path(b["access_token_file"])
        if tok.exists():
            self.kite.set_access_token(tok.read_text().strip())
        self.throttle = _Throttle(b.get("max_orders_per_sec", 5))
        self._instruments = None

    # ---- daily login (SEBI requires 2FA every trading day) ----
    def login_url(self):
        return self.kite.login_url()

    def complete_login(self, request_token: str):
        data = self.kite.generate_session(request_token, api_secret=self.cfg["broker"]["kite_api_secret"])
        Path(self.cfg["broker"]["access_token_file"]).write_text(data["access_token"])
        self.kite.set_access_token(data["access_token"])
        return data["user_id"]

    # ---- data ----
    def _token(self, symbol):
        if self._instruments is None:
            self._instruments = {i["tradingsymbol"]: i["instrument_token"] for i in self.kite.instruments("NSE")}
        return self._instruments.get(symbol)

    def history(self, symbols, days):
        out = {}
        frm, to = datetime.now() - timedelta(days=int(days * 1.5)), datetime.now()
        for s in symbols:
            tok = self._token(s)
            if not tok:
                continue
            self.throttle.wait()
            rows = self.kite.historical_data(tok, frm, to, "day")
            df = pd.DataFrame(rows).rename(columns=str.title).set_index("Date")
            df.index = pd.to_datetime(df.index).tz_localize(None)
            out[s] = df[["Open", "High", "Low", "Close", "Volume"]]
        return out

    def quotes(self, symbols):
        q = self.kite.quote([f"NSE:{s}" for s in symbols])
        return pd.DataFrame([{"Symbol": k.split(":")[1], "Open": v["ohlc"]["open"], "High": v["ohlc"]["high"],
                              "Low": v["ohlc"]["low"], "LTP": v["last_price"], "PrevClose": v["ohlc"]["close"]}
                             for k, v in q.items()])

    # ---- orders ----
    def place(self, symbol, side, entry, stop, target, regime_mult=1.0, intraday=True, tag="tradehub"):
        rec = super().place(symbol, side, entry, stop, target, regime_mult, intraday, tag)
        if self.cfg["broker"]["mode"] != "live" or not rec["accepted"] or rec["qty"] <= 0:
            return rec
        k = self.kite
        product = k.PRODUCT_MIS if intraday else k.PRODUCT_CNC
        tx = k.TRANSACTION_TYPE_BUY if side == "LONG" else k.TRANSACTION_TYPE_SELL
        self.throttle.wait()
        oid = k.place_order(variety=k.VARIETY_REGULAR, exchange=k.EXCHANGE_NSE, tradingsymbol=symbol,
                            transaction_type=tx, quantity=rec["qty"], product=product,
                            order_type=k.ORDER_TYPE_SL, price=round(entry * (1.002 if side == "LONG" else 0.998), 1),
                            trigger_price=round(entry, 1), tag=tag[:20])
        rec.update({"mode": "live", "order_id": oid})
        # NOTE: place the protective SL-M after fill — see run.py `monitor` loop.
        return rec

    def square_off_all(self):
        """Emergency kill switch: cancel open orders, exit all MIS positions."""
        k = self.kite
        for o in k.orders():
            if o["status"] in ("OPEN", "TRIGGER PENDING"):
                self.throttle.wait()
                k.cancel_order(variety=o["variety"], order_id=o["order_id"])
        for p in k.positions()["net"]:
            if p["product"] == "MIS" and p["quantity"] != 0:
                self.throttle.wait()
                k.place_order(variety=k.VARIETY_REGULAR, exchange=p["exchange"], tradingsymbol=p["tradingsymbol"],
                              transaction_type=k.TRANSACTION_TYPE_SELL if p["quantity"] > 0 else k.TRANSACTION_TYPE_BUY,
                              quantity=abs(p["quantity"]), product="MIS", order_type=k.ORDER_TYPE_MARKET)


def get_broker(cfg):
    if cfg["broker"].get("kite_api_key"):
        try:
            return KiteBroker(cfg)
        except Exception as e:
            print(f"  ! Kite unavailable ({e}); using paper broker")
    return PaperBroker(cfg)
