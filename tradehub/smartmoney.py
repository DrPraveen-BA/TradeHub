"""Smart money: where FIIs and DIIs are putting money, day by day.

NSE does not publish stock-wise FII/DII buying every day (that only appears in quarterly shareholding and
NSDL's fortnightly sector data). So TradeHub combines the four strongest DAILY public signals, all from NSE's archives:

1. Cash flows trend      FII and DII net buying in the cash market (₹ cr), kept as a rolling history (state/).
2. Positioning (F&O)     NSE's participant-wise open interest: how FIIs, DIIs, Pros and Clients are positioned in index
                         futures, index options and stock futures. FII index-futures long % is the classic trend gauge.
3. Named big trades      bulk and block deals, with the counterparty classified as FII/FPI, DII (mutual funds, insurers,
                         pension funds) or prop/HFT (ignored). Kept in state/bulk_deals.csv so a 20-day picture builds up.
4. Delivery footprints   shares bought to keep rather than traded intraday (security-wise delivery data). A delivery spike
                         on an up day that closes near its high is the usual footprint of institutional accumulation;
                         the mirror image is distribution. Rolled up by sector it shows where money is rotating.

Signals are research, not certainty: a stock can be accumulated for weeks before it moves, or not move at all.
"""
from __future__ import annotations

import io
import math
import re
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ARCH = "https://nsearchives.nseindia.com"
HDR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
       "Accept": "*/*", "Referer": "https://www.nseindia.com/"}
STATE = Path("state")

FII_WORDS = ["GOLDMAN", "MORGAN STANLEY", "CITIGROUP", "CITI GROUP", "BNP PARIBAS", "SOCIETE GENERALE", "NOMURA", "J P MORGAN",
             "JPMORGAN", "MERRILL", "BOFA", "UBS ", "BARCLAYS", "HSBC", "VANGUARD", "BLACKROCK", "ISHARES", "GOVERNMENT OF SINGAPORE",
             "MONETARY AUTHORITY", "ABU DHABI", "NORGES", "FIDELITY", "COPTHALL", "INTEGRATED CORE", "GQG",
             "SMALLCAP WORLD", "CAPITAL GROUP", "NEW WORLD FUND", "EASTSPRING", "ABERDEEN", "INVESCO DEVELOPING", "MATTHEWS",
             "SEGANTII", "TRUE NORTH", "STEADVIEW", "QUANT MASTER", "SOCIETE", "CLSA", "MACQUARIE", "JUPITER", "WF ASIAN",
             "ELM PARK", "NOMURA SINGAPORE", "AMERICAN FUNDS", "KUWAIT", "QATAR", "SAUDI", "TEMASEK", "CDPQ", "CPPIB", "OMERS",
             " FPI", "FOREIGN PORTFOLIO", " PTE", " PTE.", " LLC", " L.P", " LP", " INC", " PLC", " SICAV", "MASTER FUND",
             "OFFSHORE", "MAURITIUS", "(MAURITIUS)", "CAYMAN", "LUXEMBOURG", "IRELAND", "SINGAPORE"]
DII_WORDS = ["MUTUAL FUND", " MF", "MF A/C", "ASSET MANAGEMENT", " AMC", "LIFE INSURANCE", "GENERAL INSURANCE", "INSURANCE CO",
             "INSURANCE COMPANY", "LIC OF INDIA", "LIFE INSURANCE CORPORATION", "PENSION", "EPFO", "PROVIDENT", "TRUSTEE",
             "NPS TRUST", "ALTERNATIVE INVESTMENT", "AIF", "PORTFOLIO MANAGEMENT"]
