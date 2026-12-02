"""IPO research module — mainboard + SME.

What it does
1. Universe & grey-market premium (GMP): open, upcoming and recently closed IPOs from
   ipowatch.in's live GMP table (name, GMP, trend, price band, est. listing, dates, type, status).
2. Fundamentals: follows each IPO's detail page and extracts, where published, the KPI table
   (ROE, ROCE, RoNW, D/E, P/E pre/post, P/BV, market cap, EBITDA/PAT margins), the restated
   financials table (revenue, PAT, net worth, borrowings by year → CAGR), the subscription table
   (QIB / NII / Retail / Total) and issue structure (fresh vs OFS, promoter holding pre/post).
3. Manual overrides: anything in ipo_manual.csv (your own numbers from the RHP) beats scraped data.
4. Two independent scores:
     • Long-term score (100): growth 20 · returns 20 · balance sheet 15 · valuation 20 ·
       business quality 15 · governance & issue structure 10
     • Listing-gain score (100): GMP % · subscription (QIB-weighted) · GMP trend · issue size ·
       market regime · SME discount
   → verdict: LONG-TERM WEALTH / APPLY & HOLD (both) / LISTING GAIN ONLY / AVOID / INSUFFICIENT DATA
5. GMP reality check: compares past GMP-implied listing prices with actual listing prices so you
   can see how much the grey market can be trusted this season.
6. Allotment odds and expected value per application.

GMP is unofficial, thinly traded and sometimes manipulated. Different sites quote different GMPs;
the module flags disagreement. Always read the RHP (risk factors, litigation, related parties).

Sources: ipowatch.in (GMP + details), chittorgarh.com, the company's RHP on SEBI/NSE/BSE.
"""
from __future__ import annotations

import io
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

GMP_URL = "https://ipowatch.in/ipo-grey-market-premium-latest-ipo-gmp/"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/126.0 Safari/537.36", "Accept-Language": "en-IN,en;q=0.9"}
MANUAL = Path("ipo_manual.csv")


# ============================================================ helpers
def _num(s) -> float | None:
    """'+₹67' → 67 ; '₹1,234.5 Cr' → 1234.5 ; '27.35%' → 27.35 ; '-' → None"""
    if s is None or (isinstance(s, float) and np.isnan(s)):
        return None
    if isinstance(s, (int, float)):
        return float(s)
    m = re.search(r"-?\d[\d,]*\.?\d*", str(s).replace("−", "-"))
    if not m:
        return None
    try:
        return float(m.group().replace(",", ""))
    except ValueError:
        return None


def _band(s):
    """'₹232 to ₹245' / '232-245' → (232, 245)"""
    nums = [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*\.?\d*", str(s))]
    nums = [n for n in nums if n > 0]
    if not nums:
        return None, None
    return min(nums), max(nums)


MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                       "nov", "dec"], 1)}


