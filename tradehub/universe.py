"""Stock universes and sector mapping.

Lists are a snapshot; refresh the F&O list from NSE when lots change
(https://www.nseindia.com/products-services/equity-derivatives-list-underlyings-information)
using `python run.py refresh-universe` (pulls NSE's live list when reachable).
"""

# sector -> stocks (NSE symbols). Covers large & liquid mid caps, most are in F&O.
SECTORS = {
    "Banks": ["HDFCBANK", "ICICIBANK", "SBIN", "KOTAKBANK", "AXISBANK", "INDUSINDBK", "BANKBARODA",
              "PNB", "CANBK", "IDFCFIRSTB", "FEDERALBNK", "AUBANK", "BANDHANBNK", "UNIONBANK", "INDIANB",
              "BANKINDIA", "MAHABANK"],
    "Financials": ["BAJFINANCE", "BAJAJFINSV", "SHRIRAMFIN", "CHOLAFIN", "MUTHOOTFIN", "PFC", "RECLTD",
                   "LICHSGFIN", "MANAPPURAM", "SBICARD", "HDFCLIFE", "SBILIFE", "ICICIPRULI", "ICICIGI",
                   "LICI", "JIOFIN", "ANGELONE", "BSE", "MCX", "CDSL", "HDFCAMC", "POLICYBZR", "IRFC",
                   "IIFL", "PAYTM"],
    "IT": ["TCS", "INFY", "HCLTECH", "WIPRO", "TECHM", "LTIM", "PERSISTENT", "COFORGE", "MPHASIS",
           "OFSS", "KPITTECH", "TATAELXSI", "CYIENT", "LTTS"],
    "Auto": ["MARUTI", "M&M", "TATAMOTORS", "BAJAJ-AUTO", "EICHERMOT", "HEROMOTOCO", "TVSMOTOR",
             "ASHOKLEY", "BHARATFORG", "MOTHERSON", "BOSCHLTD", "EXIDEIND", "TIINDIA", "SONACOMS", "UNOMINDA"],
    "FMCG": ["HINDUNILVR", "ITC", "NESTLEIND", "BRITANNIA", "DABUR", "MARICO", "GODREJCP", "COLPAL",
             "TATACONSUM", "VBL", "UNITDSPR", "PATANJALI"],
    "Pharma": ["SUNPHARMA", "DRREDDY", "CIPLA", "DIVISLAB", "LUPIN", "AUROPHARMA", "ZYDUSLIFE", "TORNTPHARM",
               "ALKEM", "BIOCON", "GLENMARK", "LAURUSLABS", "MANKIND", "APOLLOHOSP", "MAXHEALTH", "FORTIS"],
    "Metals": ["TATASTEEL", "JSWSTEEL", "HINDALCO", "VEDL", "SAIL", "NMDC", "JINDALSTEL", "NATIONALUM",
               "HINDZINC", "HINDCOPPER", "COALINDIA", "APLAPOLLO"],
    "Energy": ["RELIANCE", "ONGC", "IOC", "BPCL", "HINDPETRO", "GAIL", "NTPC", "POWERGRID", "TATAPOWER",
               "ADANIGREEN", "ADANIENSOL", "NHPC", "JSWENERGY", "OIL", "PETRONET", "IGL", "SUZLON", "TORNTPOWER"],
    "Capital Goods": ["LT", "SIEMENS", "ABB", "BHEL", "BEL", "HAL", "CGPOWER", "CUMMINSIND", "POLYCAB",
                      "KEI", "HAVELLS", "MAZDOCK", "BDL", "SOLARINDS", "DIXON", "KAYNES", "PGEL"],
    "Consumer": ["TITAN", "ASIANPAINT", "TRENT", "DMART", "PIDILITIND", "BERGEPAINT", "VOLTAS", "BLUESTARCO",
                 "PAGEIND", "KALYANKJIL", "ETERNAL", "NYKAA", "INDHOTEL", "JUBLFOOD", "IRCTC", "INDIGO"],
    "Realty & Infra": ["DLF", "GODREJPROP", "OBEROIRLTY", "PRESTIGE", "LODHA", "PHOENIXLTD", "ADANIPORTS",
                       "ADANIENT", "GMRAIRPORT", "CONCOR"],
    "Cement & Chem": ["ULTRACEMCO", "GRASIM", "SHREECEM", "AMBUJACEM", "DALBHARAT", "JKCEMENT", "UPL",
                      "PIIND", "SRF", "DEEPAKNTR", "TATACHEM", "ASTRAL", "SUPREMEIND"],
    "Telecom & Media": ["BHARTIARTL", "IDEA", "INDUSTOWER", "TATACOMM", "NAUKRI", "SUNTV", "ZEEL"],
}

SYMBOL_TO_SECTOR = {s: sec for sec, syms in SECTORS.items() for s in syms}

# NSE sectoral indices (Yahoo tickers) for sector rotation
SECTOR_INDICES = {
    "Nifty Bank": "^NSEBANK",
    "Nifty IT": "^CNXIT",
    "Nifty Auto": "^CNXAUTO",
    "Nifty FMCG": "^CNXFMCG",
    "Nifty Pharma": "^CNXPHARMA",
    "Nifty Metal": "^CNXMETAL",
    "Nifty Energy": "^CNXENERGY",
    "Nifty Realty": "^CNXREALTY",
    "Nifty PSU Bank": "^CNXPSUBANK",
    "Nifty Media": "^CNXMEDIA",
    "Nifty Infra": "^CNXINFRA",
    "Nifty Fin Service": "NIFTY_FIN_SERVICE.NS",
}

BENCHMARKS = {"NIFTY 50": "^NSEI", "BANK NIFTY": "^NSEBANK", "INDIA VIX": "^INDIAVIX",
              "NIFTY MIDCAP 100": "NIFTY_MIDCAP_100.NS", "SENSEX": "^BSESN"}

GLOBAL = {"S&P 500": "^GSPC", "Nasdaq": "^IXIC", "Nikkei": "^N225", "Hang Seng": "^HSI",
          "Brent": "BZ=F", "Gold": "GC=F", "USD/INR": "INR=X", "US 10Y": "^TNX", "Dollar Index": "DX-Y.NYB"}


def all_symbols():
    out = []
    for syms in SECTORS.values():
        for s in syms:
            if s not in out:
                out.append(s)
    return out


def get_universe(cfg):
    name = cfg["universe"].get("name", "fno")
    if name == "custom" and cfg["universe"].get("custom"):
        return list(cfg["universe"]["custom"])
    return all_symbols()


def yahoo(symbol: str) -> str:
    """NSE symbol -> Yahoo ticker."""
    if symbol.startswith("^") or "." in symbol or "=" in symbol or symbol.endswith("-USD"):
        return symbol
    return f"{symbol}.NS"