PROP_WORDS = ["QE SECURITIES", "ALPHAGREP", "MICROCURVES", "HRTI", "JAINAM", "NK SECURITIES", "GRAVITON", "JUNOMONETA",
              "J4S", "IRAGE", "TOWER RESEARCH", "SILVERLEAF", "MANSI SHARE", "SHARE INDIA", "PACE STOCK", "ELIXIR", "DOLAT",
              "SMC GLOBAL", "BEEline", "TRADING", "BROKING", "SECURITIES LLP", "FINSOL", "STOCK BROKERS", "COMMODITIES",
              "DERIVATIVES", "CAPITAL MARKETS", "WEALTH LLP", "INVESTMENT ADVISERS"]


FII_STRONG = ["LOMBARD ODIER", "SWITZERL", "(LUX", "LUXEMBOURG", "SINGAPORE", "MAURITIUS", "CAYMAN", "IRELAND", " PTE", " LLC",
              " INC", " PLC", " SICAV", "MASTER FUND", "GOLDMAN", "MORGAN STANLEY", "BNP PARIBAS", "SOCIETE GENERALE", "NOMURA",
              "CITIGROUP", "JPMORGAN", "J P MORGAN", "MERRILL", "VANGUARD", "BLACKROCK", "NORGES", "ABU DHABI", "GOVERNMENT OF SINGAPORE"]


def classify(name: str) -> str:
    n = f" {str(name).upper()} "
    if any(w.upper() in n for w in PROP_WORDS):
        return "Prop/HFT"
    if any(w in n for w in FII_STRONG):
        return "FII"
    if any(w in n for w in DII_WORDS):
        return "DII"
    if any(w in n for w in FII_WORDS):
        return "FII"
    return "Other"


class Archive:
    def __init__(self, cache_dir="data", offline=False):
        self.dir = Path(cache_dir) / "smart"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.offline = offline
        self._s = None

    def get(self, url: str, name: str, refresh: bool = False) -> str | None:
        p = self.dir / name
        if p.exists() and not refresh:
            return p.read_text(encoding="utf-8", errors="ignore")
        if self.offline:
            return None
        import requests
        try:
            if self._s is None:
                self._s = requests.Session()
                self._s.headers.update(HDR)
            r = self._s.get(url, timeout=20)
            if r.status_code != 200 or len(r.content) < 200 or r.text.lstrip().startswith("<"):
                return None
            p.write_text(r.text, encoding="utf-8")
            return r.text
        except Exception:
            return None


def _sessions_back(holidays: set, n: int, start: datetime | None = None):
    d = (start or datetime.now()).date()
    out = []
    while len(out) < n:
        if d.weekday() < 5 and d not in holidays:
            out.append(d)
        d -= timedelta(days=1)
    return out


# ------------------------------------------------------------ 2. participant-wise OI
def _parse_participant(text: str, day) -> list[dict]:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    i = next((k for k, ln in enumerate(lines) if ln.lower().startswith("client type")), None)
    if i is None:
        return []
    df = pd.read_csv(io.StringIO("\n".join(lines[i:])))
    df.columns = [c.strip() for c in df.columns]
    rows = []
    for _, r in df.iterrows():
        who = str(r["Client Type"]).strip()
        if who not in ("FII", "DII", "Pro", "Client"):
            continue
        g = lambda c: float(str(r[c]).replace(",", ""))
        fl, fs = g("Future Index Long"), g("Future Index Short")
        rows.append({"date": str(day), "who": who, "idxfut_long": fl, "idxfut_short": fs, "idxfut_net": fl - fs,
                     "idxfut_long_pct": round(100 * fl / max(fl + fs, 1), 1),
                     "stkfut_net": g("Future Stock Long") - g("Future Stock Short"),
                     # long calls + short puts are bullish; long puts + short calls bearish
                     "idxopt_net": (g("Option Index Call Long") - g("Option Index Call Short"))
                                   - (g("Option Index Put Long") - g("Option Index Put Short"))})
    return rows


def participant_history(ar: Archive, days: list) -> pd.DataFrame:
    rows = []
    for d in days:
        t = ar.get(f"{ARCH}/content/nsccl/fao_participant_oi_{d:%d%m%Y}.csv", f"poi_{d:%Y%m%d}.csv")
        if t:
            rows += _parse_participant(t, d)
    return pd.DataFrame(rows)


