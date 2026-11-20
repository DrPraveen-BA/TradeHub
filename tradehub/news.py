"""News aggregation + lightweight sentiment + ticker tagging.

Uses a finance-tuned word list (inspired by Loughran-McDonald) — no API keys, runs offline.
For better accuracy, `pip install vaderSentiment` and it will be blended in automatically.
"""
from __future__ import annotations

import re

from .universe import all_symbols

POS = {"surge", "surges", "jump", "jumps", "rally", "rallies", "gain", "gains", "soar", "beat", "beats",
       "record", "upgrade", "upgrades", "outperform", "buy", "bullish", "profit", "growth", "order", "orders",
       "wins", "win", "approval", "approved", "expansion", "raises", "strong", "robust", "dividend", "bonus",
       "buyback", "inflow", "inflows", "high", "highs", "rebound", "recovers", "positive", "acquire", "contract"}
NEG = {"fall", "falls", "drop", "drops", "plunge", "plunges", "slump", "crash", "loss", "losses", "miss",
       "misses", "downgrade", "downgrades", "underperform", "sell", "bearish", "weak", "decline", "declines",
       "probe", "penalty", "fraud", "raid", "default", "resigns", "outflow", "outflows", "cut", "cuts", "hike",
       "inflation", "war", "tariff", "ban", "lows", "selloff", "sell-off", "concern", "concerns", "risk", "slowdown"}

ALIASES = {"RELIANCE": ["reliance"], "TCS": ["tcs", "tata consultancy"], "INFY": ["infosys"],
           "HDFCBANK": ["hdfc bank"], "ICICIBANK": ["icici bank"], "SBIN": ["sbi", "state bank"],
           "AXISBANK": ["axis bank"], "KOTAKBANK": ["kotak"], "BHARTIARTL": ["airtel", "bharti"],
           "MARUTI": ["maruti"], "M&M": ["mahindra & mahindra", "m&m"], "TATAMOTORS": ["tata motors"],
           "TATASTEEL": ["tata steel"], "ITC": ["itc"], "LT": ["larsen", "l&t"], "HINDUNILVR": ["hul", "hindustan unilever"],
           "BAJFINANCE": ["bajaj finance"], "ADANIENT": ["adani enterprises"], "SUNPHARMA": ["sun pharma"],
           "WIPRO": ["wipro"], "HCLTECH": ["hcltech", "hcl tech"], "TITAN": ["titan"], "ETERNAL": ["eternal", "zomato"],
           "APOLLOHOSP": ["apollo hospitals"], "MAXHEALTH": ["max healthcare"], "HAL": ["hal ", "hindustan aeronautics"],
           "BEL": ["bharat electronics"], "NTPC": ["ntpc"], "ONGC": ["ongc"], "COALINDIA": ["coal india"]}

MACRO = ["rbi", "repo", "inflation", "cpi", "gdp", "fed", "fii", "fpi", "crude", "rupee", "budget", "sebi",
         "tariff", "bond yield", "vix", "ipo", "monsoon", "gst"]


def score_text(t: str) -> float:
    words = re.findall(r"[a-z\-]+", t.lower())
    p = sum(w in POS for w in words)
    n = sum(w in NEG for w in words)
    s = (p - n) / max(p + n, 1)
    try:
        from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
        s = 0.5 * s + 0.5 * SentimentIntensityAnalyzer().polarity_scores(t)["compound"]
    except Exception:
        pass
    return round(s, 2)


def tag_tickers(t: str) -> list[str]:
    low = f" {t.lower()} "
    found = [s for s, names in ALIASES.items() if any(n in low for n in names)]
    for s in all_symbols():
        if len(s) > 3 and re.search(rf"\b{re.escape(s.lower())}\b", low) and s not in found:
            found.append(s)
    return found


def process(items: list[dict]) -> list[dict]:
    seen, out = set(), []
    for it in items:
        key = it["title"][:80].lower()
        if key in seen or not it["title"]:
            continue
        seen.add(key)
        text = f"{it['title']} {it.get('summary', '')}"
        it["sentiment"] = score_text(text)
        it["tickers"] = tag_tickers(text)
        it["macro"] = [m for m in MACRO if m in text.lower()]
        out.append(it)
    out.sort(key=lambda x: (len(x["tickers"]) > 0 or len(x["macro"]) > 0, abs(x["sentiment"])), reverse=True)
    return out


def ticker_sentiment(items: list[dict]) -> dict[str, float]:
    agg: dict[str, list] = {}
    for it in items:
        for t in it["tickers"]:
            agg.setdefault(t, []).append(it["sentiment"])
    return {k: round(sum(v) / len(v), 2) for k, v in agg.items()}
