"""Renders the whole research run into ONE self-contained HTML dashboard (no internet needed to view)."""
from __future__ import annotations

import html
import json
from pathlib import Path

import pandas as pd

from . import journal as jr
from .risk import position_size
from . import ipo as ipomod
from .charts_js import CHART_CSS, CHART_HTML, CHART_JS
from . import report_markets as rm

CSS = """
:root{--bg:#0f1218;--panel:#171b23;--line:#262c38;--ink:#e6e9ef;--mute:#8a93a6;--up:#22c55e;--dn:#ef4444;
--acc:#60a5fa;--warn:#f59e0b}
@media (prefers-color-scheme: light){:root{--bg:#f6f7f9;--panel:#fff;--line:#e3e6eb;--ink:#151922;--mute:#5d6678}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
header{padding:18px 24px;border-bottom:1px solid var(--line);display:flex;flex-wrap:wrap;gap:16px;align-items:baseline}
header h1{font-size:20px;margin:0}header .sub{color:var(--mute)}
nav{display:flex;flex-wrap:wrap;gap:4px;padding:10px 24px;border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--bg);z-index:5}
nav button{background:none;border:1px solid transparent;color:var(--mute);padding:6px 12px;border-radius:8px;cursor:pointer;font:inherit}
nav button.on{color:var(--ink);border-color:var(--line);background:var(--panel)}
main{padding:20px 24px;max-width:1500px}section{display:none}section.on{display:block}
.grid{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(260px,1fr))}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin-bottom:14px}
.card h3{margin:0 0 8px;font-size:13px;text-transform:uppercase;letter-spacing:.04em;color:var(--mute)}
.big{font-size:28px;font-weight:650}.up{color:var(--up)}.dn{color:var(--dn)}.warn{color:var(--warn)}.mute{color:var(--mute)}
table{border-collapse:collapse;width:100%;font-size:13px}th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th{color:var(--mute);font-weight:500;position:sticky;top:0;background:var(--panel);cursor:pointer}td:first-child,th:first-child{text-align:left}
td.txt{text-align:left;white-space:normal;max-width:420px;min-width:200px}.scroll{overflow:auto;max-height:620px}
.pill{display:inline-block;padding:2px 8px;border-radius:99px;font-size:12px;border:1px solid var(--line)}
.pill.LONG,.pill.BULL{background:rgba(34,197,94,.12);color:var(--up)}.pill.SHORT,.pill.BEAR{background:rgba(239,68,68,.12);color:var(--dn)}
ul{margin:6px 0;padding-left:18px}li{margin:3px 0}a{color:var(--acc)}
.bar{height:8px;border-radius:4px;background:var(--line);overflow:hidden}.bar>i{display:block;height:100%}
.note{font-size:12px;color:var(--mute)}input.f{background:var(--panel);border:1px solid var(--line);color:var(--ink);padding:6px 10px;border-radius:8px;margin-bottom:8px;width:260px}
"""

JS = """
function tab(id){document.querySelectorAll('section').forEach(s=>s.classList.toggle('on',s.id===id));
document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('on',b.dataset.t===id));try{if(location.protocol!=='about:'&&!/srcdoc/.test(location.href))history.replaceState(null,'','#'+id)}catch(e){}
try{window.scrollTo(0,0)}catch(e){}}
try{window.addEventListener('hashchange',()=>{const h=location.hash.slice(1);if(h)tab(h)})}catch(e){}
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>tab(b.dataset.t));
let _h='';try{_h=location.hash.slice(1)}catch(e){}
tab(document.getElementById(_h)?_h:'overview');
document.querySelectorAll('th').forEach(th=>th.onclick=()=>{const t=th.closest('table'),i=[...th.parentNode.children].indexOf(th),
asc=th.dataset.a!=='1';th.dataset.a=asc?'1':'0';const rows=[...t.tBodies[0].rows];rows.sort((a,b)=>{let x=a.cells[i].innerText,y=b.cells[i].innerText;
let nx=parseFloat(x.replace(/[,%₹]/g,'')),ny=parseFloat(y.replace(/[,%₹]/g,''));if(!isNaN(nx)&&!isNaN(ny))return asc?nx-ny:ny-nx;return asc?x.localeCompare(y):y.localeCompare(x)});
rows.forEach(r=>t.tBodies[0].appendChild(r))});
document.querySelectorAll('input.f').forEach(inp=>inp.oninput=()=>{const q=inp.value.toLowerCase(),t=document.getElementById(inp.dataset.t);
[...t.tBodies[0].rows].forEach(r=>r.style.display=r.innerText.toLowerCase().includes(q)?'':'none')});
"""


def _fmt(v):
    if isinstance(v, float):
        if pd.isna(v):
            return "—"
        return f"{v:,.2f}" if abs(v) < 1e5 else f"{v:,.0f}"
    if isinstance(v, (int,)) and not isinstance(v, bool):
        return f"{v:,}"
    return html.escape(str(v)) if v is not None else "—"


PRICE4 = {"Rate", "Entry", "Stop", "Target", "T1", "T2", "Price $"}
SIGNED = {"24h%", "7d%", "30d%", "1y%", "vs BTC 30d", "From ATH%", "1Y%", "Swing", "Long", "News", "4w change", "P&L ₹", "P&L %", "Swing score", "Basis%", "GMP%", "Actual%", "Implied%", "Error", "Rev CAGR%", "1D%", "1W%", "1M%", "3M%", "Price%", "OI%", "Score", "chg%", "Mom6M%", "From52wHi%", "News", "R", "PnL"}
TEXTCOLS = {"Usage", "Coin", "Commodity", "Pair", "Legal in India", "Top reasons", "Rule", "Note", "Action", "Engine view", "Why", "Tags", "Plan", "RedFlags", "Setup", "Notes", "Sector", "Red flags", "Verdict", "IPO"}