# ------------------------------------------------------------ 3. bulk + block deals
def deals(ar: Archive) -> pd.DataFrame:
    """Today's bulk + block deals, classified; appended to state/bulk_deals.csv; returns the last 30 days."""
    frames = []
    for kind in ("bulk", "block"):
        t = ar.get(f"{ARCH}/content/equities/{kind}.csv", f"{kind}_{datetime.now():%Y%m%d%H}.csv", refresh=True)
        if not t:
            continue
        df = pd.read_csv(io.StringIO(t))
        df.columns = [c.strip() for c in df.columns]
        if df.empty or "Symbol" not in df:
            continue
        df = df.rename(columns={"Client Name": "Client", "Buy/Sell": "Side", "Quantity Traded": "Qty",
                                "Trade Price / Wght. Avg. Price": "Price"})
        df["Kind"] = kind
        frames.append(df[["Date", "Symbol", "Security Name", "Client", "Side", "Qty", "Price", "Kind"]])
    path = STATE / "bulk_deals.csv"
    old = pd.read_csv(path) if path.exists() else pd.DataFrame()
    allx = pd.concat([old] + frames, ignore_index=True) if frames else old
    if allx.empty:
        return allx
    allx = allx.drop_duplicates(subset=["Date", "Symbol", "Client", "Side", "Qty", "Price", "Kind"])
    allx["_d"] = pd.to_datetime(allx["Date"], format="%d-%b-%Y", errors="coerce")
    allx = allx[allx["_d"] >= pd.Timestamp.now() - pd.Timedelta(days=45)]
    STATE.mkdir(exist_ok=True)
    allx.drop(columns="_d").to_csv(path, index=False)
    allx["Who"] = allx["Client"].map(classify)
    allx["Qty"] = pd.to_numeric(allx["Qty"].astype(str).str.replace(",", ""), errors="coerce")
    allx["Price"] = pd.to_numeric(allx["Price"].astype(str).str.replace(",", ""), errors="coerce")
    allx["Value_cr"] = (allx["Qty"] * allx["Price"] / 1e7).round(2)
    # the same trade can appear in both the bulk and block files: keep one
    allx = allx.sort_values("Kind").drop_duplicates(subset=["Date", "Symbol", "Client", "Side", "Qty"], keep="last")
    allx["Signed_cr"] = np.where(allx["Side"].astype(str).str.upper().str.startswith("B"), 1, -1) * allx["Value_cr"]
    return allx.sort_values("_d", ascending=False)


def deal_summary(dl: pd.DataFrame, days: int = 20) -> dict:
    if dl is None or dl.empty:
        return {"rows": [], "by_stock": []}
    x = dl[(dl["Who"].isin(["FII", "DII"])) & (dl["_d"] >= pd.Timestamp.now() - pd.Timedelta(days=days * 1.5))]
    rows = [{"Date": r["_d"].strftime("%d %b"), "Symbol": r["Symbol"], "Who": r["Who"], "Client": str(r["Client"]).title()[:40],
             "Side": "Buy" if r["Signed_cr"] > 0 else "Sell", "Value ₹cr": abs(r["Value_cr"]), "Price": r["Price"], "Type": r["Kind"]}
            for _, r in x.head(40).iterrows()]
    g = x.groupby(["Symbol", "Who"])["Signed_cr"].sum().unstack(fill_value=0)
    for c in ("FII", "DII"):
        if c not in g:
            g[c] = 0.0
    g["Net ₹cr"] = g["FII"] + g["DII"]
    g = g.reindex(g["Net ₹cr"].abs().sort_values(ascending=False).index).head(15).round(1).reset_index()
    return {"rows": rows, "by_stock": g.rename(columns={"FII": "FII ₹cr", "DII": "DII ₹cr"}).to_dict("records")}


