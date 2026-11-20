"""Mobile notifications + alert rules.

Two channels (use either or both):
  • ntfy (easiest): install the free "ntfy" app (Android/iOS), subscribe to a topic name only you know
    (e.g. tradehub-praveen-7x9k2), put it in config.yaml → alerts.ntfy_topic. No account needed.
  • Telegram: create a bot with @BotFather, put bot token + your chat id in config.yaml.

Alerts are de-duplicated per day (data/alerts_sent.json), so the same idea never pings you twice.
Priorities: 5 = urgent (trigger hit / IPO closing today), 4 = high-conviction idea, 3 = info.
Test with:  python run.py alert-test
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

STATE = Path("data/alerts_sent.json")


def _state():
    try:
        s = json.loads(STATE.read_text())
    except Exception:
        s = {}
    today = datetime.now().strftime("%Y-%m-%d")
    if s.get("date") != today:
        s = {"date": today, "keys": []}
    return s


def send(cfg: dict, title: str, body: str, priority: int = 4, key: str | None = None, tags: str = "chart_with_upwards_trend",
         actions: list[tuple[str, str]] | None = None, channels=("ntfy", "telegram")) -> bool:
    """actions: up to 3 (label, url) buttons shown on the phone notification (ntfy)."""
    s = _state()
    if key and key in s["keys"]:
        return False
    a = cfg.get("alerts", {})
    sent = False
    import requests
    if a.get("ntfy_topic") and "ntfy" in channels:
        try:
            r = requests.post(f"{a.get('ntfy_server', 'https://ntfy.sh').rstrip('/')}/{a['ntfy_topic']}",
                              data=body.encode("utf-8"),
                              headers={"Title": title.encode("ascii", "ignore").decode() or "TradeHub",
                                       "Priority": str(priority), "Tags": tags,
                                       **({"Actions": "; ".join(f"view, {l}, {u}" for l, u in actions[:3])} if actions else {})},
                              timeout=10)
            sent |= r.ok
        except Exception as e:
            print(f"  ! ntfy failed: {e}")
    if a.get("telegram_bot_token") and a.get("telegram_chat_id") and "telegram" in channels:
        try:
            r = requests.post(f"https://api.telegram.org/bot{a['telegram_bot_token']}/sendMessage",
                              data={"chat_id": a["telegram_chat_id"], "text": f"{title}\n{body}"[:4000]}, timeout=10)
            sent |= r.ok
        except Exception as e:
            print(f"  ! telegram failed: {e}")
    if sent and key:
        s["keys"].append(key)
        STATE.parent.mkdir(exist_ok=True)
        STATE.write_text(json.dumps(s))
    if not sent and not (a.get("ntfy_topic") or a.get("telegram_bot_token")):
        print(f"  [alert – no channel configured] {title}: {body}")
    return sent


def daily_alerts(cfg: dict, ctx: dict) -> list[str]:
    """Push only high-conviction items from the daily/premarket run."""
    r = cfg.get("alerts", {}).get("rules", {})
    out = []
    fr = ctx.get("freshness")
    if fr is not None and not fr.tradeable:
        send(cfg, "TradeHub: data is STALE — no trade alerts",
             "Prices did not update to the latest session, so trade ideas were withheld. Re-run when data is available.",
             3, key="stale")
        return ["stale-data warning"]
    reg = ctx["regime"]
    sw_min, fut_min, conf_min = r.get("swing_min_score", 75), r.get("futures_min_score", 75), r.get("min_confidence", 55)
    best = ctx.get("best") or {}
    for x in best.get("swing", [])[:5]:
        if abs(x["Score"]) >= sw_min and x["Confidence"] >= conf_min:
            t = f"SWING {x['Action']}: {x['Symbol']}"
            b = (f"Score {x['Score']}, confidence {x['Confidence']}%. Entry {x['Entry']} SL {x['Stop']} "
                 f"T1 {x['T1']}. Regime {reg['label']}.")
            if send(cfg, t, b, 4, key=f"swing:{x['Symbol']}"):
                out.append(t)
    fut = ctx.get("futures")
    if fut is not None and len(fut):
        for _, x in fut[fut["Score"] >= fut_min].head(3).iterrows():
            t = f"FUTURES {x['Side']}: {x['Symbol']}"
            b = (f"{x['OI signal']} (OI {x['OI%']:+}%), swing score {x['Swing score']}. Fut {x['Fut price']} SL {x['Stop']} "
                 f"T1 {x['T1']}." + (f" Lots at your risk: {x['Lots @ your risk']}. Est. margin ₹{x['Est. margin ₹']:,}." if x['Lot'] else ""))
            if send(cfg, t, b, 4, key=f"fut:{x['Symbol']}"):
                out.append(t)
    for x in best.get("intraday", [])[:3]:
        if abs(x["Score"]) >= r.get("intraday_min_score", 70) and x["Confidence"] >= conf_min:
            t = f"INTRADAY watch: {x['Symbol']} ({'long' if x['Score'] > 0 else 'short'})"
            b = f"{x['Rule']}. Trigger {x['Entry']}, SL {x['Stop']}, T1 {x['T1']}. TradeHub will ping again if it triggers (run.py watch)."
            if send(cfg, t, b, 3, key=f"intra:{x['Symbol']}"):
                out.append(t)
    for idx, ideas in (ctx.get("fno", {}).get("strategies") or {}).items():
        if reg["bias"] != "both" and abs(reg["score"]) >= r.get("options_min_regime", 40) and ideas:
            t = f"OPTIONS idea {idx}: {ideas[0]['name']}"
            if send(cfg, t, f"{ideas[0]['legs']}. {ideas[0]['why']}", 3, key=f"opt:{idx}"):
                out.append(t)
    ip = (ctx.get("ipos") or {}).get("live")
    if ip is not None and len(ip):
        for _, x in ip.iterrows():
            good = str(x["Verdict"]).startswith(("APPLY", "LONG-TERM", "LISTING GAIN"))
            closing = x["IPO"] in (ctx["ipos"].get("closing_today") or [])
            if good and ("open" in str(x["Status"]).lower()):
                t = f"IPO {'CLOSES TODAY' if closing else 'open'}: {x['IPO']}"
                b = f"{x['Verdict']}. LT {x['LT']:.0f}/100, listing {x['List']:.0f}/100, GMP {x['GMP%']}%."
                if send(cfg, t, b, 5 if closing else 4, key=f"ipo:{x['IPO']}:{'close' if closing else 'open'}"):
                    out.append(t)
    for p in ctx.get("portfolio_alerts", []):
        if send(cfg, p["title"], p["body"], 5, key=p["key"]):
            out.append(p["title"])
    return out