def table(df: pd.DataFrame, tid: str, limit: int = 200, filt: bool = False) -> str:
    if df is None or len(df) == 0:
        return '<p class="mute">No rows today.</p>'
    df = df.head(limit)
    h = [f'<input class="f" data-t="{tid}" placeholder="Filter…">' if filt else "",
         f'<div class="scroll"><table id="{tid}"><thead><tr>']
    h += [f"<th>{html.escape(str(c))}</th>" for c in df.columns]
    h.append("</tr></thead><tbody>")
    for _, r in df.iterrows():
        h.append("<tr>")
        for c in df.columns:
            v = r[c]
            cls = ""
            if c in SIGNED and isinstance(v, (int, float)) and not pd.isna(v):
                cls = "up" if v > 0 else "dn" if v < 0 else ""
            if c in ("Action", "Engine view", "Swing action", "Long action", "View"):
                sv = str(v)
                k = "LONG" if any(w in sv for w in ("BUY", "ACCUMULATE", "PERFORMING")) else "SHORT" if any(w in sv for w in ("SELL", "SHORT", "REDUCE", "EXIT", "AVOID", "WEAK")) else ""
                h.append(f'<td class="txt"><span class="pill {k}">{html.escape(sv)}</span></td>')
                continue
            if c == "Verdict":
                sv = str(v)
                k = "LONG" if sv.startswith(("APPLY", "LONG-TERM")) else "SHORT" if sv.startswith("AVOID") else ""
                h.append(f'<td class="txt"><span class="pill {k}">{html.escape(sv)}</span></td>')
                continue
            if c in ("Side", "View", "Signal", "Quadrant"):
                s = str(v)
                k = "LONG" if any(x in s for x in ("LONG", "BULL", "LEADING", "IMPROVING", "COVERING")) and "UNWIND" not in s else \
                    "SHORT" if any(x in s for x in ("SHORT", "BEAR", "LAGGING", "WEAKENING", "UNWIND")) else ""
                v = f'<span class="pill {k}">{html.escape(s)}</span>'
                h.append(f"<td>{v}</td>")
                continue
            tcls = " txt" if c in TEXTCOLS else ""
            if c in PRICE4 and isinstance(v, float) and not pd.isna(v) and abs(v) < 10:
                h.append(f'<td class="{cls}{tcls}">{v:,.4f}</td>')
                continue
            h.append(f'<td class="{cls}{tcls}">{_fmt(v)}</td>')
        h.append("</tr>")
    h.append("</tbody></table></div>")
    return "".join(h)


def _price_svg(df: pd.DataFrame, w=760, h=240) -> str:
    d = df.tail(150)
    cols = [("Close", "var(--ink)", 1.6), ("EMA20", "#60a5fa", 1), ("EMA50", "#f59e0b", 1), ("EMA200", "#a78bfa", 1)]
    lo = min(d[c].min() for c, _, _ in cols)
    hi = max(d[c].max() for c, _, _ in cols)
    pad = 28
    def xy(i, v):
        return pad + i * (w - pad - 8) / (len(d) - 1), 8 + (hi - v) * (h - 30) / (hi - lo or 1)
    paths = []
    for c, col, sw in cols:
        pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in (xy(i, v) for i, v in enumerate(d[c])))
        paths.append(f'<polyline fill="none" stroke="{col}" stroke-width="{sw}" points="{pts}"/>')
    labels = "".join(f'<text x="2" y="{xy(0, v)[1]:.0f}" fill="var(--mute)" font-size="10">{v:,.0f}</text>'
                     for v in (hi, (hi + lo) / 2, lo))
    legend = " ".join(f'<tspan fill="{c2}">■ {c}</tspan>' for c, c2, _ in cols)
    return (f'<svg viewBox="0 0 {w} {h}" width="100%" style="max-height:340px">{labels}{"".join(paths)}'
            f'<text x="{pad}" y="{h-4}" font-size="11" fill="var(--mute)">{legend} · '
            f'{d.index[0]:%d %b} → {d.index[-1]:%d %b %Y}</text></svg>')


def _rrg_svg(sec: pd.DataFrame, w=520, h=420) -> str:
    if sec is None or sec.empty:
        return ""
    xs, ys = sec["RS-Ratio"], sec["RS-Mom"]
    span = max(3.0, (xs - 100).abs().max() + 0.5, (ys - 100).abs().max() + 0.5)
    def p(x, y):
        return w / 2 + (x - 100) / span * (w / 2 - 20), h / 2 - (y - 100) / span * (h / 2 - 20)
    out = [f'<svg viewBox="0 0 {w} {h}" width="100%" style="max-width:{w}px">',
           f'<rect x="{w/2}" y="0" width="{w/2}" height="{h/2}" fill="rgba(34,197,94,.07)"/>',
           f'<rect x="0" y="{h/2}" width="{w/2}" height="{h/2}" fill="rgba(239,68,68,.07)"/>',
           f'<line x1="{w/2}" y1="0" x2="{w/2}" y2="{h}" stroke="var(--line)"/><line x1="0" y1="{h/2}" x2="{w}" y2="{h/2}" stroke="var(--line)"/>',
           f'<text x="{w-70}" y="16" font-size="11" fill="var(--up)">LEADING</text><text x="6" y="16" font-size="11" fill="var(--acc)">IMPROVING</text>',
           f'<text x="6" y="{h-6}" font-size="11" fill="var(--dn)">LAGGING</text><text x="{w-84}" y="{h-6}" font-size="11" fill="var(--warn)">WEAKENING</text>']
    for _, r in sec.iterrows():
        x, y = p(r["RS-Ratio"], r["RS-Mom"])
        col = {"LEADING": "var(--up)", "IMPROVING": "var(--acc)", "WEAKENING": "var(--warn)", "LAGGING": "var(--dn)"}[r["Quadrant"]]
        out.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="6" fill="{col}"/><text x="{x+8:.0f}" y="{y+4:.0f}" font-size="11" fill="var(--ink)">{html.escape(r["Sector"])}</text>')
    out.append("</svg>")
    return "".join(out)


