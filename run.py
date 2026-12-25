#!/usr/bin/env python3
"""TradeHub command line.

  python run.py daily            full scan + dashboard (after 6:30 PM)
  python run.py premarket        quick regime/news/levels refresh (skips fundamentals)
  python run.py opening          9:20 AM Open=High / Open=Low scan
  python run.py ipo              IPO research only (GMP, fundamentals, verdicts) → dashboard IPO tab
  python run.py watch            all-day live scanner (whole F&O list) → phone alerts for intraday, futures & index-option trades
  python run.py alert-test       send a test notification to your phone
  python run.py backtest         test all swing strategies on your universe
  python run.py paper            send today's top swing setups to the paper broker
  python run.py journal add ...  log a trade;  python run.py journal stats
  python run.py kite-setup       one-time check: API keys, static IP, login, funds (places NO order)
  python run.py kite-login       daily Zerodha login (opens browser, captures the token automatically)
  python run.py autotrade        live scanner + one-tap Approve/Skip on Telegram → order on Kite
  python run.py gates audit      what each pre-trade gate saved or cost you (gates log = recent decisions)
  python run.py killswitch       cancel all orders & square off intraday positions (live mode)
  python run.py demo             offline demo on synthetic data (no internet needed)
"""
from __future__ import annotations

import argparse
import sys
import webbrowser
from pathlib import Path

import yaml

ROOT = Path(__file__).parent


def _merge(a, b):
    for k, v in (b or {}).items():
        a[k] = _merge(a.get(k, {}), v) if isinstance(v, dict) and isinstance(a.get(k), dict) else v
    return a


def load_cfg(path="config.yaml"):
    """config.yaml = shared settings (safe to commit). config.local.yaml = your keys/tokens (git-ignored)."""
    with open(ROOT / path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    local = ROOT / "config.local.yaml"
    if local.exists():
        with open(local, encoding="utf-8") as f:
            cfg = _merge(cfg, yaml.safe_load(f))
    return cfg


def cmd_daily(cfg, args, fundamentals=True):
    from tradehub import alerts, pipeline, report
    ctx = pipeline.run(cfg, offline=args.offline, with_fundamentals=fundamentals)
    bt = _load_last_backtest()
    out = report.render(ctx, bt)
    print(f"\nDashboard → {out}")
    try:
        from tradehub import site
        home = site.render(ctx)
        print(f"Daily home page → {home}")
        if cfg["report"].get("home_page_first", True):
            out = home
    except Exception as e:
        print(f"  ! home page not built: {e}")
    r = ctx["regime"]
    print(f"Regime: {r['label']} ({r['score']:+}) · Nifty {r['nifty']['close']} · "
          f"{len(ctx['swing'])} swing setups · {len(ctx['intraday'])} intraday names")
    from tradehub import notify
    pushed = notify.daily_alerts(cfg, ctx)
    if pushed:
        print(f"Pushed {len(pushed)} alert(s) to your phone: " + " | ".join(pushed))
    if cfg["report"].get("open_in_browser") and not args.no_open:
        webbrowser.open(Path(out).resolve().as_uri())
    return ctx


def _load_last_backtest():
    import pickle
    p = ROOT / "data" / "last_backtest.pkl"
    if p.exists():
        try:
            return pickle.loads(p.read_bytes())
        except Exception:
            return None
    return None


def cmd_ipo(cfg, args):
    import pandas as pd
    from tradehub import ipo
    pd.set_option("display.width", 220)
    pd.set_option("display.max_columns", 30)
    pd.set_option("display.max_colwidth", 40)
    bias = "both"
    res = ipo.run(cfg, bias, offline=args.offline)
    if res.get("error"):
        print("!", res["error"])
    t = ipo.summary_table(res)
    print(t.to_string(index=False) if len(t) else "No open/upcoming IPOs found.")
    if res.get("closing_today"):
        print("\nCLOSING TODAY:", ", ".join(res["closing_today"]))
    acc = res.get("accuracy") or {}
    if acc:
        print(f"\nGMP reality check ({acc['n']} recent listings): median error {acc['median_abs_error_pp']} pts, "
              f"direction right {acc['direction_hit%']}% of the time.")
    (ROOT / "reports").mkdir(exist_ok=True)
    if len(t):
        t.to_csv(ROOT / "reports" / "ipos.csv", index=False)
        print("\nSaved reports/ipos.csv. Run `python run.py daily` (or premarket) for the full dashboard IPO tab.")


def cmd_watch(cfg, args):
    from tradehub import live
    live.run(cfg, interval=args.interval)


def cmd_alert_test(cfg, args):
    from tradehub import notify
    ok = notify.send(cfg, "TradeHub test", "If you can read this on your phone, alerts work.", 3)
    print("Sent ✔" if ok else "Not sent — set alerts.ntfy_topic or Telegram details in config.yaml")


def cmd_backtest(cfg, args):
    import pickle
    from tradehub import backtest
    from tradehub.data import DataStore
    from tradehub.indicators import enrich
    from tradehub.universe import get_universe
    store = DataStore(cfg, offline=args.offline)
    stocks = {s: enrich(d) for s, d in store.history(get_universe(cfg), days=args.days).items()}
    risk = cfg["account"]["capital"] * cfg["account"]["risk_per_trade_pct"] / 100
    results = {}
    for name in (args.strategy.split(",") if args.strategy else backtest.STRATEGIES):
        tr, st = backtest.run(stocks, name, target_r=cfg["scanners"]["swing"]["target_r"], risk_per_trade=risk)
        results[name] = (tr, st)
        print(f"{name:12s} {st}")
    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "data" / "last_backtest.pkl").write_bytes(pickle.dumps(results))
    return results


