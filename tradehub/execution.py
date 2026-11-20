"""Order execution on Zerodha Kite — every order needs YOUR tap first (see approve.py).

Rules this module follows (Kite Connect / SEBI retail-algo framework, in force since 1 Apr 2026)
- Orders only go out from the static IP registered on developers.kite.trade (Kite rejects others).
- MARKET and SL-M orders must carry market protection; we send market_protection=-1 (automatic),
  which Kite turns into a protected limit order. Entries are LIMIT orders at your max-chase price.
- ≤ 10 orders/second (we throttle to 5) — so the orders carry Zerodha's generic algo ID and need no
  exchange registration.
- Daily login (2FA) is yours: `python run.py kite-login` each morning; tokens expire overnight.

Order plan for an approved trade
  intraday stock / futures : LIMIT entry → on fill: SL-M stop + LIMIT target (one cancels the other,
                              managed by the bot) → auto square-off at 15:12 if still open
  swing / positional       : LIMIT entry → on fill: GTT OCO (stop + target) that Kite holds for you
  index option spread      : BUY leg (LIMIT) → on fill: SELL leg (LIMIT); max loss = net debit
Before sending anything: fresh price check (skip if price ran past max-chase or through the stop),
RiskGuard (daily loss limit, open positions, portfolio heat) and an available-margin check.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from pathlib import Path

from .risk import RiskGuard

TRADES = Path("data/live_trades.json")


class KiteExec:
    def __init__(self, cfg):
        from kiteconnect import KiteConnect   # pip install kiteconnect
        self.cfg = cfg
        b = cfg["broker"]
        self.kite = KiteConnect(api_key=b["kite_api_key"])
        tok = Path(b["access_token_file"])
        if not tok.exists():
            raise RuntimeError("Not logged in to Kite today — run `python run.py kite-login`.")
        self.kite.set_access_token(tok.read_text().strip())
        self.guard = RiskGuard(cfg)
        self.gap = 1.0 / max(b.get("max_orders_per_sec", 5), 1)
        self._last = 0.0
        self.trades = self._load()

    # ------------------------------------------------------------ plumbing
    def _wait(self):
        dt = time.time() - self._last
        if dt < self.gap:
            time.sleep(self.gap - dt)
        self._last = time.time()

    def _load(self):
        try:
            t = json.loads(TRADES.read_text())
            return t if t.get("date") == datetime.now().strftime("%Y-%m-%d") else {"date": datetime.now().strftime("%Y-%m-%d"), "items": {}}
        except Exception:
            return {"date": datetime.now().strftime("%Y-%m-%d"), "items": {}}

    def _save(self):
        TRADES.parent.mkdir(exist_ok=True)
        TRADES.write_text(json.dumps(self.trades, default=str))

    def place(self, **kw) -> str:
        """place_order with market protection, compatible with older SDKs (raw HTTP fallback)."""
        k = self.kite
        if kw.get("order_type") in ("MARKET", "SL-M"):
            kw.setdefault("market_protection", -1)
        kw.setdefault("tag", "tradehub")
        self._wait()
        try:
            return k.place_order(variety=kw.pop("variety", k.VARIETY_REGULAR), **kw)
        except TypeError:                      # SDK without market_protection support
            variety = kw.pop("variety", "regular")
            return k._post("order.place", url_args={"variety": variety}, params=kw)["order_id"]

    # ------------------------------------------------------------ checks
    def preflight(self) -> dict:
        p = self.kite.profile()
        m = self.kite.margins()
        return {"user": p.get("user_id"), "name": p.get("user_name"), "broker": p.get("broker"),
                "exchanges": p.get("exchanges"), "products": p.get("products"),
                "equity_available": m.get("equity", {}).get("available", {}).get("live_balance"),
                "commodity_available": m.get("commodity", {}).get("available", {}).get("live_balance")}

    def ltp(self, ex_sym: str) -> float | None:
        """Needs the paid Connect plan (market data). Returns None on the free Personal plan."""
        try:
            return float(self.kite.ltp([ex_sym])[ex_sym]["last_price"])
        except Exception:
            return None

    def available_margin(self) -> float:
        try:
            return float(self.kite.margins()["equity"]["available"]["live_balance"])
        except Exception:
            return float("inf")

    # ------------------------------------------------------------ instruments (NFO master, cached per day)
    def _nfo(self):
        if getattr(self, "_nfo_cache", None) is None:
            cache = Path(f"data/kite_nfo_{datetime.now():%Y%m%d}.json")
            if cache.exists():
                self._nfo_cache = json.loads(cache.read_text())
            else:
                rows = self.kite.instruments("NFO")
                self._nfo_cache = [{"ts": r["tradingsymbol"], "name": r["name"], "exp": str(r["expiry"]), "strike": float(r["strike"]),
                                    "type": r["instrument_type"], "lot": int(r["lot_size"])} for r in rows]
                cache.parent.mkdir(exist_ok=True)
                cache.write_text(json.dumps(self._nfo_cache))
        return self._nfo_cache

    def resolve_future(self, name: str) -> tuple[str, int]:
        today = datetime.now().strftime("%Y-%m-%d")
        futs = sorted((r for r in self._nfo() if r["name"] == name and r["type"] == "FUT" and r["exp"] >= today), key=lambda r: r["exp"])
        if not futs:
            raise RuntimeError(f"No live futures contract for {name}")
        # within 3 days of expiry → roll to next month
        f = futs[1] if len(futs) > 1 and (datetime.fromisoformat(futs[0]["exp"]) - datetime.now()).days < 3 else futs[0]
        return f["ts"], f["lot"]

    def resolve_option(self, name: str, expiry: str, strike: float, typ: str) -> tuple[str, int]:
        exp = datetime.strptime(expiry, "%d-%b-%Y").strftime("%Y-%m-%d") if "-" in expiry and expiry[3:6].isalpha() else expiry
        for r in self._nfo():
            if r["name"] == name and r["type"] == typ and abs(r["strike"] - strike) < 0.01 and r["exp"] == exp:
                return r["ts"], r["lot"]
        raise RuntimeError(f"Option {name} {expiry} {strike} {typ} not found in Kite instruments")

    # ------------------------------------------------------------ approved trade → orders
    def execute(self, t: dict, size_factor: float = 1.0) -> dict:
        """t: a pending trade created by the live scanner (see approve.make_pending)."""
        side = t["side"]
        buy = side == "LONG"
        t = dict(t)
        if t["kind"] == "futures":                       # real contract + exchange lot size from Kite
            t["tradingsymbol"], t["lot"] = self.resolve_future(t["underlying"])
            qty = max(1, int(t["lots"] * size_factor)) * t["lot"]
        elif t["kind"] == "spread":
            t["buy_symbol"], t["lot"] = self.resolve_option(t["underlying"], t["expiry"], t["k_buy"], t["opt"])
            t["sell_symbol"], _ = self.resolve_option(t["underlying"], t["expiry"], t["k_sell"], t["opt"])
            qty = max(1, int(t["lots"] * size_factor)) * t["lot"]
        else:
            qty = max(1, int(t["qty"] * size_factor))
        # 1) fresh price sanity check
        sym = t["tradingsymbol"]
        px = self.ltp(f"NSE:{t['underlying']}") if t["kind"] != "spread" else None   # signal levels are on the cash price
        if px is not None:
            if (buy and px > t["max_entry"]) or (not buy and px < t["max_entry"]):
                return {"ok": False, "msg": f"Skipped: price {px} already beyond max entry {t['max_entry']} (don't chase)."}
            if (buy and px <= t["stop"]) or (not buy and px >= t["stop"]):
                return {"ok": False, "msg": f"Skipped: price {px} is through the stop {t['stop']}."}
        # 2) risk guard
        risk_amt = abs(t["entry"] - t["stop"]) * qty if t["kind"] != "spread" else t["max_loss"] * size_factor
        ok, why = self.guard.can_open(risk_amt)
        if not ok:
            return {"ok": False, "msg": f"Blocked by risk rules: {why}"}
        # 3) margin
        need = t.get("margin_est", 0) * size_factor
        if need and need > self.available_margin():
            return {"ok": False, "msg": f"Blocked: estimated margin ₹{need:,.0f} exceeds available funds."}
        # 4) send
        if t["kind"] == "spread":
            oid1 = self.place(exchange="NFO", tradingsymbol=t["buy_symbol"], transaction_type="BUY",
                              quantity=qty, product="NRML", order_type="LIMIT", price=t["buy_limit"], validity="DAY")
            rec = {"kind": "spread", "entry_oid": oid1, "status": "ENTRY_SENT", "t": t, "qty": qty,
                   "product": "NRML", "opened": datetime.now().isoformat()}
        else:
            product = "MIS" if t["horizon"] == "intraday" else ("NRML" if t["kind"] == "futures" else "CNC")
            if t["kind"] == "futures":   # signal prices are cash prices → protected market order on the contract
                oid1 = self.place(exchange="NFO", tradingsymbol=sym, transaction_type="BUY" if buy else "SELL",
                                  quantity=qty, product=product, order_type="MARKET", validity="DAY")
            else:
                oid1 = self.place(exchange=t["exchange"], tradingsymbol=sym, transaction_type="BUY" if buy else "SELL",
                                  quantity=qty, product=product, order_type="LIMIT", price=t["max_entry"], validity="DAY")
            rec = {"kind": t["kind"], "entry_oid": oid1, "status": "ENTRY_SENT", "t": t, "qty": qty,
                   "product": product, "opened": datetime.now().isoformat()}
        self.guard.on_open(risk_amt)
        self.trades["items"][oid1] = rec
        self._save()
        if t["kind"] == "spread":
            return {"ok": True, "order_id": oid1, "msg": f"Buy leg sent ({oid1}): BUY {qty} {t['buy_symbol']} LIMIT {t['buy_limit']}. "
                                                         f"Sell leg {t['sell_symbol']} goes out when it fills."}
        how = "MARKET (protected)" if t["kind"] == "futures" else f"LIMIT {t['max_entry']}"
        return {"ok": True, "order_id": oid1, "msg": f"Entry sent ({oid1}): {'BUY' if buy else 'SELL'} {qty} {sym} {how}. "
                                                     f"Stop & target follow on fill."}

    # ------------------------------------------------------------ order lifecycle (call every ~10 s)
    def sync(self) -> list[str]:
        msgs = []
        try:
            orders = {o["order_id"]: o for o in self.kite.orders()}
        except Exception as e:
            return [f"⚠ could not read order book: {e}"]
        k = self.kite
        for oid, r in list(self.trades["items"].items()):
            t = r["t"]
            buy = t["side"] == "LONG"
            exit_side = "SELL" if buy else "BUY"
            o = orders.get(r["entry_oid"])
            if r["status"] == "ENTRY_SENT" and o:
                if o["status"] == "COMPLETE":
                    fill = float(o.get("average_price") or t.get("max_entry") or 0)
                    if r["kind"] == "futures" and t.get("entry"):        # shift cash levels by the futures basis
                        basis = fill - t["entry"]
                        t["stop"], t["t1"] = round(t["stop"] + basis, 1), round(t["t1"] + basis, 1)
                    if r["kind"] == "spread":
                        oid2 = self.place(exchange="NFO", tradingsymbol=t["sell_symbol"], transaction_type="SELL",
                                          quantity=r["qty"], product="NRML", order_type="LIMIT", price=t["sell_limit"], validity="DAY")
                        r.update(status="OPEN", sell_oid=oid2)
                        msgs.append(f"✅ Spread buy leg filled @ {fill}. Sell leg sent ({oid2}).")
                    elif r["product"] == "MIS" or (r["kind"] == "futures" and t["horizon"] == "intraday"):
                        sl = self.place(exchange=t["exchange"], tradingsymbol=t["tradingsymbol"], transaction_type=exit_side,
                                        quantity=r["qty"], product=r["product"], order_type="SL-M",
                                        trigger_price=round(t["stop"], 1), validity="DAY")
                        tg = self.place(exchange=t["exchange"], tradingsymbol=t["tradingsymbol"], transaction_type=exit_side,
                                        quantity=r["qty"], product=r["product"], order_type="LIMIT",
                                        price=round(t["t1"], 1), validity="DAY")
                        r.update(status="OPEN", fill=fill, sl_oid=sl, tgt_oid=tg)
                        msgs.append(f"✅ {t['tradingsymbol']} filled @ {fill}. Stop {t['stop']} ({sl}) and target {t['t1']} ({tg}) placed.")
                    else:   # swing / positional → GTT OCO held by Kite
                        self._wait()
                        gid = k.place_gtt(trigger_type=k.GTT_TYPE_OCO, tradingsymbol=t["tradingsymbol"], exchange=t["exchange"],
                                          trigger_values=sorted([round(t["stop"], 1), round(t["t1"], 1)]), last_price=fill,
                                          orders=[{"transaction_type": exit_side, "quantity": r["qty"], "order_type": "LIMIT",
                                                   "product": r["product"], "price": round(p, 1)}
                                                  for p in sorted([t["stop"], t["t1"]])])
                        r.update(status="OPEN", fill=fill, gtt=gid.get("trigger_id") if isinstance(gid, dict) else gid)
                        msgs.append(f"✅ {t['tradingsymbol']} filled @ {fill}. GTT OCO stop {t['stop']} / target {t['t1']} set.")
                elif o["status"] in ("REJECTED", "CANCELLED"):
                    r["status"] = o["status"]
                    msgs.append(f"❌ Entry {o['status'].lower()} for {t.get('tradingsymbol') or t.get('buy_symbol')}: {o.get('status_message') or ''}")
            elif r["status"] == "OPEN" and r.get("sl_oid"):
                sl, tg = orders.get(r["sl_oid"]), orders.get(r["tgt_oid"])
                for done, other, label in ((sl, r["tgt_oid"], "STOP HIT"), (tg, r["sl_oid"], "TARGET HIT")):
                    if done and done["status"] == "COMPLETE":
                        try:
                            self._wait()
                            k.cancel_order(variety="regular", order_id=other)
                        except Exception:
                            pass
                        px = float(done.get("average_price") or 0)
                        pnl = (px - r["fill"]) * r["qty"] * (1 if buy else -1)
                        self.guard.on_close(abs(t["entry"] - t["stop"]) * r["qty"], pnl)
                        r.update(status=label, exit=px, pnl=round(pnl))
                        msgs.append(f"{'🎯' if label == 'TARGET HIT' else '🛑'} {label} {t['tradingsymbol']} @ {px} · P&L ₹{pnl:,.0f}")
                        break
            if r["status"] in ("OPEN", "ENTRY_SENT") and t.get("expires") and r["status"] == "ENTRY_SENT":
                if datetime.now() > datetime.fromisoformat(t["expires"]) + timedelta(minutes=10) and o and o["status"] == "OPEN":
                    self._wait()
                    k.cancel_order(variety="regular", order_id=r["entry_oid"])
                    r["status"] = "EXPIRED"
                    msgs.append(f"⌛ Entry for {t.get('tradingsymbol')} not filled in time — cancelled.")
        self._save()
        return msgs

    def square_off_intraday(self) -> list[str]:
        """15:12 — cancel open stop/targets and exit any MIS position with a protected market order."""
        msgs = []
        k = self.kite
        for oid, r in self.trades["items"].items():
            if r["status"] == "OPEN" and r.get("sl_oid") and (r.get("product") == "MIS" or r["t"].get("horizon") == "intraday"):
                for x in (r.get("sl_oid"), r.get("tgt_oid")):
                    try:
                        self._wait()
                        k.cancel_order(variety="regular", order_id=x)
                    except Exception:
                        pass
                t = r["t"]
                self.place(exchange=t["exchange"], tradingsymbol=t["tradingsymbol"],
                           transaction_type="SELL" if t["side"] == "LONG" else "BUY", quantity=r["qty"],
                           product=r["product"], order_type="MARKET", validity="DAY")
                r["status"] = "SQUARED_OFF"
                msgs.append(f"⏰ Squared off {t['tradingsymbol']} (3:12 PM rule).")
        self._save()
        return msgs

    def kill_switch(self) -> str:
        k = self.kite
        n = 0
        for o in k.orders():
            if o["status"] in ("OPEN", "TRIGGER PENDING"):
                try:
                    self._wait()
                    k.cancel_order(variety=o["variety"], order_id=o["order_id"])
                    n += 1
                except Exception:
                    pass
        m = 0
        for p in k.positions()["net"]:
            if p["product"] == "MIS" and p["quantity"] != 0:
                self.place(exchange=p["exchange"], tradingsymbol=p["tradingsymbol"],
                           transaction_type="SELL" if p["quantity"] > 0 else "BUY", quantity=abs(p["quantity"]),
                           product="MIS", order_type="MARKET", validity="DAY")
                m += 1
        return f"Kill switch: cancelled {n} open orders, squared off {m} intraday positions."

    def summary(self) -> str:
        items = self.trades["items"].values()
        pnl = sum(r.get("pnl", 0) for r in items)
        lines = [f"Today: {len(self.trades['items'])} trades · realised P&L ₹{pnl:,.0f}"]
        for r in items:
            t = r["t"]
            lines.append(f"• {t.get('tradingsymbol') or t.get('buy_symbol')} {t['side']} — {r['status']}"
                         + (f" ₹{r['pnl']:,.0f}" if "pnl" in r else ""))
        return "\n".join(lines)
