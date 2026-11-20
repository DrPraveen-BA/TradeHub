"""Dashboard sections: data-freshness banner, Commodities, Forex, Crypto."""
from __future__ import annotations

import html


def render_freshness(ctx) -> str:
    fr = ctx.get("freshness")
    if fr is None:
        return ""
    t = fr.table()
    if t.empty:
        return ""
    stale = t[t["Status"] == "STALE"]
    ok = fr.tradeable and stale.empty
    color = "var(--up)" if ok else ("var(--warn)" if fr.tradeable else "var(--dn)")
    if ok:
        head = ("All data is current for the " + ("LIVE session of " if fr.live else "session of ")
                + f"{fr.session:%a %d %b %Y}")
    elif fr.tradeable:
        head = "Some sources are stale — sections that depend on them are switched off"
    else:
        head = "PRICES ARE STALE — trade ideas withheld. Re-run when fresh data is available."
    pills = "".join(
        f"<span class='pill {'LONG' if r['Status'] == 'OK' else 'SHORT'}' title='required {r['Required']}'>"
        f"{html.escape(r['Source'])}: {r['As of']}</span> " for _, r in t.iterrows())
    return (f'<div class="card" style="border-color:{color}"><b style="color:{color}">● {html.escape(head)}</b>'
            f'<div style="margin-top:6px;line-height:2">{pills}</div></div>')


def news_list(items: dict, limit=3) -> str:
    out = []
    for name, its in (items or {}).items():
        if not its:
            continue
        li = "".join(
            f"<li><span class='{'up' if i['sentiment'] > 0.15 else 'dn' if i['sentiment'] < -0.15 else 'mute'}'>●</span> "
            f"<a href='{html.escape(i['link'])}' target='_blank'>{html.escape(i['title'])}</a> "
            f"<span class='note'>{html.escape(i.get('source', ''))}</span></li>" for i in its[:limit])
        out.append(f"<div><b>{html.escape(name)}</b><ul>{li}</ul></div>")
    return "<div class='grid'>" + "".join(out) + "</div>" if out else "<p class='mute'>No news in the last 48 h.</p>"


def render_commodities(m, table) -> str:
    if not m or m.get("error"):
        return f'<div class="card mute">{html.escape((m or {}).get("error", "Commodities module disabled."))}</div>'
    t = m["table"]
    if t is None or t.empty:
        return '<div class="card mute">No commodity data.</div>'
    up = ", ".join(t[t["Score"] >= 20]["Commodity"].tolist()[:4]) or "None"
    dn = ", ".join(t[t["Score"] <= -20]["Commodity"].tolist()[:4]) or "None"
    usdinr = round(m["usdinr"], 2) if m.get("usdinr") else "—"
    cards = (
        '<div class="grid">'
        f'<div class="card"><h3>Strongest demand / uptrend</h3><div class="big" style="font-size:20px">{html.escape(up)}</div></div>'
        f'<div class="card"><h3>Weakest / downtrend</h3><div class="big" style="font-size:20px">{html.escape(dn)}</div></div>'
        f'<div class="card"><h3>Macro drivers</h3><div>US dollar index 1M <b>{m.get("dxy_1m%")}%</b> · US 10Y '
        f'<b>{m.get("us10y")}%</b> · USD/INR <b>{usdinr}</b></div>'
        '<div class="note">A weaker dollar and falling real yields support gold and silver; a weaker rupee lifts MCX prices.</div></div>'
        '</div>')
    note = ('<p class="note">Score = 55% swing technicals (12 strategies) + 15% long-term trend + CFTC "smart money" positioning '
            '(managed-money net long as % of open interest, its 1-year percentile and 4-week change; above the 90th percentile '
            'is crowded, a contrarian warning) + 48-hour news sentiment + dollar trend (metals). INR parity = international price '
            '× USD/INR, excluding import duty and premium, so MCX prices differ. Trade MCX contracts through a SEBI-registered '
            'commodity broker.</p>')
    return (cards + f'<div class="card"><h3>All commodities — score, verdict and why</h3>{table(t, "comm", 30, True)}{note}</div>'
            f'<div class="card"><h3>Latest news driving demand (last 48 h)</h3>{news_list(m.get("news"))}</div>')