# ------------------------------------------------------------ 4. delivery footprints
def delivery_history(ar: Archive, days: list) -> pd.DataFrame:
    frames = []
    for d in days:
        t = ar.get(f"{ARCH}/products/content/sec_bhavdata_full_{d:%d%m%Y}.csv", f"deliv_{d:%Y%m%d}.csv")
        if not t:
            continue
        df = pd.read_csv(io.StringIO(t))
        df.columns = [c.strip() for c in df.columns]
        df = df[df["SERIES"].astype(str).str.strip().isin(["EQ", "BE"])]
        df = df.assign(date=pd.Timestamp(d), SYMBOL=df["SYMBOL"].astype(str).str.strip())
        for c in ("PREV_CLOSE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE", "AVG_PRICE", "TTL_TRD_QNTY", "DELIV_QTY", "DELIV_PER",
                  "TURNOVER_LACS"):
            df[c] = pd.to_numeric(df[c].astype(str).str.strip().replace({"-": None, "": None}), errors="coerce")
        frames.append(df[["date", "SYMBOL", "PREV_CLOSE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE", "AVG_PRICE",
                          "TTL_TRD_QNTY", "DELIV_QTY", "DELIV_PER", "TURNOVER_LACS"]])
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def footprints(dh: pd.DataFrame, sector_of: dict, min_turnover_cr: float = 25.0) -> dict:
    """Per-stock accumulation / distribution and the sector roll-up."""
    if dh.empty or dh["date"].nunique() < 6:
        return {"accum": [], "distrib": [], "sectors": [], "as_of": None}
    dh = dh.sort_values(["SYMBOL", "date"])
    last = dh["date"].max()
    out = []
    etf = re.compile(r"(ETF|BEES|IETF|NIFTY|SENSEX|GOLD|SILVER|LIQUID|SML|MID150|NEXT50|MOM\d|QUAL\d|LOWVOL|ALPHA\d|BANKEX|"
                     r"CPSE|BHARAT22|MON100|MAFANG|HNGSNG|PSUBNK|ITBEES|PVTBAN|INFRA$|CONSUM$|MIDCAP|SMALLCAP|TOP100|EQUAL|GILT|SDL)")
    for sym, g in dh.groupby("SYMBOL"):
        if g["date"].iloc[-1] != last or len(g) < 6 or etf.search(sym):
            continue
        t = g.iloc[-1]
        if any(pd.isna(t[c]) for c in ("CLOSE_PRICE", "PREV_CLOSE", "HIGH_PRICE", "LOW_PRICE", "DELIV_QTY", "DELIV_PER", "AVG_PRICE")):
            continue
        prior = g.iloc[:-1].tail(20)
        avg_turn = prior["TURNOVER_LACS"].mean() / 100
        if not avg_turn or avg_turn < min_turnover_cr or not t["DELIV_QTY"] or not prior["DELIV_QTY"].mean():
            continue
        dr = float(t["DELIV_QTY"] / prior["DELIV_QTY"].mean())
        chg = float((t["CLOSE_PRICE"] / t["PREV_CLOSE"] - 1) * 100) if t["PREV_CLOSE"] else 0.0
        rng = (t["HIGH_PRICE"] - t["LOW_PRICE"]) or 1
        cl = float((t["CLOSE_PRICE"] - t["LOW_PRICE"]) / rng)
        g5 = g.tail(5)
        avgdq = prior["DELIV_QTY"].mean()
        up5 = int(((g5["DELIV_QTY"] > 1.2 * avgdq) & (g5["CLOSE_PRICE"] > g5["PREV_CLOSE"])).sum())
        dn5 = int(((g5["DELIV_QTY"] > 1.2 * avgdq) & (g5["CLOSE_PRICE"] < g5["PREV_CLOSE"])).sum())
        # delivery value signed by the day's direction (₹ cr), today and 5 days
        sv = lambda r: 0.0 if pd.isna(r["DELIV_QTY"]) or pd.isna(r["AVG_PRICE"]) else \
            (1 if r["CLOSE_PRICE"] >= r["PREV_CLOSE"] else -1) * r["DELIV_QTY"] * r["AVG_PRICE"] / 1e7
        flow1 = sv(t)
        flow5 = float(sum(sv(r) for _, r in g5.iterrows()))
        score = round(40 * min(math.log2(max(dr, 1)) / math.log2(4), 1) + 30 * min((t["DELIV_PER"] or 0) / 80, 1)
                      + 20 * (cl if chg >= 0 else 1 - cl) + 10 * min(max(up5, dn5) / 4, 1))
        out.append({"Symbol": sym, "Sector": sector_of.get(sym, ""), "Close": round(float(t["CLOSE_PRICE"]), 2),
                    "1D%": round(chg, 2), "Delivery ×avg": round(dr, 2), "Delivery %": round(float(t["DELIV_PER"] or 0), 1),
                    "Close in range": round(cl, 2), "Accum days (5)": up5, "Distrib days (5)": dn5,
                    "Flow today ₹cr": round(flow1, 1), "Flow 5d ₹cr": round(flow5, 1), "Score": score})
    df = pd.DataFrame(out)
    if df.empty:
        return {"accum": [], "distrib": [], "sectors": [], "as_of": str(last.date())}
    acc = df[(df["Delivery ×avg"] >= 1.6) & (df["1D%"] > 0) & (df["Close in range"] >= 0.55) & (df["Delivery %"] >= 35)]
    acc = pd.concat([acc, df[(df["Accum days (5)"] >= 3) & (df["Flow 5d ₹cr"] > 0)]]).drop_duplicates("Symbol")
    dis = df[(df["Delivery ×avg"] >= 1.6) & (df["1D%"] < 0) & (df["Close in range"] <= 0.45) & (df["Delivery %"] >= 35)]
    dis = pd.concat([dis, df[(df["Distrib days (5)"] >= 3) & (df["Flow 5d ₹cr"] < 0)]]).drop_duplicates("Symbol")
    sec = df[df["Sector"] != ""].groupby("Sector").agg(**{"Flow today ₹cr": ("Flow today ₹cr", "sum"),
                                                         "Flow 5d ₹cr": ("Flow 5d ₹cr", "sum"),
                                                         "Accumulating": ("Accum days (5)", lambda s: int((s >= 2).sum())),
                                                         "Distributing": ("Distrib days (5)", lambda s: int((s >= 2).sum()))})
    sec = sec.round(1).sort_values("Flow 5d ₹cr", ascending=False).reset_index()
    return {"accum": acc.sort_values("Score", ascending=False), "distrib": dis.sort_values("Score", ascending=False),
            "sectors": sec, "as_of": str(last.date()), "universe": len(df)}


