"""Smart-money tab for the full dashboard."""
import html

import pandas as pd


def render(sm: dict, table) -> str:
    if not sm or sm.get("error"):
        return f"<div class='card'><p class='mute'>{html.escape((sm or {}).get('error', 'Smart-money data not available in this run.'))}</p></div>"
    parts = []
    if sm.get("verdict"):
        parts.append(f"<div class='card'><h3>Today's read</h3><p>{html.escape(sm['verdict'])}</p>"
                     f"<p class='note'>Positions as of {sm.get('positioning_as_of', '—')}; delivery data as of {sm.get('delivery_as_of', '—')} "
                     f"({sm.get('delivery_universe', 0)} liquid stocks scanned).</p></div>")
    pt = pd.DataFrame(sm.get("participants_today") or [])
    if len(pt):
        pt = pt.rename(columns={"who": "Who", "idxfut_long": "Idx fut long", "idxfut_short": "Idx fut short", "idxfut_net": "Idx fut net",
                                "idxfut_long_pct": "Long %", "stkfut_net": "Stock fut net", "idxopt_net": "Idx options net (bullish +)"})
        parts.append(f"<div class='card'><h3>Participant-wise open interest (contracts)</h3>{table(pt.drop(columns=['date'], errors='ignore'), 'sm_parts')}</div>")
    fl = pd.DataFrame(sm.get("fii_long_pct") or [])
    if len(fl):
        fl = fl.rename(columns={"date": "Date", "idxfut_long_pct": "FII long %", "idxfut_net": "FII idx fut net", "idxopt_net": "FII idx options net"})
        parts.append(f"<div class='card'><h3>FII index-futures positioning, last {len(fl)} sessions</h3>{table(fl.iloc[::-1], 'sm_fii')}</div>")
    cols = ["Symbol", "Sector", "Close", "1D%", "Delivery ×avg", "Delivery %", "Close in range", "Accum days (5)", "Distrib days (5)",
            "Flow today ₹cr", "Flow 5d ₹cr", "Score", "Chart", "Both agree"]
    acc = pd.DataFrame(sm.get("accum") or [])
    parts.append("<div class='card'><h3>Institutions accumulating (delivery footprints)</h3>"
                 + (table(acc[[c for c in cols if c in acc]], "sm_acc", filt=True) if len(acc) else "<p class='mute'>None today.</p>") + "</div>")
    dis = pd.DataFrame(sm.get("distrib") or [])
    parts.append("<div class='card'><h3>Being distributed</h3>"
                 + (table(dis[[c for c in cols if c in dis]], "sm_dis") if len(dis) else "<p class='mute'>None today.</p>") + "</div>")
    sf = pd.DataFrame(sm.get("sector_flow") or [])
    if len(sf):
        parts.append(f"<div class='card'><h3>Sector money flow (delivery-weighted, ₹ cr)</h3>{table(sf, 'sm_sec')}</div>")
    d = sm.get("deals") or {}
    if d.get("by_stock"):
        parts.append(f"<div class='card'><h3>Net bulk/block deal value by stock (FII and DII, ~20 sessions)</h3>{table(pd.DataFrame(d['by_stock']), 'sm_dstk')}</div>")
    if d.get("rows"):
        parts.append(f"<div class='card'><h3>Named big trades</h3>{table(pd.DataFrame(d['rows']), 'sm_deals', filt=True)}</div>")
    parts.append("<p class='note'>NSE doesn't publish daily stock-wise FII/DII buying. These are the strongest daily public signals: "
                 "participant-wise open interest, bulk and block deals (prop/HFT firms filtered out) and delivery data. Research, not certainty.</p>")
    return "".join(parts)