def cmd_opening(cfg, args):
    import pandas as pd
    from tradehub import scanners
    from tradehub.broker import get_broker, KiteBroker
    from tradehub.data import DataStore
    from tradehub.universe import get_universe
    syms = get_universe(cfg)
    b = get_broker(cfg)
    if isinstance(b, KiteBroker):
        q = b.quotes(syms)
    else:
        store, rows = DataStore(cfg), []
        import yfinance as yf
        df = yf.download([f"{s}.NS" for s in syms], period="2d", interval="5m", group_by="ticker", progress=False)
        daily = store.history(syms)
        for s in syms:
            try:
                d = df[f"{s}.NS"].dropna()
                d = d[d.index.date == d.index[-1].date()]
                rows.append({"Symbol": s, "Open": d["Open"].iloc[0], "High": d["High"].max(), "Low": d["Low"].min(),
                             "LTP": d["Close"].iloc[-1], "PrevClose": daily[s]["Close"].iloc[-2]})
            except Exception:
                pass
        q = pd.DataFrame(rows)
    res = scanners.opening_scan(q)
    print(res.to_string(index=False))
    res.to_csv(ROOT / "reports" / "opening_scan.csv", index=False)


def cmd_paper(cfg, args):
    from tradehub import pipeline
    from tradehub.broker import PaperBroker
    ctx = pipeline.run(cfg, offline=args.offline, with_fundamentals=False)
    b = PaperBroker(cfg)          # never the Kite broker: "paper" must not send real orders, whatever broker.mode says
    for _, s in ctx["swing"].head(args.top).iterrows():
        rec = b.place(s["Symbol"], s["Side"], s["Entry"], s["Stop"], s["Target"],
                      ctx["regime"]["size_multiplier"], intraday=False)
        print(rec)


def cmd_journal(cfg, args):
    from tradehub import journal
    if args.action == "add":
        print(journal.add(args.symbol, args.side, args.setup, args.entry, args.stop, args.exit, args.qty,
                          args.kind, args.notes or ""))
    else:
        a = journal.analytics()
        for k, v in a.items():
            print(f"{k}:\n{v}\n" if hasattr(v, "to_string") else f"{k}: {v}")


