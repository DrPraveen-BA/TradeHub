"""Technical indicators (pure pandas, no TA-Lib needed).

Each function takes an OHLCV DataFrame (Open, High, Low, Close, Volume) and returns a Series.
`enrich()` adds every column the scanners use.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def true_range(df):
    pc = df["Close"].shift()
    return pd.concat([df["High"] - df["Low"], (df["High"] - pc).abs(), (df["Low"] - pc).abs()], axis=1).max(axis=1)


def atr(df, n: int = 14):
    return true_range(df).ewm(alpha=1 / n, adjust=False).mean()


def macd(close, fast=12, slow=26, signal=9):
    line = ema(close, fast) - ema(close, slow)
    sig = ema(line, signal)
    return line, sig, line - sig


def adx(df, n: int = 14):
    up = df["High"].diff()
    dn = -df["Low"].diff()
    plus_dm = np.where((up > dn) & (up > 0), up, 0.0)
    minus_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = atr(df, n)
    pdi = 100 * pd.Series(plus_dm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / tr
    mdi = 100 * pd.Series(minus_dm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / tr
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean().fillna(0), pdi.fillna(0), mdi.fillna(0)


def supertrend(df, n: int = 10, mult: float = 3.0):
    """Returns (supertrend line, direction +1/-1)."""
    a = atr(df, n)
    hl2 = (df["High"] + df["Low"]) / 2
    bu = (hl2 + mult * a).values
    bl = (hl2 - mult * a).values
    close = df["Close"].values
    fu, fl = bu.copy(), bl.copy()
    st = np.zeros(len(df))
    direction = np.ones(len(df))
    for i in range(1, len(df)):
        fu[i] = bu[i] if (bu[i] < fu[i - 1] or close[i - 1] > fu[i - 1]) else fu[i - 1]
        fl[i] = bl[i] if (bl[i] > fl[i - 1] or close[i - 1] < fl[i - 1]) else fl[i - 1]
        if direction[i - 1] == -1 and close[i] > fu[i]:
            direction[i] = 1
        elif direction[i - 1] == 1 and close[i] < fl[i]:
            direction[i] = -1
        else:
            direction[i] = direction[i - 1]
        st[i] = fl[i] if direction[i] == 1 else fu[i]
    return pd.Series(st, index=df.index), pd.Series(direction, index=df.index)


def bollinger(close, n=20, k=2.0):
    m = sma(close, n)
    sd = close.rolling(n).std()
    return m + k * sd, m, m - k * sd


def pivots_cpr(prev_high, prev_low, prev_close):
    """Classic floor pivots + Central Pivot Range for the next session."""
    p = (prev_high + prev_low + prev_close) / 3
    bc = (prev_high + prev_low) / 2
    tc = 2 * p - bc
    return {
        "P": p, "TC": max(tc, bc), "BC": min(tc, bc),
        "R1": 2 * p - prev_low, "S1": 2 * p - prev_high,
        "R2": p + (prev_high - prev_low), "S2": p - (prev_high - prev_low),
    }


def enrich(df: pd.DataFrame, bench: pd.Series | None = None) -> pd.DataFrame:
    d = df.copy()
    c = d["Close"]
    for n in (9, 20, 50, 200):
        d[f"EMA{n}"] = ema(c, n)
    d["RSI"] = rsi(c)
    d["ATR"] = atr(d)
    d["ATR%"] = 100 * d["ATR"] / c
    d["MACD"], d["MACDsig"], d["MACDhist"] = macd(c)
    d["ADX"], d["+DI"], d["-DI"] = adx(d)
    d["ST"], d["STdir"] = supertrend(d)
    d["BBU"], d["BBM"], d["BBL"] = bollinger(c)
    d["BBW"] = (d["BBU"] - d["BBL"]) / d["BBM"]
    d["VolAvg20"] = d["Volume"].rolling(20).mean()
    d["RelVol"] = d["Volume"] / d["VolAvg20"]
    d["TurnoverCr"] = (c * d["Volume"]).rolling(20).mean() / 1e7
    d["Hi20"] = d["High"].rolling(20).max().shift(1)
    d["Lo20"] = d["Low"].rolling(20).min().shift(1)
    d["Hi52"] = d["High"].rolling(250, min_periods=120).max()
    d["Lo52"] = d["Low"].rolling(250, min_periods=120).min()
    d["Ret1"] = c.pct_change() * 100
    d["Ret5"] = c.pct_change(5) * 100
    d["Ret20"] = c.pct_change(20) * 100
    d["Ret60"] = c.pct_change(60) * 100
    d["Ret120"] = c.pct_change(120) * 100
    rng = d["High"] - d["Low"]
    d["NR7"] = rng == rng.rolling(7).min()
    d["InsideDay"] = (d["High"] < d["High"].shift()) & (d["Low"] > d["Low"].shift())
    d["Gap%"] = 100 * (d["Open"] / c.shift() - 1)
    if bench is not None:
        b = bench.reindex(d.index).ffill()
        rs = c / b
        d["RS"] = rs
        d["RS55"] = 100 * (rs / rs.shift(55) - 1)   # relative strength vs Nifty over ~quarter
    return d


# ---------------------------------------------------------------- extra indicators
def stochastic(df, k=14, d=3):
    lo, hi = df["Low"].rolling(k).min(), df["High"].rolling(k).max()
    kk = 100 * (df["Close"] - lo) / (hi - lo).replace(0, np.nan)
    return kk.fillna(50), kk.rolling(d).mean().fillna(50)


def cci(df, n=20):
    tp = (df["High"] + df["Low"] + df["Close"]) / 3
    md = tp.rolling(n).apply(lambda x: np.mean(np.abs(x - x.mean())), raw=True)
    return ((tp - tp.rolling(n).mean()) / (0.015 * md.replace(0, np.nan))).fillna(0)


def mfi(df, n=14):
    tp = (df["High"] + df["Low"] + df["Close"]) / 3
    mf = tp * df["Volume"]
    pos = mf.where(tp > tp.shift(), 0).rolling(n).sum()
    neg = mf.where(tp < tp.shift(), 0).rolling(n).sum()
    return (100 - 100 / (1 + pos / neg.replace(0, np.nan))).fillna(50)


def obv(df):
    return (np.sign(df["Close"].diff()).fillna(0) * df["Volume"]).cumsum()


def ichimoku(df):
    h, l = df["High"], df["Low"]
    tenkan = (h.rolling(9).max() + l.rolling(9).min()) / 2
    kijun = (h.rolling(26).max() + l.rolling(26).min()) / 2
    span_a = ((tenkan + kijun) / 2).shift(26)
    span_b = ((h.rolling(52).max() + l.rolling(52).min()) / 2).shift(26)
    return tenkan, kijun, span_a, span_b


def keltner(df, n=20, mult=1.5):
    m = ema(df["Close"], n)
    a = atr(df, n)
    return m + mult * a, m, m - mult * a


def psar(df, step=0.02, max_step=0.2):
    h, l = df["High"].values, df["Low"].values
    out = np.zeros(len(df))
    bull, af, ep = True, step, h[0]
    sar = l[0]
    for i in range(1, len(df)):
        sar = sar + af * (ep - sar)
        if bull:
            sar = min(sar, l[i - 1], l[i - 2] if i > 1 else l[i - 1])
            if l[i] < sar:
                bull, sar, ep, af = False, ep, l[i], step
            elif h[i] > ep:
                ep, af = h[i], min(af + step, max_step)
        else:
            sar = max(sar, h[i - 1], h[i - 2] if i > 1 else h[i - 1])
            if h[i] > sar:
                bull, sar, ep, af = True, ep, h[i], step
            elif l[i] < ep:
                ep, af = l[i], min(af + step, max_step)
        out[i] = sar
    return pd.Series(out, index=df.index)


def vwap(df):
    """Session VWAP for intraday frames (resets each day)."""
    tp = (df["High"] + df["Low"] + df["Close"]) / 3
    day = df.index.date
    pv = (tp * df["Volume"]).groupby(day).cumsum()
    vv = df["Volume"].groupby(day).cumsum()
    return pv / vv.replace(0, np.nan)


def enrich_plus(d: pd.DataFrame) -> pd.DataFrame:
    """Adds the extended indicator set on top of enrich()."""
    d = d.copy()
    d["StochK"], d["StochD"] = stochastic(d)
    d["CCI"] = cci(d)
    d["MFI"] = mfi(d)
    d["OBV"] = obv(d)
    d["OBVslope"] = d["OBV"].diff(10)
    d["Tenkan"], d["Kijun"], d["SpanA"], d["SpanB"] = ichimoku(d)
    d["KCU"], d["KCM"], d["KCL"] = keltner(d)
    d["Squeeze"] = (d["BBU"] < d["KCU"]) & (d["BBL"] > d["KCL"])   # TTM-style squeeze
    d["PSAR"] = psar(d)
    d["Don20H"] = d["High"].rolling(20).max()
    d["Don20L"] = d["Low"].rolling(20).min()
    d["Don55H"] = d["High"].rolling(55).max()
    d["Don55L"] = d["Low"].rolling(55).min()
    return d