def _oi_svg(chain: pd.DataFrame, spot: float, w=760, h=220) -> str:
    c = chain[(chain["Strike"] > spot * 0.95) & (chain["Strike"] < spot * 1.05)]
    if c.empty:
        return ""
    m = max(c["CE_OI"].max(), c["PE_OI"].max()) or 1
    bw = (w - 40) / len(c)
    out = [f'<svg viewBox="0 0 {w} {h}" width="100%" style="max-height:300px">']
    for i, (_, r) in enumerate(c.iterrows()):
        x = 20 + i * bw
        ce = (h - 40) * r["CE_OI"] / m
        pe = (h - 40) * r["PE_OI"] / m
        out.append(f'<rect x="{x:.1f}" y="{h-25-ce:.1f}" width="{bw*0.42:.1f}" height="{ce:.1f}" fill="var(--dn)" opacity=".75"/>')
        out.append(f'<rect x="{x+bw*0.45:.1f}" y="{h-25-pe:.1f}" width="{bw*0.42:.1f}" height="{pe:.1f}" fill="var(--up)" opacity=".75"/>')
        if i % max(1, len(c) // 10) == 0:
            out.append(f'<text x="{x:.0f}" y="{h-8}" font-size="10" fill="var(--mute)">{r["Strike"]:.0f}</text>')
    sx = 20 + (spot - c["Strike"].min()) / max(c["Strike"].max() - c["Strike"].min(), 1) * (w - 40)
    out.append(f'<line x1="{sx:.0f}" y1="0" x2="{sx:.0f}" y2="{h-25}" stroke="var(--acc)" stroke-dasharray="4"/>')
    out.append(f'<text x="{sx+4:.0f}" y="12" font-size="11" fill="var(--acc)">spot {spot:,.0f}</text>'
               f'<text x="{w-170}" y="12" font-size="11"><tspan fill="var(--dn)">■ Call OI</tspan> <tspan fill="var(--up)">■ Put OI</tspan></text></svg>')
    return "".join(out)


def _bar(label, v, mx):
    pct = 0 if not mx else max(0, min(100, 100 * v / mx))
    col = "var(--up)" if pct >= 66 else "var(--warn)" if pct >= 40 else "var(--dn)"
    return (f'<div style="margin:3px 0"><span class="mute">{html.escape(label)}</span> <b>{v:.0f}</b>/{mx}'
            f'<div class="bar"><i style="width:{pct:.0f}%;background:{col}"></i></div></div>')


LT_MAX = {"Growth": 20, "Returns": 20, "Balance sheet": 15, "Valuation": 20, "Business quality": 15, "Governance": 10}


def render_ipos(res: dict) -> str:
    if not res:
        return '<div class="card mute">IPO module disabled.</div>'
    if res.get("error") and (res.get("live") is None or res["live"].empty):
        return f'<div class="card mute">{html.escape(res["error"])}</div>'
    df = res["live"]
    if df is None or df.empty:
        return '<div class="card mute">No open or upcoming IPOs right now.</div>'
    opens = df[df["Status"].str.contains("open", case=False, na=False)]
    best_lt = df[df["Verdict"].str.startswith(("APPLY", "LONG-TERM"))]
    best_ls = df.sort_values("List", ascending=False)
    h = ['<div class="grid">',
         f'<div class="card"><h3>Open now</h3><div class="big">{len(opens)}</div><div class="note">{len(df)} open/upcoming/just-closed tracked</div></div>',
         f'<div class="card"><h3>Closing today</h3><div class="big">{len(res.get("closing_today") or [])}</div>'
         f'<div class="note">{html.escape(", ".join(res.get("closing_today") or []) or "none")}</div></div>',
         f'<div class="card"><h3>Best long-term candidate</h3><div class="big" style="font-size:20px">'
         f'{html.escape(best_lt.iloc[0]["IPO"]) if len(best_lt) else "None qualifies"}</div>'
         f'<div class="note">{"LT score " + format(best_lt.iloc[0]["LT"], ".0f") if len(best_lt) else "No IPO passes the long-term bar today"}</div></div>',
         f'<div class="card"><h3>Best listing-gain setup</h3><div class="big" style="font-size:20px">{html.escape(best_ls.iloc[0]["IPO"])}</div>'
         f'<div class="note">Listing score {best_ls.iloc[0]["List"]:.0f} · GMP {best_ls.iloc[0]["GMP%"] if best_ls.iloc[0]["GMP%"] is not None else "—"}%</div></div>',
         '</div>']
    h.append(f'<div class="card"><h3>All IPOs — scores and verdicts</h3>{table(ipomod.summary_table(res), "ipo_all", 60, True)}'
             '<p class="note">LT score = durable business (growth, returns, balance sheet, valuation, quality, governance). '
             'Listing score = grey-market premium, subscription, trend and market mood. A red flag blocks the long-term verdict. '
             'Allot% ≈ chance of one retail lot (1 ÷ retail subscription).</p></div>')
    for name, d in res["details"].items():
        if "closed" in str(d.get("Status", "")).lower() and name not in (res.get("closing_today") or []):
            pass
        fin = d.get("fin") or {}
        fin_html = ""
        if fin.get("periods"):
            rows = [{"Item": k.title(), **{p: (round(v, 1) if v is not None else None) for p, v in zip(fin["periods"], fin.get(k) or [])}}
                    for k in ("revenue", "pat", "networth", "borrowing") if fin.get(k)]
            fin_html = table(pd.DataFrame(rows), "fin_" + ipomod._norm(name)) + '<p class="note">₹ crore (converted from the source unit).</p>'
        kp = [("ROE %", d.get("ROE") or d.get("RoNW")), ("ROCE %", d.get("ROCE")), ("D/E", d.get("DE")),
              ("P/E post", d.get("PE_post") or d.get("PE_pre")), ("PEG", d.get("PEG")), ("PAT margin %", d.get("PAT_margin")),
              ("Revenue CAGR %", None if d.get("RevCAGR") is None else round(d["RevCAGR"], 1)),
              ("PAT CAGR %", None if d.get("PATCAGR") is None else round(d["PATCAGR"], 1)),
              ("Fresh issue %", d.get("Fresh%")), ("Promoter post %", d.get("PromoterPost")),
              ("Issue size ₹ cr", d.get("size_cr")), ("Min amount ₹", d.get("MinAmount"))]
        kp_html = "".join(f"<div><span class='mute'>{k}</span> <b>{_fmt(v) if v is not None else '—'}</b></div>" for k, v in kp)
        sub = d.get("sub") or {}
        sub_html = " · ".join(f"{k} <b>{v:g}x</b>" for k, v in sub.items()) or "not yet available"
        lt_bars = "".join(_bar(k, v, LT_MAX[k]) for k, v in d["LTsub"].items())
        ls_html = " · ".join(f"{k} {v:+.0f}" for k, v in d["Listsub"].items())
        flags = "".join(f"<li class='dn'>{html.escape(f)}</li>" for f in d["Flags"]) or "<li class='mute'>None detected (still read the RHP risk factors)</li>"
        ev = (f"Expected listing profit per retail application ≈ ₹{d['EV₹']:,} (allotment chance × lot × GMP%)."
              if d.get("EV₹") is not None else "")
        h.append(f"""<div class="card"><h3>{html.escape(name)} · {html.escape(str(d.get('Type','')))} · {html.escape(str(d.get('Status','')))}</h3>
        <div class="grid"><div><div class="big" style="font-size:22px">{html.escape(d['Verdict'])}</div>
          <div>Long-term <b>{d['LT']:.0f}</b>/100 · Listing <b>{d['List']:.0f}</b>/100 · data coverage {d['Data%']}%</div>
          <div class="note">GMP ₹{_fmt(d.get('GMP'))} ({_fmt(d.get('GMP%'))}%, trend {d.get('Trend')}) → est. listing ₹{_fmt(d.get('EstListing'))}</div>
          <div class="note">Subscription: {sub_html}</div><div class="note">Allotment chance {_fmt(d.get('Allot%'))}% · {ev}</div>
          <div class="note">Listing score parts: {ls_html}</div></div>
          <div>{lt_bars}</div><div style="display:grid;grid-template-columns:1fr 1fr;gap:4px 12px">{kp_html}</div></div>
        {fin_html}<h3 style="margin-top:10px">Red flags</h3><ul>{flags}</ul>
        {"<p class='note'>Use of proceeds: " + html.escape(d['objects']) + "</p>" if d.get('objects') else ""}
        {"<p class='note'><a href='" + html.escape(d['url']) + "' target='_blank'>Source page</a></p>" if str(d.get('url','')).startswith('http') else ""}</div>""")
    acc = res.get("accuracy") or {}
    if acc:
        h.append(f"""<div class="card"><h3>GMP reality check — last {acc['n']} listings</h3>
        <div>Median gap between GMP-implied and actual listing: <b>{acc['median_abs_error_pp']} pts</b> ·
        within ±5 pts: <b>{acc['within_5pp%']}%</b> · direction right: <b>{acc['direction_hit%']}%</b> ·
        average actual listing gain: <b>{acc['avg_actual%']}%</b></div>
        <p class="note">Treat GMP as a mood gauge, not a forecast. SME GMPs are especially unreliable.</p>
        {table(acc['table'], 'gmp_acc', 50)}</div>""")
    h.append("""<div class="card"><h3>IPO rules of thumb</h3><ul>
    <li><b>Long-term:</b> only businesses with revenue-led growth, ROE/ROCE &gt; 18%, low debt, fresh money for growth (not just OFS), and a P/E that growth can justify (PEG &lt; 1.5). Buy more after listing if it dips below issue price and fundamentals hold.</li>
    <li><b>Listing gain:</b> needs strong QIB demand (&gt; 20x), a firm-to-rising GMP and a supportive market. Decide your exit before listing day; sell in the pre-open session or first 15 minutes if the plan is listing-only.</li>
    <li><b>Read the RHP:</b> risk factors, litigation, related-party transactions, auditor notes, promoter selling, and the use of proceeds. Put the numbers you verify into <code>ipo_manual.csv</code>; they override scraped data.</li>
    <li><b>SME IPOs:</b> minimum 2 lots (about ₹1.2–3 lakh+), low liquidity, weaker disclosure, and operator-driven GMPs. Size small.</li>
    <li>Apply at cut-off price via UPI/ASBA; funds are only blocked. One application per PAN.</li></ul></div>""")
    return "".join(h)


def render_best(ctx) -> str:
    b = ctx.get("best") or {}
    cfg, reg = ctx["cfg"], ctx["regime"]
    cols = ["Symbol", "Action", "Score", "Confidence", "Close", "Entry", "Stop", "T1", "T2", "Top reasons"]
    def tb(rows, tid, extra=()):
        if not rows:
            return '<p class="mute">Nothing passes the bar today — that is a valid answer.</p>'
        df = pd.DataFrame(rows)
        use = [c for c in cols + list(extra) if c in df.columns]
        return table(df[use], tid, 15)
    h = [f'<div class="card"><h3>How to read this</h3><p class="note">12 strategies (trend, Turtle breakout, Supertrend/SAR, Ichimoku, momentum, '
         f'mean-reversion, squeeze, volume/money-flow, relative strength, candlesticks at key levels, Minervini trend template, '
         f'stochastic/CCI) vote on every stock. Score −100…+100; confidence = weighted share of all strategy evidence pointing the same way (above 55% is strong agreement). Market regime: '
         f'<b>{reg["label"]}</b> (position size ×{reg["size_multiplier"]}). Pick 1–3 per bucket, not all of them. '
         f'Open any symbol in the <b>Charts</b> tab before acting.</p></div>']
    if b.get("stale"):
        h.append('<div class="card" style="border-color:var(--dn)"><b class="dn">Prices did not update to the latest session, so intraday, swing '
                 'and futures ideas are withheld. Nothing here is safe to trade until a fresh run succeeds.</b></div>')
    h.append(f'<div class="card"><h3>Intraday — next session</h3>{tb(b.get("intraday"), "best_intra", ["Rule"])}</div>')
    h.append(f'<div class="card"><h3>Swing — 2 to 15 days</h3>{tb(b.get("swing"), "best_swing")}</div>')
    fut = ctx.get("futures")
    if fut is not None and len(fut):
        h.append(f'<div class="card"><h3>Futures — top ideas</h3>{table(fut.head(5)[["Symbol","Side","OI signal","Swing score","Fut price","Stop","T1","Lot","Lots @ your risk","Est. margin ₹","Score"]], "best_fut")}'
                 '<p class="note">Full list with basis, rollover and risk per lot in the F&amp;O tab.</p></div>')
    opt = ctx["fno"].get("strategies") or {}
    if opt:
        li = "".join(f"<li><b>{k}:</b> {html.escape(v[0]['name'])} — {html.escape(v[0]['legs'])}</li>" for k, v in opt.items() if v)
        h.append(f'<div class="card"><h3>Options — defined-risk ideas</h3><ul>{li}</ul></div>')
    h.append(f'<div class="card"><h3>Long-term — accumulate list</h3>{tb(b.get("long"), "best_long", ["Fundamentals"])}'
             '<p class="note">Long-term score blends 60% price structure with 40% fundamentals (quality, growth, value, momentum) when available.</p></div>')
    ip = (ctx.get("ipos") or {}).get("live")
    if ip is not None and len(ip):
        good = ip[ip["Verdict"].str.startswith(("APPLY", "LONG-TERM", "LISTING"))]
        if len(good):
            h.append(f'<div class="card"><h3>IPOs worth a look</h3>{table(ipomod.summary_table({"live": good})[["IPO","Type","Status","Dates","GMP%","LT score","Listing score","Verdict"]], "best_ipo")}</div>')
    pf = ctx.get("portfolio")
    if pf is not None and len(pf):
        tot = pf["P&L ₹"].sum()
        h.append(f'<div class="card"><h3>Your portfolio (portfolio.csv) · P&amp;L <span class="{"up" if tot>0 else "dn"}">₹{tot:,.0f}</span></h3>{table(pf, "pf")}'
                 '<p class="note">"Engine view" is today\'s verdict for the horizon you set. Exit signals and broken stops are pushed to your phone.</p></div>')
    else:
        h.append('<div class="card mute">Add your holdings to <code>portfolio.csv</code> (Symbol, Qty, AvgPrice, Date, Horizon, Stop, Target) to track P&amp;L and get exit alerts.</div>')
    return "".join(h)


def game_plan(ctx) -> list[str]:
    r = ctx["regime"]
    plan = []
    m = r["size_multiplier"]
    if r["bias"] == "long":
        plan.append(f"<b>Bias LONG.</b> Take long swing setups in LEADING/IMPROVING sectors; risk ×{m} of normal.")
    elif r["bias"] == "short":
        plan.append(f"<b>Bias SHORT / defensive.</b> Prefer short setups and cash; risk ×{m}. No bottom-fishing.")
    else:
        plan.append(f"<b>No clear trend.</b> Trade smaller (×{m}), take quick profits, prefer range/option-selling structures.")
    sec = ctx["sectors"]
    if sec is not None and len(sec):
        lead = sec[sec["Quadrant"] == "LEADING"]["Sector"].tolist()[:3]
        lag = sec[sec["Quadrant"] == "LAGGING"]["Sector"].tolist()[:3]
        if lead:
            plan.append(f"Focus long ideas on: <b>{', '.join(lead)}</b>.")
        if lag:
            plan.append(f"Avoid longs / look for shorts in: <b>{', '.join(lag)}</b>.")
    n = r["nifty"]
    plan.append(f"Nifty map: support ≈ {n['support']:,} (10-day low), resistance ≈ {n['resistance']:,} (10-day high); "
                f"daily ATR {n['atr']:,} pts.")
    ch = ctx["fno"]["chains"].get("NIFTY")
    if ch:
        plan.append(f"Options say: PCR {ch['pcr']}, put wall {ch['put_wall']}, call wall {ch['call_wall']}, "
                    f"max pain {ch['max_pain']}, expected move ±{ch['expected_move']} to {ch['expiry']}.")
    ip = (ctx.get("ipos") or {})
    if ip.get("closing_today"):
        plan.append(f"IPO closing today: <b>{', '.join(ip['closing_today'])}</b> — see the IPOs tab for the verdict.")
    live = ip.get("live")
    if live is not None and len(live):
        good = live[live["Verdict"].str.startswith(("APPLY", "LONG-TERM"))]["IPO"].tolist()
        if good:
            plan.append(f"IPOs that pass the long-term bar: <b>{', '.join(good[:3])}</b>.")
    plan += r["warnings"]
    for e in ctx.get("events", [])[:3]:
        plan.append(f"Event: {e['date']} — {e['event']} ({e.get('impact', '')})")
    return plan


def render(ctx: dict, backtests: dict | None = None, out_path: str | None = None) -> str:
    cfg, r = ctx["cfg"], ctx["regime"]
    sc = r["score"]
    col = "var(--up)" if sc > 15 else "var(--dn)" if sc < -15 else "var(--warn)"
    parts_html = "".join(
        f'<div style="margin:6px 0"><span class="mute">{k.title()}</span> <b>{v:+}</b>'
        f'<div class="bar"><i style="width:{(v+100)/2:.0f}%;background:{"var(--up)" if v>0 else "var(--dn)"}"></i></div></div>'
        for k, v in r["parts"].items())
    b = r["breadth"]
    fl = r.get("flows") or {}
    flow_html = (f"FII today <b class='{'up' if fl.get('fii_today',0)>0 else 'dn'}'>₹{fl.get('fii_today',0):,.0f} cr</b>, "
                 f"DII <b class='{'up' if fl.get('dii_today',0)>0 else 'dn'}'>₹{fl.get('dii_today',0):,.0f} cr</b><br>"
                 f"5-day: FII ₹{fl.get('fii_5d',0):,.0f} cr · DII ₹{fl.get('dii_5d',0):,.0f} cr") if fl else \
        "<span class='mute'>NSE flows not available (run online once a day to build history).</span>"

    # swing table with position size
    sw = ctx["swing"].copy() if ctx["swing"] is not None and len(ctx["swing"]) else pd.DataFrame()
    if len(sw):
        sw["Qty"] = [position_size(cfg, e, s, r["size_multiplier"])["qty"] for e, s in zip(sw["Entry"], sw["Stop"])]
    it = ctx["intraday"].copy() if len(ctx["intraday"]) else pd.DataFrame()
    if len(it):
        it["Qty"] = [position_size(cfg, p, pv, r["size_multiplier"], intraday=True)["qty"]
                     for p, pv in zip(it["PDH"], it["Pivot"])]

    tr = ctx["trend"]
    bulls = tr[tr["Score"] >= 25].head(40) if len(tr) else tr
    bears = tr[tr["Score"] <= -25].sort_values("Score").head(40) if len(tr) else tr

    fo = ctx["fno"]
    bu = fo["buildup"]
    fo_html = ""
    fut = ctx.get("futures")
    if fut is not None and len(fut):
        fo_html += (f'<div class="card"><h3>Futures trade ideas (OI positioning × price structure × sector × regime)</h3>'
                    f'{table(fut, "futs", 30, True)}<p class="note">Margin is an estimate (≈18% stock / 12% index) — confirm in Zerodha\'s margin '
                    f'calculator. Basis = futures premium over spot; Rollover = share of OI already in next month. '
                    f'"Lots @ your risk" sizes the 1.5×ATR stop to your per-trade risk.</p></div>')
    if len(bu):
        bu2 = bu[~bu["Symbol"].isin(["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50"])]
        summ = " · ".join(f"{k}: <b>{v}</b>" for k, v in fo["summary"].items())
        fo_html += f'<div class="card"><h3>OI build-up summary ({fo.get("bhav_date","")})</h3>{summ}</div><div class="grid">'
        for sig in ("LONG BUILDUP", "SHORT BUILDUP", "SHORT COVERING", "LONG UNWINDING"):
            fo_html += f'<div class="card"><h3>{sig}</h3>{table(bu2[bu2["Signal"] == sig].head(20).drop(columns=["Signal"]), "fo_"+sig[:5].replace(" ",""))}</div>'
        fo_html += "</div>"
        idx = bu[bu["Symbol"].isin(["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"])]
        if len(idx):
            fo_html += f'<div class="card"><h3>Index futures</h3>{table(idx, "fo_idx")}</div>'
    else:
        fo_html += '<div class="card mute">F&O bhavcopy not available (NSE blocks some networks; run from home internet after 6:30 PM).</div>'
    fo_html += f'<div class="card"><h3>F&O ban list (no fresh positions)</h3>{", ".join(fo["ban"]) or "None / unavailable"}</div>'

    opt_html = ""
    for idx, ch in fo["chains"].items():
        strat = "".join(f"<li><b>{html.escape(s['name'])}</b> — {html.escape(s['legs'])}<br><span class='note'>{html.escape(s['why'])}</span></li>"
                        for s in fo["strategies"].get(idx, []))
        opt_html += f"""<div class="card"><h3>{idx} · expiry {ch['expiry']} · spot {ch['spot']:,}</h3>
        <div class="grid"><div>PCR <b>{ch['pcr']}</b><br><span class="note">{html.escape(ch['sentiment'])}</span></div>
        <div>Max pain <b>{ch['max_pain']:,}</b></div><div>Call wall (resistance) <b class="dn">{ch['call_wall']}</b><br>
        Put wall (support) <b class="up">{ch['put_wall']}</b></div><div>ATM IV <b>{ch['atm_iv']}</b> · straddle {ch['atm_straddle']}<br>
        Expected move ±<b>{ch['expected_move']}</b> → {ch['range']}</div></div>
        {_oi_svg(ch['chain'], ch['spot'])}
        <p class="note">Fresh call writing (resistance building): {', '.join(ch['fresh_call_writing'])} · Fresh put writing (support building): {', '.join(ch['fresh_put_writing'])}</p>
        <h3>Strategy ideas (defined risk)</h3><ul>{strat}</ul></div>"""
    if not opt_html:
        opt_html = '<div class="card mute">Option chain unavailable (NSE endpoint blocked/offline). Strategies need live chain data.</div>'

    news_html = "".join(
        f"<li><span class='{'up' if n['sentiment']>0.15 else 'dn' if n['sentiment']<-0.15 else 'mute'}'>●</span> "
        f"<a href='{html.escape(n['link'])}' target='_blank'>{html.escape(n['title'])}</a> "
        f"<span class='note'>{html.escape(n.get('source',''))} {' '.join('#'+t for t in n['tickers'])} {' '.join(n['macro'])}</span></li>"
        for n in ctx["news"]) or "<li class='mute'>No news fetched (offline).</li>"

    bt_html = ""
    if backtests:
        rows = [{"Strategy": k, **{kk: vv for kk, vv in v[1].items()}} for k, v in backtests.items()]
        bt_html = table(pd.DataFrame(rows), "bt")
        for k, (trades, _) in backtests.items():
            if len(trades):
                bt_html += f"<h3 style='margin-top:14px'>{k} — last trades</h3>" + table(trades.tail(25), "bt_" + k)
    else:
        bt_html = "<p class='mute'>Run <code>python run.py backtest</code> to test every swing rule on your universe.</p>"

    ja = jr.analytics()
    if ja.get("trades"):
        j_html = (f"<div class='grid'><div class='card'><h3>Trades</h3><div class='big'>{ja['trades']}</div></div>"
                  f"<div class='card'><h3>Win rate</h3><div class='big'>{ja['win_rate%']}%</div></div>"
                  f"<div class='card'><h3>Avg R</h3><div class='big'>{ja['avg_R']}</div></div>"
                  f"<div class='card'><h3>Net P&L</h3><div class='big {'up' if ja['net_pnl']>0 else 'dn'}'>₹{ja['net_pnl']:,}</div></div></div>"
                  f"<div class='card'><h3>By setup</h3>{table(ja['by_setup'].reset_index(), 'j_setup')}</div>"
                  f"<div class='card'><h3>Recent</h3>{table(ja['recent'], 'j_recent')}</div>")
    else:
        j_html = "<p class='mute'>No trades logged yet. <code>python run.py journal add …</code> after every trade.</p>"

    ev_html = "".join(f"<li><b>{e['date']}</b> — {html.escape(str(e['event']))} <span class='note'>{html.escape(str(e.get('impact','')))}</span></li>"
                      for e in ctx.get("events", [])) or "<li class='mute'>Add events to events.csv</li>"

    plan_html = "".join(f"<li>{p}</li>" for p in game_plan(ctx))

    body = f"""
<header><h1>TradeHub — Market Command Center</h1><span class="sub">Data as of {ctx['date']} · generated {ctx['generated']} ·
capital ₹{cfg['account']['capital']:,} · risk/trade {cfg['account']['risk_per_trade_pct']}% · broker mode: <b>{cfg['broker']['mode'].upper()}</b></span></header>
<nav>{''.join(f'<button data-t="{k}">{v}</button>' for k, v in [('overview','Overview'),('best','Best ideas'),('charts','Charts'),('sectors','Sectors'),('smart','Smart money'),('bullbear','Bullish / Bearish'),
('swing','Swing'),('intraday','Intraday'),('fno','F&O build-up'),('options','Options'),('ipos','IPOs'),('commodities','Commodities'),('forex','Forex'),('crypto','Crypto'),('longterm','Long-term'),('news','News'),
('backtest','Backtests'),('journal','Journal'),('playbook','Playbook')])}</nav>
<main>
{rm.render_freshness(ctx)}
<section id="overview">
 <div class="grid">
  <div class="card"><h3>Market regime</h3><div class="big" style="color:{col}">{r['label']}</div>
   <div>Score <b>{sc:+}</b> / 100 · position size ×{r['size_multiplier']}</div>{parts_html}</div>
  <div class="card"><h3>Nifty 50</h3><div class="big">{r['nifty']['close']:,}</div>
   <div class="{'up' if r['nifty']['chg%']>0 else 'dn'}">{r['nifty']['chg%']:+}% today · {r['nifty']['ret20']:+}% 1M</div>
   <div class="note">RSI {r['nifty']['rsi']} · EMA20 {r['nifty']['ema20']:,} · EMA50 {r['nifty']['ema50']:,} · EMA200 {r['nifty']['ema200']:,}</div>
   <div class="note">India VIX {r['vix']['level'] if r['vix']['level'] else '—'} ({(r['vix']['chg5d%'] or 0):+.1f}% 5d)</div></div>
  <div class="card"><h3>Breadth ({b['count']} stocks)</h3>
   <div>Above 50-EMA <b>{b['pct_above_50']:.0f}%</b> · above 200-EMA <b>{b['pct_above_200']:.0f}%</b></div>
   <div>Adv/Dec <b class="up">{b['advances']}</b>/<b class="dn">{b['declines']}</b> · 52w highs {b['new_52w_highs']} / lows {b['new_52w_lows']}</div>
   <h3 style="margin-top:10px">Institutional flows</h3><div>{flow_html}</div></div>
 </div>
 <div class="card"><h3>Today's game plan</h3><ul>{plan_html}</ul></div>
 <div class="card"><h3>Nifty trend</h3>{_price_svg(ctx['nifty_df'])}</div>
 <div class="grid"><div class="card"><h3>Indices</h3>{table(ctx['indices'], 'idx')}</div>
  <div class="card"><h3>Global cues</h3>{table(ctx['global'], 'glob')}</div>
  <div class="card"><h3>Event calendar</h3><ul>{ev_html}</ul></div></div>
</section>
<section id="best">{render_best(ctx)}</section>
<section id="charts">{CHART_HTML}</section>
<section id="sectors"><div class="grid"><div class="card"><h3>Relative rotation (vs Nifty)</h3>{_rrg_svg(ctx['sectors'])}
<p class="note">Long ideas from LEADING/IMPROVING, shorts from LAGGING/WEAKENING. Sectors rotate clockwise.</p></div>
<div class="card"><h3>Sector table</h3>{table(ctx['sectors'], 'sec')}</div></div></section>
<section id="bullbear"><div class="card"><h3>Strongest — bullish trend score</h3>{table(bulls, 'bulls', filt=True)}</div>
<div class="card"><h3>Weakest — bearish trend score</h3>{table(bears, 'bears', filt=True)}</div>
<div class="card"><h3>Full universe</h3>{table(tr, 'alltr', 400, True)}</div></section>
<section id="swing"><div class="card"><h3>Swing setups (2–15 days) · entry is a trigger, not market</h3>
<p class="note">Place a stop-limit at Entry; if not triggered next session, cancel. Qty sized for {cfg['account']['risk_per_trade_pct']}% risk × regime.</p>
{table(sw, 'swing', 100, True)}</div></section>
<section id="intraday"><div class="card"><h3>Intraday watchlist for next session</h3>
<p class="note">Wait for the first 15 minutes. Long only above PDH/opening-range high with Nifty supportive; short only below PDL. Exit by 3:15 PM.</p>
{table(it, 'intra')}</div>
<div class="card"><h3>9:20 AM opening scan</h3><p class="note">Run <code>python run.py opening</code> at 9:20 for live Open=High / Open=Low lists (needs Kite or delayed Yahoo intraday).</p></div></section>
<section id="smart">{__import__("tradehub.report_smart", fromlist=["render"]).render(ctx.get("smart") or {}, table)}</section>
<section id="fno">{fo_html}</section>
<section id="options">{opt_html}</section>
<section id="ipos">{render_ipos(ctx.get("ipos"))}</section>
<section id="commodities">{rm.render_commodities((ctx.get("markets") or {}).get("commodities"), table)}</section>
<section id="forex">{rm.render_forex((ctx.get("markets") or {}).get("forex"), table)}</section>
<section id="crypto">{rm.render_crypto((ctx.get("markets") or {}).get("crypto"), table)}</section>
<section id="longterm"><div class="card"><h3>Long-term multi-factor ranking (Quality 35 · Growth 25 · Value 20 · Momentum 20)</h3>
<p class="note">A starting list for research, not a buy list. Read the annual report, check promoter pledge, and buy in tranches.</p>
{table(ctx['longterm'], 'lt', 40, True)}</div></section>
<section id="news"><div class="card"><h3>Market news (sentiment-tagged)</h3><ul>{news_html}</ul></div></section>
<section id="backtest"><div class="card"><h3>Backtest results</h3>{bt_html}</div></section>
<section id="journal">{j_html}</section>
<section id="playbook">{PLAYBOOK}</section>
</main>"""
    charts_json = json.dumps(ctx.get("charts") or {}, separators=(",", ":")).replace("</", "<\\/")
    doc = (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
           f"<title>TradeHub {ctx['date']}</title><style>{CSS}{CHART_CSS}</style></head><body>{body}"
           f"<script>window.TH_CHARTS={charts_json};</script><script>{JS}</script><script>{CHART_JS}</script></body></html>")
    out = Path(out_path or Path(cfg["report"]["output_dir"]) / f"tradehub_{pd.Timestamp.now():%Y%m%d}.html")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc, encoding="utf-8")
    (out.parent / "latest.html").write_text(doc, encoding="utf-8")
    return str(out)