def render_forex(m, table) -> str:
    legal = ('<div class="card" style="border-color:var(--warn)"><b class="warn">Legal note for Indian residents</b>'
             '<p class="note">Forex is legal only as exchange-traded currency futures/options on NSE, BSE or MSE through a '
             'SEBI-registered broker: USD/INR, EUR/INR, GBP/INR, JPY/INR and the crosses EUR/USD, GBP/USD, USD/JPY. '
             'Offshore or "spot forex" apps, and sending money abroad for margin, are illegal under FEMA. Check the RBI '
             'Alert List before using any platform.</p></div>')
    if not m or m.get("error"):
        return legal + f'<div class="card mute">{html.escape((m or {}).get("error", "Forex module disabled."))}</div>'
    t = m["table"]
    if t is None or t.empty:
        return legal + '<div class="card mute">No forex data.</div>'
    note = ('<p class="note">Score = technicals (12 strategies) + 48-hour news + drivers (for USD/INR: crude oil and the '
            'dollar index). Risk/lot uses the swing stop and the NSE lot size, converted to ₹. INR pairs move little because '
            'the RBI smooths volatility, so size by risk, not by margin.</p>')
    return (legal + f'<div class="card"><h3>Permitted currency pairs — score, verdict and sizing</h3>{table(t, "fx", 20)}{note}</div>'
            f'<div class="card"><h3>Central-bank and currency news (last 48 h)</h3>{news_list(m.get("news"))}</div>')


def render_crypto(m, table) -> str:
    if not m or m.get("error"):
        return f'<div class="card mute">{html.escape((m or {}).get("error", "Crypto module disabled."))}</div>'
    fng = m.get("fng")
    fcol = "var(--dn)" if fng and fng[0] < 30 else "var(--up)" if fng and fng[0] > 60 else "var(--warn)"
    chg = m.get("mcap_chg24") or 0
    week = ", ".join(map(str, m.get("fng_week", [])))
    h = ['<div class="grid">'
         f'<div class="card"><h3>Total crypto market cap</h3><div class="big">${m.get("total_mcap_t")}T</div>'
         f'<div class="{"up" if chg > 0 else "dn"}">{chg}% 24h</div></div>'
         f'<div class="card"><h3>Bitcoin dominance</h3><div class="big">{m.get("btc_dom")}%</div>'
         '<div class="note">Rising dominance means money is hiding in BTC (an altcoin season is unlikely).</div></div>'
         f'<div class="card"><h3>Fear &amp; Greed</h3><div class="big" style="color:{fcol}">{fng[0] if fng else "—"} · '
         f'{html.escape(fng[1]) if fng else ""}</div><div class="note">Last 8 days: {week}. Extreme fear has historically '
         'been a better entry point than extreme greed.</div></div></div>']
    sections = (
        ("leaders", "Performing well", "Strong momentum vs BTC, positive trend, healthy liquidity and no red flags."),
        ("emerging", "Emerging with potential (rank 100–500)",
         "Smaller coins with real usage (fees/TVL where available), liquidity above $5M a day, and no dilution or float red flags. Higher risk: size small."),
        ("new", "Newly listed (under about 6 months of history)",
         "New listings are volatile and often face token unlocks; wait for a base and check the unlock schedule."),
        ("trending", "Trending on CoinGecko now", "Attention, not quality: use as a watchlist, not a buy list."),
        ("weak", "Weak / avoid", "Falling vs BTC, broken trend, thin volume or dilution risk."),
    )
    for key, title, note in sections:
        h.append(f'<div class="card"><h3>{title}</h3>{table(m.get(key), "cr_" + key, 20, key == "leaders")}'
                 f'<p class="note">{note}</p></div>')
    h.append(f'<div class="card"><h3>Top coins — technical verdicts (12 strategies)</h3>{table(m.get("technical"), "cr_tech", 25)}</div>')
    h.append(f'<div class="card"><h3>Full universe</h3>{table(m.get("all"), "cr_all", 250, True)}'
             '<p class="note">Score (100) = momentum vs BTC 25 · trend 20 · liquidity 15 · fundamentals 25 (protocol fees → '
             'price-to-fees, TVL trend; neutral when not applicable) · tokenomics 15 (float, FDV/market cap). Data: CoinGecko, '
             'DefiLlama, alternative.me. India: 30% tax on gains + 1% TDS, losses cannot be set off; use FIU-registered '
             'exchanges.</p></div>')
    return "".join(h)
