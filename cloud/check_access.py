"""Checks that every data source TradeHub needs is reachable from this machine; prints the blocked hosts."""
import sys
import requests

HOSTS = {
    "query1.finance.yahoo.com": "prices (all tabs)", "query2.finance.yahoo.com": "prices", "fc.yahoo.com": "Yahoo cookie",
    "www.nseindia.com": "FII/DII, option chain, holidays", "nsearchives.nseindia.com": "F&O bhavcopy / OI",
    "archives.nseindia.com": "F&O lot sizes", "api.coingecko.com": "crypto", "api.llama.fi": "crypto usage",
    "api.alternative.me": "crypto fear & greed", "www.cftc.gov": "commodity COT", "news.google.com": "news",
    "ipowatch.in": "IPO GMP", "www.nseindia.in": "NSE API (www.nseindia.com redirects here)", "www.moneycontrol.com": "news", "economictimes.indiatimes.com": "news",
    "www.livemint.com": "news", "www.business-standard.com": "news",
}
blocked = []
for h, why in HOSTS.items():
    try:
        requests.get(f"https://{h}/", timeout=12, allow_redirects=False, stream=True,
                     headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124 Safari/537.36"}).close()
    except Exception:
        blocked.append((h, why))
if blocked:
    print("BLOCKED HOSTS (add them under Settings > Capabilities > allowed domains):")
    for h, why in blocked:
        print(f"  {h:32s} {why}")
critical = {"query1.finance.yahoo.com", "query2.finance.yahoo.com"}
if critical & {h for h, _ in blocked}:
    print("Prices are unreachable — refresh aborted (nothing published, the page will show its data as old).")
    sys.exit(2)
print("Data access OK" + (f" ({len(blocked)} optional sources blocked)" if blocked else ""))