PLAYBOOK = """
<div class="grid">
<div class="card"><h3>Daily routine (IST)</h3><ul>
<li><b>7:30–8:30</b> — <code>python run.py premarket</code>: regime, global cues, Gift Nifty, news, events. Decide bias & size.</li>
<li><b>8:45</b> — <code>python run.py kite-login</code> (SEBI: daily 2FA for API users).</li>
<li><b>9:15–9:30</b> — no trades in the first 15 min. 9:20 <code>run.py opening</code> scan.</li>
<li><b>9:30–14:30</b> — execute only pre-planned intraday setups; max 3 trades/day.</li>
<li><b>15:15</b> — square off intraday. Never carry MIS overnight.</li>
<li><b>18:30+</b> — <code>python run.py daily</code>: full scan, swing orders for tomorrow, journal today's trades.</li>
<li><b>IPO days</b> — <code>python run.py ipo</code> in the morning and on the last bidding day (after QIB numbers are in).</li>
<li><b>Weekend</b> — <code>run.py backtest</code>, review journal by setup, refresh long-term list.</li></ul></div>
<div class="card"><h3>Non-negotiable risk rules</h3><ul>
<li>Risk ≤ 1% of capital per trade; ≤ 5% total open risk; stop for the day at −2%.</li>
<li>Every order has a stop placed <i>at entry</i>. Never widen a stop. Never average a loser.</li>
<li>No trades in F&O-ban stocks; no fresh positions 30 min before major events (RBI, Fed, CPI).</li>
<li>Options: defined-risk spreads only until 6 months of profitable journal data.</li>
<li>Rule goes live only after: backtest expectancy &gt; 0.25R over ≥ 30 trades, then 20+ paper trades that match.</li></ul></div>
<div class="card"><h3>Algo trading in India — compliance (SEBI framework in force since 1 Apr 2026)</h3><ul>
<li>Orders must go through a SEBI-registered broker's API (e.g. Kite Connect), tagged with an Algo-ID by the broker.</li>
<li>Your API key must be bound to a <b>static IP</b> registered with the broker; dynamic home IPs are rejected.</li>
<li>Daily 2FA login is required; long-lived refresh tokens are not allowed.</li>
<li>Stay below <b>10 orders/second</b> per exchange or the strategy needs exchange registration (TradeHub caps at 5/s).</li>
<li>Don't buy "black-box" algo subscriptions from unregistered vendors.</li></ul></div>
<div class="card"><h3>How to read the signals</h3><ul>
<li><b>Trend score</b> ≥ +60 strong uptrend, ≤ −60 strong downtrend. Trade with it, not against it.</li>
<li><b>OI:</b> Long build-up = fresh longs (bullish); Short build-up = fresh shorts (bearish); Short covering = bullish but short-lived; Long unwinding = weak.</li>
<li><b>PCR</b> &gt; 1.3 bullish (put writing), &lt; 0.7 bearish; extremes (&gt;1.6, &lt;0.5) are contrarian.</li>
<li><b>Call/Put walls</b> = biggest OI strikes = likely resistance/support into expiry.</li>
<li><b>VIX</b> &lt; 13 cheap options (buy), &gt; 18 rich options (sell spreads).</li></ul></div>
<div class="card"><h3>References</h3><ul>
<li>Zerodha Varsity — Technical Analysis, Futures, Options, Option Strategies, Risk Management (zerodha.com/varsity)</li>
<li>Mark Minervini — <i>Trade Like a Stock Market Wizard</i> (trend template, VCP)</li>
<li>William O'Neil — <i>How to Make Money in Stocks</i> (CAN SLIM, breakouts)</li>
<li>Van K. Tharp — <i>Trade Your Way to Financial Freedom</i> (R-multiples, position sizing)</li>
<li>Toby Crabel — <i>Day Trading with Short Term Price Patterns</i> (NR7, opening range)</li>
<li>Sheldon Natenberg — <i>Option Volatility &amp; Pricing</i></li>
<li>Asness, Frazzini, Pedersen — <i>Quality Minus Junk</i>; Jegadeesh &amp; Titman — momentum</li>
<li>Julius de Kempenaer — Relative Rotation Graphs</li>
<li>Ernest Chan — <i>Algorithmic Trading</i>; Kite Connect API docs (kite.trade/docs)</li></ul></div>
</div>
<p class="note">Research tool, not investment advice. Markets carry risk of loss; SEBI's FY24 study found ~9 in 10 individual F&amp;O traders lost money.</p>
"""