# ------------------------------------------------------------ assemble
def run(cfg: dict, holidays: set, trend: pd.DataFrame | None, best: dict | None, flows: dict | None,
        offline: bool = False, demo: bool = False) -> dict:
    from .universe import SECTORS
    sector_of = {s: sec for sec, syms in SECTORS.items() for s in syms}
    ar = Archive(cfg["data"].get("cache_dir", "data"), offline=offline or demo)
    if demo:
        return {"error": "Smart-money data needs NSE's archives (not available in demo mode)."}
    days = _sessions_back(holidays, 26)
    res = {"notes": []}
    # 2. participant positioning
    ph = participant_history(ar, days)
    if not ph.empty:
        ph = ph.sort_values("date")
        res["participants_today"] = ph[ph["date"] == ph["date"].max()].to_dict("records")
        res["participants_prev"] = ph[ph["date"] == sorted(ph["date"].unique())[-2]].to_dict("records") \
            if ph["date"].nunique() > 1 else []
        fii = ph[ph["who"] == "FII"].tail(20)
        res["fii_long_pct"] = fii[["date", "idxfut_long_pct", "idxfut_net", "idxopt_net"]].to_dict("records")
        res["positioning_as_of"] = ph["date"].max()
    else:
        res["notes"].append("Participant-wise OI unavailable (NSE archives unreachable).")
    # 1. cash flows
    if flows and flows.get("history"):
        res["cash_history"] = flows["history"][-20:]
    # 3. deals
    try:
        dl = deals(ar)
        res["deals"] = deal_summary(dl)
    except Exception as e:
        res["deals"] = {"rows": [], "by_stock": []}
        res["notes"].append(f"Bulk/block deals unavailable: {e}")
    # 4. footprints
    dh = delivery_history(ar, days[:21])
    fp = footprints(dh, sector_of)
    tech = {}
    if trend is not None and len(trend):
        tech = {r["Symbol"]: r for r in trend.to_dict("records")}
    bestmap = {r["Symbol"]: r for k in ("swing", "long") for r in (best or {}).get(k, [])}

    def with_chart(df, bullish=True, n=12):
        rows = []
        for r in (df.head(40).to_dict("records") if hasattr(df, "head") else []):
            t = tech.get(r["Symbol"], {})
            b = bestmap.get(r["Symbol"])
            ts = t.get("Score")                      # trend score, −100 … +100
            r["Trend score"] = ts
            r["Chart"] = b["Action"] if b else (t.get("View") or "—").title()
            agree = (b is not None and ("BUY" in b["Action"] or "ACCUM" in b["Action"])) or (ts is not None and ts >= 25)
            disagree = (b is not None and ("SELL" in b["Action"] or "AVOID" in b["Action"])) or (ts is not None and ts <= -25)
            r["Both agree"] = bool(agree) if bullish else bool(disagree)
            rows.append(r)
        rows.sort(key=lambda r: (not r["Both agree"], -r["Score"]))
        return rows[:n]

    res["accum"] = with_chart(fp["accum"], True)
    res["distrib"] = with_chart(fp["distrib"], False, 8)
    res["sector_flow"] = fp["sectors"].to_dict("records") if hasattr(fp["sectors"], "to_dict") else []
    res["delivery_as_of"] = fp.get("as_of")
    res["delivery_universe"] = fp.get("universe")
    if not fp.get("as_of"):
        res["notes"].append("Delivery data unavailable or too short (need 6+ sessions).")
    res["verdict"] = _verdict(res, flows)
    return res


