"""Telegram alerts (optional). Create a bot with @BotFather, put token + chat id in config.yaml."""
from __future__ import annotations


def telegram(cfg, text: str) -> bool:
    a = cfg.get("alerts", {})
    if not a.get("telegram_bot_token") or not a.get("telegram_chat_id"):
        return False
    import requests
    try:
        r = requests.post(f"https://api.telegram.org/bot{a['telegram_bot_token']}/sendMessage",
                          data={"chat_id": a["telegram_chat_id"], "text": text[:4000], "parse_mode": "HTML"},
                          timeout=10)
        return r.ok
    except Exception:
        return False


def summary_text(ctx: dict) -> str:
    r = ctx["regime"]
    lines = [f"<b>TradeHub {ctx['date']}</b>",
             f"Regime: {r['label']} ({r['score']:+}) | size ×{r['size_multiplier']}",
             f"Nifty {r['nifty']['close']} ({r['nifty']['chg%']:+}%) VIX {r['vix']['level']}"]
    sw = ctx.get("swing")
    if sw is not None and len(sw):
        lines.append("<b>Top swing:</b>")
        for _, x in sw.head(5).iterrows():
            lines.append(f"{x['Side']} {x['Symbol']} {x['Setup']} E{x['Entry']} SL{x['Stop']} T{x['Target']}")
    ip = (ctx.get("ipos") or {}).get("live")
    if ip is not None and len(ip):
        lines.append("<b>IPOs:</b>")
        for _, x in ip.head(4).iterrows():
            lines.append(f"{x['IPO']} ({x['Type']}) GMP {x.get('GMP%')}% · LT {x['LT']:.0f} · {x['Verdict']}")
    return "\n".join(lines)