def _dates(s, year=None):
    """'19 to 23 Nov' / '28 Nov - 2 Dec' / '19-23 Nov 2026' → (open, close) dates."""
    year = year or datetime.now().year
    s = str(s).lower()
    parts = re.findall(r"(\d{1,2})\s*([a-z]{3})?", s)
    mons = re.findall(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", s)
    if not parts or not mons:
        return None, None
    try:
        d1 = int(parts[0][0])
        d2 = int(parts[1][0]) if len(parts) > 1 else d1
        m2 = MONTHS[mons[-1]]
        m1 = MONTHS[mons[0]] if len(mons) > 1 else (m2 if d1 <= d2 else (m2 - 1 or 12))
        y2 = year
        o = datetime(year if m1 <= m2 else year - 1, m1, d1)
        c = datetime(y2, m2, d2)
        return o.date(), c.date()
    except Exception:
        return None, None


def _norm(name: str) -> str:
    n = re.sub(r"\b(ipo|ltd|limited|india|the|pvt|private)\b", "", str(name).lower())
    return re.sub(r"[^a-z0-9]", "", n)


# ============================================================ fetching (cached)
class IPOStore:
    def __init__(self, cache_dir="data", offline=False, max_age_min=60):
        self.dir = Path(cache_dir) / "ipo"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.offline = offline
        self.max_age = timedelta(minutes=max_age_min)

    def _get(self, url: str, key: str) -> str | None:
        path = self.dir / f"{key}.html"
        if path.exists() and (self.offline or datetime.now() - datetime.fromtimestamp(path.stat().st_mtime) < self.max_age):
            return path.read_text(encoding="utf-8", errors="ignore")
        if self.offline:
            return None
        try:
            import requests
            r = requests.get(url, headers=UA, timeout=20)
            r.raise_for_status()
            path.write_text(r.text, encoding="utf-8")
            return r.text
        except Exception as e:
            print(f"  ! IPO fetch failed ({key}): {e}")
            return path.read_text(encoding="utf-8", errors="ignore") if path.exists() else None

    def gmp_page(self):
        return self._get(GMP_URL, "gmp_table")

    def detail_page(self, url: str):
        key = "detail_" + re.sub(r"[^a-z0-9]+", "_", url.lower())[-80:]
        return self._get(url, key)


# ============================================================ parsing: GMP list
def _tables(html: str, links=False) -> list[pd.DataFrame]:
    try:
        return pd.read_html(io.StringIO(html), extract_links="body" if links else None)
    except Exception:
        return []


def _cell(v):
    """With extract_links each cell is (text, href)."""
    if isinstance(v, tuple):
        return v[0], v[1]
    return v, None


def parse_gmp_list(html: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Returns (live IPO table, past GMP-vs-listing table)."""
    live, past = [], []
    for t in _tables(html, links=True):
        cols = [str(c).upper() for c in t.columns]
        if any("GMP" in c for c in cols) and any("PRICE BAND" in c or "PRICE" in c for c in cols) and \
                any("DATE" in c for c in cols):
            ci = {k: next((i for i, c in enumerate(cols) if k in c), None)
                  for k in ("NAME", "GMP", "TREND", "PRICE", "LISTING", "DATE", "TYPE", "STATUS", "UPDATED")}
            for _, r in t.iterrows():
                vals = [_cell(v) for v in r.values]
                get = lambda k: vals[ci[k]][0] if ci[k] is not None else None
                name, href = vals[ci["NAME"] or 0]
                lo, hi = _band(get("PRICE"))
                o, c = _dates(get("DATE"))
                gmp = _num(get("GMP"))
                trend = str(get("TREND") or "")
                live.append({"IPO": str(name).replace(" IPO", "").strip(), "url": href, "Type": get("TYPE"),
                             "Status": get("STATUS"), "Open": o, "Close": c, "PriceLo": lo, "PriceHi": hi,
                             "GMP": gmp, "GMP%": round(100 * gmp / hi, 2) if gmp is not None and hi else None,
                             "Trend": "up" if "↑" in trend else "down" if "↓" in trend else "flat",
                             "EstListing": _num(get("LISTING")), "Updated": get("UPDATED")})
        elif any("LISTING PRICE" in c for c in cols) and any("ISSUE PRICE" in c for c in cols):
            for _, r in t.iterrows():
                vals = [_cell(v)[0] for v in r.values]
                d = dict(zip(cols, vals))
                issue = _num(d.get(next(c for c in cols if "ISSUE PRICE" in c)))
                gmp = _num(d.get(next((c for c in cols if c.strip() == "GMP" or "GMP" in c), cols[0])))
                lst = _num(d.get(next(c for c in cols if "LISTING PRICE" in c)))
                past.append({"IPO": str(vals[0]).replace(" IPO", "").strip(),
                             "Type": d.get(next((c for c in cols if "TYPE" in c), cols[0])),
                             "Issue": issue, "GMP": gmp, "Listing": lst})
    return pd.DataFrame(live), pd.DataFrame(past)


# ============================================================ parsing: detail page
KPI_PATTERNS = {
    "ROE": r"\bROE\b", "ROCE": r"\bROCE\b", "RoNW": r"\bRoNW\b|return on net worth",
    "DE": r"debt\s*/\s*equity|\bD/E\b|debt to equity", "PE_pre": r"P/E.*pre|pre.*P/E",
    "PE_post": r"P/E.*post|post.*P/E", "PBV": r"\bP/?BV\b|price to book",
    "MCap": r"market cap", "EBITDA_margin": r"EBITDA margin", "PAT_margin": r"PAT margin|net profit margin",
    "PromoterPre": r"promoter.*pre|pre.?issue.*promoter|share holding pre",
    "PromoterPost": r"promoter.*post|post.?issue.*promoter|share holding post",
}


def _unit_factor(text: str) -> float:
    """Convert stated unit to ₹ crore."""
    t = text.lower()
    if "lakh" in t or "lacs" in t:
        return 0.01
    if "million" in t or "mn" in t:
        return 0.1
    return 1.0


def parse_detail(html: str) -> dict:
    out: dict = {}
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text)
    tables = _tables(html)

    # --- KPI-style two-column tables ---
    for t in tables:
        if t.shape[1] < 2:
            continue
        for _, r in t.iterrows():
            label, val = str(r.iloc[0]), r.iloc[1]
            for k, pat in KPI_PATTERNS.items():
                if k not in out and re.search(pat, label, re.I):
                    v = _num(val)
                    if v is not None:
                        out[k] = v

    # --- financials table: rows = items, columns = periods (or transposed) ---
    for t in tables:
        flat = " ".join(map(str, t.astype(str).values.ravel())).lower() + " " + " ".join(map(str, t.columns)).lower()
        if ("revenue" in flat or "total income" in flat) and ("profit" in flat or "pat" in flat):
            tt = t.copy()
            first = tt.columns[0]
            labels = tt[first].astype(str).str.lower()
            if not labels.str.contains("revenue|income|profit").any():   # periods in rows → transpose
                tt = tt.set_index(first).T.reset_index()
                first = tt.columns[0]
                labels = tt[first].astype(str).str.lower()
            periods = [c for c in tt.columns[1:]]
            # keep full-year columns (Mar / FY) when available, oldest → newest
            fy = [c for c in periods if re.search(r"mar|fy|31", str(c), re.I)] or periods
            ctx = text[max(0, text.lower().find("revenue") - 400): text.lower().find("revenue") + 50]
            f = _unit_factor(ctx + " " + " ".join(map(str, tt.columns)))

            def row(pat):
                m = tt[labels.str.contains(pat, regex=True)]
                if m.empty:
                    return None
                vals = [_num(m.iloc[0][c]) for c in fy]
                return [v * f if v is not None else None for v in vals]

            rev, pat_, nw, debt = row(r"revenue|total income"), row(r"profit after tax|\bpat\b|net profit|profit"), \
                row(r"net worth|networth"), row(r"borrowing|debt")
            yrs = [str(c) for c in fy]
            # most sites list newest first; detect by year numbers
            years = [int(y) for y in re.findall(r"20\d\d", " ".join(yrs))]
            newest_first = len(years) >= 2 and years[0] > years[-1]
            if newest_first:
                rev, pat_, nw, debt, yrs = [x[::-1] if x else x for x in (rev, pat_, nw, debt)] + [yrs[::-1]]
            out["fin"] = {"periods": yrs, "revenue": rev, "pat": pat_, "networth": nw, "borrowing": debt}
            break

    # --- subscription (times) ---
    for t in tables:
        flat = " ".join(map(str, t.astype(str).values.ravel())).upper() + " ".join(map(str, t.columns)).upper()
        if "QIB" in flat and ("RETAIL" in flat or "RII" in flat) and ("TOTAL" in flat):
            sub = {}
            for _, r in t.iterrows():
                lab = str(r.iloc[0]).upper()
                v = _num(r.iloc[-1]) if t.shape[1] > 1 else None
                for k, pat in (("QIB", "QIB"), ("NII", "NII|HNI"), ("Retail", "RETAIL|RII"), ("Total", "TOTAL")):
                    if re.search(pat, lab) and v is not None and k not in sub:
                        sub[k] = v
            if not sub:  # categories as columns
                last = t.iloc[-1]
                for c in t.columns:
                    cu = str(c).upper()
                    for k, pat in (("QIB", "QIB"), ("NII", "NII|HNI"), ("Retail", "RETAIL|RII"), ("Total", "TOTAL")):
                        if re.search(pat, cu) and k not in sub:
                            sub[k] = _num(last[c])
            if sub:
                out["sub"] = sub
                break

    # --- issue structure from text ---
    m = re.search(r"fresh issue[^₹\d]{0,60}₹?\s*([\d,\.]+)\s*(cr|crore|lakh)", text, re.I)
    if m:
        out["fresh_cr"] = _num(m.group(1)) * (0.01 if "lakh" in m.group(2).lower() else 1)
    m = re.search(r"offer for sale[^₹\d]{0,60}₹?\s*([\d,\.]+)\s*(cr|crore|lakh)", text, re.I)
    if m:
        out["ofs_cr"] = _num(m.group(1)) * (0.01 if "lakh" in m.group(2).lower() else 1)
    if re.search(r"fresh (issue|capital) only|entirely a fresh issue", text, re.I):
        out.setdefault("ofs_cr", 0.0)
        out["fresh_only"] = True
    if re.search(r"entirely an offer for sale|offer for sale only|pure ofs", text, re.I):
        out.setdefault("fresh_cr", 0.0)
    m = re.search(r"issue size[^₹\d]{0,40}₹?\s*([\d,\.]+)\s*(cr|crore|lakh)", text, re.I)
    if m:
        out["size_cr"] = _num(m.group(1)) * (0.01 if "lakh" in m.group(2).lower() else 1)
    m = re.search(r"lot size[^\d]{0,30}([\d,]+)\s*shares", text, re.I)
    if m:
        out["lot"] = int(_num(m.group(1)))
    if re.search(r"repay|prepay", text, re.I):
        out["debt_repayment_use"] = True
    if re.search(r"capital expenditure|capex|new (plant|facility|unit)|expansion", text, re.I):
        out["capex_use"] = True
    m = re.search(r"(?:objects? of the issue|proceeds)[^.]{0,400}", text, re.I)
    if m:
        out["objects"] = m.group(0)[:300]
    return out


# ============================================================ scoring
def _cagr(series):
    if not series:
        return None
    vals = [v for v in series if v is not None]
    if len(vals) < 2 or vals[0] <= 0 or vals[-1] <= 0:
        return None
    n = len(vals) - 1
    return 100 * ((vals[-1] / vals[0]) ** (1 / n) - 1)


def score_longterm(d: dict) -> tuple[float, dict, list[str], float]:
    """Returns (score, sub-scores, red flags, data completeness %)."""
    fin = d.get("fin") or {}
    rev_c, pat_c = _cagr(fin.get("revenue")), _cagr(fin.get("pat"))
    d["RevCAGR"], d["PATCAGR"] = rev_c, pat_c
    flags, known, total = [], 0, 0
    sub = {}

    def have(x):
        nonlocal known, total
        total += 1
        known += x is not None
        return x is not None

    # growth (20)
    g = 8
    if have(rev_c):
        g = 20 if rev_c > 25 else 15 if rev_c > 15 else 9 if rev_c > 8 else 3
        if pat_c is not None and rev_c > 0 and pat_c > 3 * rev_c and pat_c > 40:
            flags.append("profit jump far ahead of revenue (check for pre-IPO window dressing)")
            g -= 4
    revs = [v for v in (fin.get("revenue") or []) if v is not None]
    pats = [v for v in (fin.get("pat") or []) if v is not None]
    if len(pats) >= 2 and len(revs) >= 2 and pats[-2] > 0 and revs[-2] > 0:
        pj, rj = pats[-1] / pats[-2] - 1, revs[-1] / revs[-2] - 1
        if pj > 1.0 and pj > 2 * max(rj, 0.01) and not any("window" in f for f in flags):
            flags.append(f"pre-IPO profit spike: PAT +{100*pj:.0f}% vs revenue +{100*rj:.0f}% in the last year")
            g -= 3
    if pats and pats[-1] <= 0:
        flags.append("loss-making in the latest year")
        g = min(g, 3)
    sub["Growth"] = max(g, 0)

    # returns (20)
    roe = d.get("ROE") if d.get("ROE") is not None else d.get("RoNW")
    roce = d.get("ROCE")
    r = 0
    r += (12 if roe > 25 else 9 if roe > 18 else 5 if roe > 12 else 1) if have(roe) else 5
    r += (8 if roce > 25 else 6 if roce > 18 else 3 if roce > 12 else 0) if have(roce) else 3
    sub["Returns"] = r

    # balance sheet (15)
    de = d.get("DE")
    if de is None and fin.get("borrowing") and fin.get("networth"):
        b, n = fin["borrowing"][-1], fin["networth"][-1]
        de = b / n if b is not None and n else None
        d["DE"] = round(de, 2) if de is not None else None
    sub["Balance sheet"] = (15 if de < 0.3 else 11 if de < 0.7 else 7 if de < 1 else 3 if de < 2 else 0) if have(de) else 7
    if de is not None and de > 2:
        flags.append(f"high debt (D/E {de:.1f})")

    # valuation (20) — PEG on post-issue P/E vs profit growth
    pe = d.get("PE_post") or d.get("PE_pre")
    if have(pe):
        growth = pat_c if pat_c and pat_c > 0 else rev_c if rev_c and rev_c > 0 else None
        if growth:
            growth = min(growth, 35.0)   # tiny bases make CAGR explode; don't let that make P/E look cheap
        if pe <= 0:
            v = 0
        elif growth:
            peg = pe / growth
            d["PEG"] = round(peg, 2)
            v = 20 if peg < 1 else 14 if peg < 1.5 else 9 if peg < 2 else 4 if peg < 3 else 0
        else:
            v = 12 if pe < 20 else 7 if pe < 35 else 3
        if pe > 60:
            flags.append(f"rich valuation (P/E {pe:.0f})")
    else:
        v = 8
    sub["Valuation"] = v

    # business quality proxy (15) — margins, scale, platform
    q = 0
    pm, em = d.get("PAT_margin"), d.get("EBITDA_margin")
    if pm is None and fin.get("pat") and fin.get("revenue") and fin["revenue"][-1]:
        p, rv = fin["pat"][-1], fin["revenue"][-1]
        pm = 100 * p / rv if p is not None and rv else None
        d["PAT_margin"] = round(pm, 1) if pm is not None else None
    q += (5 if pm > 15 else 3 if pm > 8 else 1 if pm > 0 else 0) if have(pm) else 2
    q += (5 if em > 20 else 3 if em > 12 else 1) if have(em) else 2
    q += 3 if str(d.get("Type", "")).lower().startswith("main") else 0
    q += 2 if (d.get("size_cr") or 0) > 500 else 1 if (d.get("size_cr") or 0) > 100 else 0
    sub["Business quality"] = min(q, 15)

    # governance & issue structure (10)
    gv = 0
    fresh, ofs = d.get("fresh_cr"), d.get("ofs_cr")
    if d.get("fresh_only"):
        fresh, ofs = 1.0, 0.0
    if fresh is not None or ofs is not None:
        tot = (fresh or 0) + (ofs or 0)
        fs = 100 * (fresh or 0) / tot if tot else None
        d["Fresh%"] = round(fs) if fs is not None else None
        if fs is not None:
            gv += 5 if fs >= 75 else 3 if fs >= 40 else 0
            if fs < 25:
                flags.append("mostly offer-for-sale (existing holders cashing out)")
    else:
        gv += 2
    if d.get("capex_use"):
        gv += 2
    pp = d.get("PromoterPost")
    gv += (3 if pp >= 60 else 2 if pp >= 45 else 0) if pp is not None else 1
    sub["Governance"] = min(gv, 10)

    if str(d.get("Type", "")).lower().find("sme") >= 0 or "emerge" in str(d.get("Type", "")).lower():
        flags.append("SME: lower disclosure, lower liquidity, ₹1.2–3 lakh+ minimum")
    completeness = 100 * known / max(total, 1)
    return float(sum(sub.values())), sub, flags, round(completeness)


def score_listing(d: dict, regime_bias: str = "both") -> tuple[float, dict]:
    s = {}
    g = d.get("GMP%")
    s["GMP"] = 0 if g is None or g <= 0 else 15 if g < 5 else 30 if g < 15 else 40 if g < 30 else 45
    sub = d.get("sub") or {}
    qib, tot = sub.get("QIB"), sub.get("Total")
    ss = 0
    if qib is not None:
        ss += 25 if qib > 50 else 20 if qib > 20 else 12 if qib > 5 else 6 if qib > 1 else 0
    if tot is not None:
        ss += 10 if tot > 100 else 7 if tot > 30 else 4 if tot > 5 else 0
    s["Subscription"] = min(ss, 35) if sub else 10   # unknown before day 2-3: neutral
    s["Trend"] = 5 if d.get("Trend") == "up" else -5 if d.get("Trend") == "down" else 0
    s["Regime"] = 10 if regime_bias == "long" else -10 if regime_bias == "short" else 0
    s["SME/size"] = -5 if "sme" in str(d.get("Type", "")).lower() or "emerge" in str(d.get("Type", "")).lower() else 5
    return float(np.clip(sum(s.values()), 0, 100)), s


SERIOUS = ("window dressing", "profit spike", "loss-making", "high debt", "offer-for-sale")


def verdict(lt, lst, completeness, flags=()):
    if completeness < 40:
        return "INSUFFICIENT DATA — read the RHP"
    if any(any(k in f for k in SERIOUS) for f in flags):
        # a red flag disqualifies the long-term case until you've read the RHP and are satisfied
        if lst >= 60:
            return "LISTING GAIN ONLY (red flag — don't hold)"
        return "AVOID (red flag)"
    if lt >= 65 and lst >= 50:
        return "APPLY & HOLD (long-term + listing)"
    if lt >= 65:
        return "LONG-TERM WEALTH (ignore listing noise)"
    if lst >= 60:
        return "LISTING GAIN ONLY (sell on listing day)"
    if lt >= 50 and lst >= 40:
        return "NEUTRAL — small bid or skip"
    return "AVOID"


def allotment_odds(d: dict) -> float | None:
    r = (d.get("sub") or {}).get("Retail")
    if r is None:
        return None
    return round(100 * min(1.0, 1.0 / max(r, 1e-6)), 1)


# ============================================================ GMP reality check
def gmp_accuracy(past: pd.DataFrame) -> dict:
    if past is None or past.empty:
        return {}
    p = past.dropna(subset=["Issue", "Listing", "GMP"]).copy()
    p = p[p["Issue"] > 0]
    if p.empty:
        return {}
    p["Implied%"] = 100 * p["GMP"] / p["Issue"]
    p["Actual%"] = 100 * (p["Listing"] / p["Issue"] - 1)
    p["Error"] = p["Actual%"] - p["Implied%"]
    hit = ((p["Implied%"] > 0) == (p["Actual%"] > 0)).mean() * 100
    return {"n": int(len(p)), "median_abs_error_pp": round(float(p["Error"].abs().median()), 1),
            "within_5pp%": round(100 * (p["Error"].abs() <= 5).mean()),
            "direction_hit%": round(float(hit)), "avg_actual%": round(float(p["Actual%"].mean()), 1),
            "table": p[["IPO", "Type", "Issue", "GMP", "Implied%", "Listing", "Actual%", "Error"]].round(1)}


# ============================================================ manual overrides
def load_manual() -> dict[str, dict]:
    if not MANUAL.exists():
        return {}
    m = pd.read_csv(MANUAL).dropna(how="all")
    out = {}
    for _, r in m.iterrows():
        d = {k: v for k, v in r.items() if pd.notna(v) and k != "IPO"}
        fin = {}
        for k in ("revenue", "pat", "networth", "borrowing"):
            if k in d:
                fin[k] = [float(x) for x in str(d.pop(k)).split("|")]
        if fin:
            d["fin"] = fin
        sub = {k: float(d.pop("sub_" + k)) for k in ("QIB", "NII", "Retail", "Total") if "sub_" + k in d}
        if sub:
            d["sub"] = sub
        out[_norm(r["IPO"])] = d
    return out


# ============================================================ pipeline
def run(cfg: dict, regime_bias: str = "both", offline: bool = False, max_details: int = 25) -> dict:
    st = IPOStore(cfg["data"].get("cache_dir", "data"), offline=offline)
    html = st.gmp_page()
    source_note = None
    if not html and not offline and Path("state/ipo_gmp.csv").exists():
        # Fallback: the cloud refresh copies the live GMP table here (same columns as ipowatch's table).
        try:
            g = pd.read_csv("state/ipo_gmp.csv", dtype=str).fillna("")
            html = g.to_html(index=False)
            source_note = "GMP table from state/ipo_gmp.csv (ipowatch.in unreachable); company financials only from ipo_manual.csv."
            print("  · " + source_note)
        except Exception as e:
            print(f"  ! bad state/ipo_gmp.csv: {e}")
    if not html:
        return {"live": pd.DataFrame(), "error": "GMP page unavailable (offline or blocked)."}
    live, past = parse_gmp_list(html)
    if live.empty:
        return {"live": live, "error": "Could not parse the GMP table — site layout may have changed; use ipo_manual.csv."}
    today = datetime.now().date()
    keep = live[live["Status"].astype(str).str.contains("open|upcoming|closed", case=False, na=False)].copy()
    # closed only if closed within last 5 days (allotment/listing still pending)
    keep = keep[~((keep["Status"].str.contains("closed", case=False)) &
                  (keep["Close"].apply(lambda c: c is not None and (today - c).days > 5)))]
    manual = load_manual()
    rows, details = [], {}
    for i, r in keep.reset_index(drop=True).iterrows():
        d = r.to_dict()
        if d.get("url") and str(d["url"]).startswith("/"):          # ipowatch now uses relative links
            from urllib.parse import urljoin
            d["url"] = urljoin(GMP_URL, d["url"])
        if i < max_details and d.get("url") and str(d["url"]).startswith("http"):
            page = st.detail_page(d["url"])
            if page:
                d.update(parse_detail(page))
        d.update(manual.get(_norm(d["IPO"]), {}))
        if d.get("PriceHi") and d.get("lot"):
            sme = any(x in str(d.get("Type", "")).lower() for x in ("sme", "emerge"))
            d["MinAmount"] = d["PriceHi"] * d["lot"] * (2 if sme else 1)   # SME retail minimum is 2 lots
        lt, lt_sub, flags, comp = score_longterm(d)
        ls, ls_sub = score_listing(d, regime_bias)
        d.update({"LT": lt, "LTsub": lt_sub, "List": ls, "Listsub": ls_sub, "Flags": flags,
                  "Data%": comp, "Verdict": verdict(lt, ls, comp, flags), "Allot%": allotment_odds(d)})
        if d.get("MinAmount") and d.get("GMP%") is not None and d.get("Allot%") is not None:
            d["EV₹"] = round(d["MinAmount"] * d["GMP%"] / 100 * d["Allot%"] / 100)
        rows.append(d)
        details[d["IPO"]] = d
    df = pd.DataFrame(rows)
    acc = gmp_accuracy(past)
    if len(df):
        df["_s"] = df["Status"].str.lower().map(lambda s: 0 if "open" in s else 1 if "upcoming" in s else 2)
        df = df.sort_values(["_s", "LT"], ascending=[True, False]).drop(columns="_s")
    return {"live": df, "past": past, "accuracy": acc, "details": details,
            "closing_today": [d["IPO"] for d in rows if d.get("Close") == today]}


def summary_table(res: dict) -> pd.DataFrame:
    df = res.get("live")
    if df is None or df.empty:
        return pd.DataFrame()
    t = pd.DataFrame({
        "IPO": df["IPO"], "Type": df["Type"], "Status": df["Status"],
        "Dates": [f"{o:%d %b}–{c:%d %b}" if o and c else "—" for o, c in zip(df["Open"], df["Close"])],
        "Price ₹": [f"{lo:.0f}–{hi:.0f}" if lo and hi else "—" for lo, hi in zip(df["PriceLo"], df["PriceHi"])],
        "GMP ₹": df["GMP"], "GMP%": df["GMP%"],
        "Sub (x)": [((s or {}).get("Total") if isinstance(s, dict) else None) for s in df.get("sub", [None] * len(df))],
        "Rev CAGR%": df.get("RevCAGR"), "ROE%": df.get("ROE"), "D/E": df.get("DE"),
        "P/E": [a if a is not None and not pd.isna(a) else b for a, b in zip(df.get("PE_post", [None] * len(df)), df.get("PE_pre", [None] * len(df)))],
        "LT score": df["LT"], "Listing score": df["List"], "Data%": df["Data%"],
        "Allot%": df["Allot%"], "Verdict": df["Verdict"], "Red flags": ["; ".join(f) for f in df["Flags"]],
    })
    for c in ("Rev CAGR%", "ROE%", "D/E", "P/E"):
        t[c] = pd.to_numeric(t[c], errors="coerce").round(1)
    return t