def _verdict(res: dict, flows: dict | None) -> str:
    bits = []
    fl = res.get("fii_long_pct") or []
    if fl:
        now = fl[-1]["idxfut_long_pct"]
        then = fl[0]["idxfut_long_pct"]
        mood = ("heavily short" if now < 25 else "net short" if now < 45 else "neutral" if now < 55 else "net long" if now < 70
                else "heavily long")
        bits.append(f"FIIs are {mood} index futures ({now:.0f}% long, {'up' if now > then else 'down'} from {then:.0f}% "
                    f"{len(fl)} sessions ago)")
        if now < 25:
            bits.append("extreme FII shorts often precede short-covering rallies")
    if flows and flows.get("fii_5d") is not None:
        f5, d5 = flows["fii_5d"], flows.get("dii_5d") or 0
        bits.append(f"5-day cash: FII ₹{f5:,.0f} cr, DII ₹{d5:,.0f} cr")
    sf = res.get("sector_flow") or []
    if sf:
        top = [s["Sector"] for s in sf[:2] if s["Flow 5d ₹cr"] > 0]
        bot = [s["Sector"] for s in sf[-2:] if s["Flow 5d ₹cr"] < 0]
        if top:
            bits.append("delivery buying concentrated in " + " and ".join(top))
        if bot:
            bits.append("selling in " + " and ".join(bot))
    return "; ".join(bits) + "." if bits else ""