def cmd_kite_login(cfg, args):
    """Opens the Kite login page; a tiny server on 127.0.0.1 catches the redirect and saves today's token.
    Set the Redirect URL of your Kite app to  http://127.0.0.1:5000/kite/callback"""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import parse_qs, urlparse
    from tradehub.broker import KiteBroker
    b = KiteBroker(cfg)
    got = {}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            q = parse_qs(urlparse(self.path).query)
            got["token"] = (q.get("request_token") or [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<h2>TradeHub: Kite login received ✔ — you can close this tab.</h2>".encode())

        def log_message(self, *a):
            pass

    port = int(cfg["broker"].get("callback_port", 5000))
    srv = HTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    url = b.login_url()
    print("Opening Kite login… (if no browser opens, visit this URL)\n", url)
    webbrowser.open(url)
    import time
    for _ in range(300):
        if got.get("token"):
            break
        time.sleep(1)
    srv.server_close()
    tok = got.get("token") or input("Didn't catch the redirect — paste request_token from the address bar: ").strip()
    print("✔ Logged in as", b.complete_login(tok), "— token valid until ~6 AM tomorrow.")


def cmd_kite_setup(cfg, args):
    import requests
    b = cfg["broker"]
    ok = True
    print("TradeHub × Kite — setup check (no orders are placed)\n")
    try:
        import kiteconnect
        print(f"✔ kiteconnect {getattr(kiteconnect, '__version__', '')} installed")
    except ImportError:
        print("✘ kiteconnect not installed → pip install -U kiteconnect")
        return
    if not (b.get("kite_api_key") and b.get("kite_api_secret")):
        print("✘ broker.kite_api_key / kite_api_secret empty in config.yaml (developers.kite.trade → your app)")
        return
    print("✔ API key & secret present")
    try:
        ip = requests.get("https://api.ipify.org", timeout=10).text.strip()
        print(f"• This machine's public IP: {ip}")
        if b.get("static_ip") and b["static_ip"] != ip:
            print(f"✘ It does NOT match broker.static_ip ({b['static_ip']}) — Kite will reject orders from here.")
            ok = False
        elif b.get("static_ip"):
            print("✔ Matches broker.static_ip (make sure the same IP is saved in your Kite app profile)")
        else:
            print("  → Set broker.static_ip to the static IP you registered on developers.kite.trade")
    except Exception:
        print("• Couldn't read public IP (offline?)")
    a = cfg.get("alerts", {})
    print(("✔" if a.get("telegram_bot_token") and a.get("telegram_chat_id") else "✘") + " Telegram bot token + chat id (needed for Approve buttons)")
    try:
        from tradehub.execution import KiteExec
        ex = KiteExec(cfg)
        info = ex.preflight()
        print(f"✔ Logged in: {info['name']} ({info['user']}) · exchanges {', '.join(info['exchanges'] or [])}")
        print(f"✔ Equity funds available ₹{(info['equity_available'] or 0):,.0f}")
        print("✔ Market data (LTP) " + ("available — live price check before every order" if ex.ltp("NSE:NIFTY 50")
                                      else "NOT available on your plan → the pre-trade gates will block every live order (paper mode still works)"))
    except Exception as e:
        print(f"✘ Kite session: {e}\n  → run `python run.py kite-login`")
        ok = False
    print(f"\nbroker.mode = {b.get('mode')}  " + ("(REAL orders after your tap)" if b.get("mode") == "live"
                                                  else "(paper — change to live when you are ready)"))
    print("\nAll good ✔ — start with `python run.py autotrade`." if ok else "\nFix the ✘ items above, then run this again.")


def cmd_autotrade(cfg, args):
    from tradehub import live
    from tradehub.approve import ApprovalBot
    bot = ApprovalBot(cfg)
    bot.tg.send(f"🤖 TradeHub autotrade started — {'LIVE (real orders after your tap)' if bot.live else 'PAPER mode'}. "
                "Tickets arrive here with Approve / ½ size / Skip. /help for commands.")
    bot.start_background()
    live.run(cfg, interval=args.interval, bot=bot)


def cmd_gates(cfg, args):
    from tradehub import gates
    if args.action == "log":
        for d in list(gates._decisions().values())[-20:]:
            print(f"{d['ts'][:16]} {d['symbol']:12} {d['side']:5} {gates.describe(d).splitlines()[0]}")
        return
    print(f"Resolved {gates.resolve(cfg)} new outcome(s)\n")
    print(gates.audit(days=min(args.days, 365) if args.days != 1500 else 7))


def cmd_killswitch(cfg, args):
    from tradehub.execution import KiteExec
    print(KiteExec(cfg).kill_switch())


def cmd_demo(cfg, args):
    sys.path.insert(0, str(ROOT / "tests"))
    from make_demo import build_demo
    build_demo(ROOT / "data")
    args.offline = True
    cfg["report"]["open_in_browser"] = False
    cfg["_demo"] = True
    cfg["alerts"] = {"rules": cfg.get("alerts", {}).get("rules", {})}   # never push demo (synthetic) alerts to your phone
    cmd_backtest(cfg, args)
    cmd_daily(cfg, args)


def main():
    p = argparse.ArgumentParser(description="TradeHub")
    p.add_argument("command", choices=["daily", "premarket", "opening", "ipo", "watch", "alert-test", "backtest", "paper", "journal",
                                       "kite-login", "kite-setup", "autotrade", "gates", "killswitch", "demo"])
    p.add_argument("action", nargs="?", default="stats")
    p.add_argument("--offline", action="store_true", help="use cached data only")
    p.add_argument("--no-open", action="store_true")
    p.add_argument("--strategy", default="")
    p.add_argument("--days", type=int, default=1500)
    p.add_argument("--top", type=int, default=5)
    p.add_argument("--interval", type=int, default=None, help="watch: minutes between scans (default live.interval_min)")
    for a in ("symbol", "side", "setup", "kind", "notes"):
        p.add_argument(f"--{a}")
    for a in ("entry", "stop", "exit"):
        p.add_argument(f"--{a}", type=float)
    p.add_argument("--qty", type=int)
    args = p.parse_args()
    if args.kind is None:
        args.kind = "intraday"
    cfg = load_cfg()
    import os
    os.chdir(ROOT)
    {"daily": cmd_daily, "premarket": lambda c, a: cmd_daily(c, a, fundamentals=False), "opening": cmd_opening, "ipo": cmd_ipo, "watch": cmd_watch, "alert-test": cmd_alert_test,
     "backtest": cmd_backtest, "paper": cmd_paper, "journal": cmd_journal, "kite-login": cmd_kite_login,
     "kite-setup": cmd_kite_setup, "autotrade": cmd_autotrade,
     "gates": cmd_gates, "killswitch": cmd_killswitch, "demo": cmd_demo}[args.command](cfg, args)


if __name__ == "__main__":
    main()
