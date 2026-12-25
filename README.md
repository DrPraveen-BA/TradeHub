# TradeHub — one-stop NSE trading & investing system

TradeHub runs on your own computer. Every day it pulls market data and writes **one HTML dashboard**
(`reports/latest.html`) with everything you need to decide what to trade:

| Tab | What it answers |
|---|---|
| **Best ideas** | One page with the top intraday, swing, futures, options, long-term and IPO ideas — each with score, confidence, entry/stop/targets and the reasons — plus your portfolio P&L and exit signals |
| **Charts** | Interactive candlestick chart for every idea, holding, index and watchlist stock: EMA 20/50/200, Bollinger, Supertrend, Parabolic SAR, candlestick-pattern markers, swing entry/stop/target lines, volume, RSI, MACD, hover crosshair; side panel with intraday / swing / long-term verdicts, performance vs Nifty, drawdown, volatility, and the 12 strategy votes |
| **Overview** | Is the market bullish or bearish? (regime score from trend, momentum, breadth, VIX, FII/DII flows), how much to risk today, Nifty levels, global cues, event calendar, auto-written game plan |
| **Sectors** | Which sectors are leading / improving / weakening / lagging vs Nifty (relative rotation graph) |
| **Bullish / Bearish** | Trend score −100…+100 for every stock, with the reasons |
| **Swing** | 2–15 day setups (volume breakout, pullback to 20EMA, VCP squeeze, 52w-high breakout, breakdowns, failed rallies, oversold bounce) with entry, stop, target and quantity |
| **Intraday** | Next-session watchlist: high-ATR liquid names with NR7 / inside-day / narrow CPR, PDH/PDL, pivots, plan |
| **F&O build-up** | **Futures trade ideas** first (OI positioning × multi-strategy price score × sector × regime, with lot size, risk per lot, lots you can afford, estimated margin, basis and rollover), then | Long build-up, short build-up, short covering, long unwinding from the NSE F&O bhavcopy, plus the F&O ban list |
| **Options** | Nifty/Bank Nifty/FinNifty PCR, max pain, call/put OI walls, ATM IV, expected move, defined-risk strategy ideas |
| **IPOs** | Every open, upcoming and just-closed mainboard + SME IPO: grey-market premium (GMP) and trend, price band, dates, subscription (QIB/NII/retail), restated financials and CAGR, ROE/ROCE, debt, P/E and PEG, fresh issue vs OFS, red flags (pre-IPO profit spikes, loss-making, mostly-OFS, high debt). Two scores — long-term wealth and listing gain — and a verdict: APPLY & HOLD / LONG-TERM WEALTH / LISTING GAIN ONLY / AVOID. Also allotment odds, expected value per application, and a "GMP reality check" comparing past GMPs with actual listings |
| **Commodities** | Gold, silver, crude (WTI/Brent), natural gas, copper, aluminium, platinum, palladium, cotton, wheat, corn, soybeans, sugar, coffee: 12-strategy technical verdict, CFTC "smart money" positioning (managed-money net long, 1-year percentile, 4-week change), 48-hour news sentiment, dollar/yield drivers, INR parity price and MCX tradeability → score and verdict |
| **Forex** | The pairs Indian residents may legally trade (USD/INR, EUR/INR, GBP/INR, JPY/INR, EUR/USD, GBP/USD, USD/JPY on NSE/BSE/MSE): technical verdict, news, crude/dollar drivers for the rupee, NSE lot size, risk per lot in ₹ and lots at your risk |
| **Crypto** | Top 250 coins (stablecoins and wrapped tokens excluded): performing well, weak/avoid, emerging (rank 100–500 with real usage), newly listed, trending; score from momentum vs BTC, trend, liquidity, fundamentals (protocol fees → price-to-fees, TVL trend from DefiLlama) and tokenomics (float, FDV dilution) with red flags; 12-strategy verdicts for the 20 largest; market cap, BTC dominance, Fear & Greed |
| **Long-term** | Multi-factor ranking (quality, growth, value, momentum) with red flags |
| **News** | Indian market headlines, sentiment-scored and tagged to stocks/macro themes |
| **Backtests** | Win rate, expectancy (R), profit factor, drawdown of every swing rule on your universe |
| **Journal** | Your logged trades analysed by setup and weekday |
| **Playbook** | Daily routine, risk rules, SEBI algo compliance, how to read each signal, references |

## Your daily home page

Every `daily` / `premarket` run also builds `reports/site/index.html`, a home page that opens first. It shows:
- the day's verdict and the market "kolam": five rings for trend, momentum, breadth, volatility and flows
- the Nifty chart with support and resistance
- today's plays (intraday, swing, futures, index options, long-term)
- the sector heat map, the calendar, open IPOs, commodities, forex, crypto mood and headlines

If critical data is stale, the page says so and hides the plays. Set `report.home_page_first: false` to open the full dashboard first instead.

## Refreshing in the cloud (phone link updates by itself)

A scheduled task can rebuild TradeHub every weekday and republish both pages: the home page and the full dashboard with all its tabs.
It runs `bash cloud/refresh.sh premarket` at 8:05 AM and `bash cloud/refresh.sh daily` at 6:50 PM.

It needs two things:
1. The code on GitHub.
2. These data hosts allowed for Claude's cloud. On claude.ai, go to Settings > Capabilities > allowed domains:
   - query1.finance.yahoo.com, query2.finance.yahoo.com, fc.yahoo.com
   - www.nseindia.com, nsearchives.nseindia.com, archives.nseindia.com
   - api.coingecko.com, api.llama.fi, api.alternative.me, www.cftc.gov
   - news.google.com, www.ipowatch.in, www.moneycontrol.com, economictimes.indiatimes.com, www.livemint.com, www.business-standard.com

`python cloud/check_access.py` lists any host that is still blocked.
If prices are unreachable, nothing is published, and the page itself warns that its data is old instead of showing stale ideas.

## Keys stay out of git

Put API keys and tokens in `config.local.yaml` (copy `config.local.example.yaml`); it overrides `config.yaml` and is git-ignored.

## Setup (15 minutes, once)

1. Install Python 3.10+ (python.org — tick "Add to PATH" on Windows).
2. Unzip this folder somewhere permanent, e.g. `C:\tradehub` or `~/tradehub`.
3. Open a terminal in that folder:
   ```
   pip install -r requirements.txt
   python run.py demo        # offline test on synthetic data — confirms everything works
   python run.py daily       # first real run (~3–6 min; later runs are cached)
   python run.py backtest    # tests every rule on ~6 years of data
   ```
4. Edit `config.yaml`: your capital, risk per trade, universe.
5. Automate it: Windows → double-click `schedule_windows.bat`; Mac/Linux → see `schedule_cron.txt`.

## Always-current data (no stale suggestions)

- TradeHub works out the latest NSE session from NSE's holiday calendar (`holidays.csv` is an editable fallback).
- Every source is stamped and checked: prices must include the latest session, the F&O bhavcopy and option chain must be
  from it, FII/DII within the last sessions, IPO GMP recent, news under 48 hours, crypto within a day, forex/commodities
  within the trading week. A green banner at the top of every tab shows each source's date.
- Caches are never reused across sessions; if cached prices are behind, TradeHub forces a fresh download.
- If prices still aren't current, the banner turns red, intraday/swing/futures ideas are withheld, phone alerts send a
  "data is stale" notice instead of trades, and the live scanner refreshes its daily context before alerting.
- Schedule (`schedule_windows.bat`): 8:00 pre-market, 9:14 live scanner, 12:31 midday refresh, 18:45 full run every day
  (weekends too, for crypto), Saturday backtests.

## The decision engine (how ideas are picked)

Twelve independent strategies vote on every stock: EMA trend stack + ADX, Turtle Donchian 20/55 breakout,
Supertrend + Parabolic SAR, Ichimoku cloud, momentum (RSI/MACD), mean reversion (RSI/Bollinger), TTM-style
volatility squeeze, volume & money flow (OBV/MFI), relative strength vs Nifty, candlestick patterns at key levels
(engulfing, hammer, shooting star, morning/evening star, piercing/dark cloud, marubozu, three soldiers/crows…),
Minervini's trend template, and stochastic + CCI timing. Votes are weighted by the stock's own regime (trend
strategies count more when ADX > 25, mean reversion when ADX < 18) and by horizon (intraday, swing, long-term),
then nudged by the market regime. Long-term also blends in the fundamentals score. You get a score (−100…+100),
an action, a confidence % and concrete levels. No method wins every trade — the edge comes from acting only when
most lenses agree, sizing by risk, and cutting losers fast.

## Phone alerts

1. Install the free **ntfy** app (Android / iOS) and subscribe to a topic name only you know, e.g. `tradehub-praveen-7x9k2`.
2. Put that name in `config.yaml → alerts.ntfy_topic` (Telegram also works). Run `python run.py alert-test`.
3. `python run.py daily`/`premarket` pushes only high-conviction items (thresholds in `alerts.rules`):
   swing and futures ideas, intraday watch names, options ideas when the regime is strong, IPOs worth applying to
   (urgent priority on closing day), and exit signals / broken stops for holdings in `portfolio.csv`.
4. **All-day live scanner:** `python run.py watch` (auto-starts at 9:14 if you ran `schedule_windows.bat`) scans the
   WHOLE F&O list every 5 minutes from 9:30 to 14:45 and pings your phone the moment a strong intraday, futures or
   index-options setup appears:
   - triggers: previous-day high/low break, 15-minute opening-range break, VWAP pullback-hold/rejection;
   - score (0–100): trigger 25 · 5-min trend (EMA 9/21 + Supertrend) 20 · volume 20 · agreement with the stock's
     daily trend 20 · market session (Nifty vs VWAP) 15 · +10 when live NSE OI confirms build-up; penalties for
     chasing, overextended RSI or late entries. Only ≥ 75 alerts (≥ 85 marked urgent) — tune in `config.yaml → live`;
   - every alert is ready to execute: entry (with a max chase price), stop, T1/T2, cash MIS quantity for your risk,
     the futures version (lot, risk per lot, lots you can afford, margin estimate) and, for Nifty/Bank Nifty, a
     bull-call / bear-put spread with live premiums, max loss/profit per lot and lots; buttons open the chart and Kite;
   - also: stop-near / target-hit alerts for holdings in `portfolio.csv`;
   - safety: 45-min cooldown per stock, max 12 alerts a day, no new entries after 14:45, F&O-ban stocks skipped.
   With free Yahoo data alerts are ~15 min delayed (they say so). For true real-time alerts set `data.source: kite`.
Each alert fires once per day per idea.

## Daily commands

```
python run.py premarket   # 8:00 AM — regime, levels, news (fast)
python run.py opening     # 9:21 AM — Open=High / Open=Low scan
python run.py ipo         # IPO research table in the terminal + reports/ipos.csv (full detail in the dashboard IPO tab)
python run.py daily       # after 6:30 PM — full scan incl. F&O bhavcopy & fundamentals
python run.py journal add --symbol SBIN --side LONG --setup "Breakout + volume" --entry 1135 --stop 1110 --exit 1180 --qty 40 --kind intraday
python run.py journal     # stats
python run.py watch       # 9:15–15:15 live monitor → phone alerts
python run.py alert-test  # check your phone receives alerts
python run.py paper       # send top swing setups to the paper broker (journal/paper_orders.jsonl)
```

## One-tap trading on Zerodha Kite (approve every order from your phone)

TradeHub never trades on its own. When the live scanner finds a strong intraday / futures / index-spread setup,
Telegram shows the full plan with **✅ Approve · ½ size · Futures ×N · ❌ Skip**. Only your tap sends an order.

**What happens after you tap Approve**
1. The **7-gate checklist** (below) runs on quotes fetched at that moment. If any gate fails or can't run, no order goes out and you get the reason.
2. Entry: cash = LIMIT at the max-chase price (MIS); futures = protected MARKET (market_protection −1) on the
   current-month contract (rolls within 3 days of expiry); index spread = buy leg LIMIT first, sell leg when it fills.
3. On fill: SL-M stop + LIMIT target (one cancels the other); futures levels shift by the basis; swing trades get a GTT OCO.
4. 3:12 PM: any intraday position still open is squared off. You get a message at every step.
   A ticket expires after 5 minutes (`approval.expiry_min`), and an unfilled entry is cancelled 10 minutes after that.

Telegram commands: `/status` `/pnl` `/pause` `/resume` `/killswitch` (asks to confirm).

### The 7 gates (`tradehub/gates.py`, limits in `config.yaml → gates`)

| # | Gate | Rejects when |
|---|---|---|
| 1 | Session | market closed, outside 9:30–14:45, ticket expired, stop or target on the wrong side |
| 2 | Exit | stock in F&O ban, price or stop within 1% of a circuit limit |
| 3 | Liquidity | spread > 0.10%, book too thin for your quantity, or you are > 1% of today's volume |
| 4 | Exposure | 3 trades done today, too many positions, already in that stock, heat or margin exceeded |
| 5 | History | daily loss limit hit, stock already stopped you out today, setup has negative average R. Setups with < 20 resolved signals trade half size live |
| 6 | Chase | price past max entry or through the stop, or < 1R left to target after charges |
| 7 | Freshness | quote > 10 s old, signal bar > 12 min old, daily levels from an older session |

They run when a signal fires (blocked signals never reach your phone) and again after your tap.
Paper mode without Kite marks the checks it cannot do as "not checked".
`python run.py gates audit` (run it at least twice a week, after 15:35) shows what each gate saved or cost.
`python run.py gates log` lists recent decisions. Tests: `python tests/test_gates.py`.

### One-time setup (about 1 hour; these steps need you)
1. **Kite developer app**: go to developers.kite.trade → sign up → create an app.
   - **Personal** (free) can place orders but has no market data, so the gates can't run and
     live orders are blocked. Fine for paper mode.
   - **Connect** (₹500/month) adds live prices, enabling the pre-order price check and real-time scanning.
   - Set the Redirect URL to `http://127.0.0.1:5000/kite/callback`.
   - Copy the API key and secret into `broker.kite_api_key` / `kite_api_secret` in `config.yaml`.
2. **Static IP** (SEBI rule since 1 Apr 2026: orders from any other IP are rejected).
   - Options: buy a static IP add-on from your ISP (Airtel/ACT/Jio fiber, roughly ₹300–600/month), or run TradeHub on a
     small cloud VPS in Mumbai that has a fixed IP.
   - Enter the IP in your Kite app profile and in `broker.static_ip`. You can change it once a week.
3. **Telegram bot**:
   - In Telegram, message @BotFather → `/newbot` → copy the token into `alerts.telegram_bot_token`.
   - Send your bot any message, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy
     `"chat":{"id":…}` into `alerts.telegram_chat_id`. Only this chat id can approve trades.
4. `pip install -U kiteconnect`, then `python run.py kite-login`, then `python run.py kite-setup`. kite-setup checks your keys,
   whether your IP matches, the login, funds and data access. It places no orders.
5. Run in paper mode for at least 2 weeks with `python run.py autotrade`. Taps record paper trades in `journal/paper_orders.jsonl`.
   When the results look right, set `broker.mode: live`.

### Every trading day
`python run.py premarket` (8:00) → `python run.py kite-login` (2FA; tokens expire overnight) → `python run.py autotrade`
(this replaces `watch`, from 9:14 to 15:15). In `schedule_windows.bat` / `schedule_cron.txt`, swap the `watch` line for the `autotrade` line once Telegram is set up.

## Going from research to algo trading (do this in order)

1. **Backtest** (`run.py backtest`): keep only rules with expectancy > 0.25R, profit factor > 1.4, ≥ 30 trades.
   Check they also hold in the most recent year (use `--days 300`) — if not, they're curve-fit.
2. **Paper trade** for 4–6 weeks (`run.py paper`), then compare paper results with the backtest.
3. **Go live small** with Zerodha Kite Connect:
   - Subscribe to Kite Connect at developers.kite.trade and create an app; put the key/secret in `config.yaml`.
   - `pip install kiteconnect`, set `data.source: kite` for real-time data.
   - **SEBI rules (in force since 1 Apr 2026):** register a **static IP** with Zerodha for your API key,
     log in every trading day (`python run.py kite-login`), and stay under 10 orders/second (TradeHub caps at 5).
   - Flip `broker.mode: live` only when you're ready. `python run.py killswitch` cancels everything and squares off MIS.

## IPO research — how it works and how to make it better

- Data comes from ipowatch.in's live GMP table and each IPO's detail page (KPIs, financials, subscription).
  Scraped numbers can be missing or wrong, and GMPs differ between sites. Every IPO shows a **data coverage %**;
  below 40% the verdict is "INSUFFICIENT DATA — read the RHP".
- **Your numbers win:** open `ipo_manual.csv` and add a row with what you verified in the RHP
  (revenue/pat/networth/borrowing as `₹ crore` values oldest→newest separated by `|`, e.g. `1820|2240|2760`;
  ROE, ROCE, DE, PE_post, fresh_cr, ofs_cr, PromoterPost, sub_QIB… ). They override scraped data on the next run.
- A red flag (profit spike before the IPO, losses, D/E > 2, mostly OFS) blocks the long-term verdict even if the score is high.
- Re-run on the last bidding day after 5 PM, when final QIB subscription is known; the listing score moves most then.

## Data sources & limits

- **Yahoo Finance** (free): daily candles, ~15-min delayed intraday. Good for EOD/swing research.
- **NSE public endpoints**: option chains, FII/DII, F&O bhavcopy, ban list. NSE sometimes blocks cloud/VPN IPs and
  rate-limits; home broadband works. Cached under `data/`.
- **Kite Connect** (paid): real-time quotes, historical data, orders.
- Fundamentals come from Yahoo and can be stale or missing for some stocks — verify on screener.in / annual reports.

## Files

```
run.py               command line
config.yaml          your settings
events.csv           macro/event calendar (edit freely)
ipo_manual.csv       your verified RHP numbers for IPOs (override scraped data)
portfolio.csv        your holdings → P&L, engine view, exit alerts
holidays.csv         fallback NSE holiday list (NSE's own list is fetched automatically)
tradehub/
  data.py            Yahoo/NSE/Kite data + caching
  indicators.py      EMA, RSI, MACD, ATR, ADX, Supertrend, Bollinger, CPR, NR7…
  regime.py          market regime score
  sectors.py         relative rotation
  scanners.py        trend score, swing setups, intraday watchlist, opening scan
  strategies.py      12-strategy decision engine (intraday / swing / long-term verdicts)
  patterns.py        candlestick pattern recognition
  futures.py         futures trade ideas with lot sizing and margin estimate
  notify.py          phone alerts (ntfy / Telegram) + alert rules
  charts_js.py       interactive charting for the Charts tab
  fno.py             OI build-up, option chain analytics, Black-Scholes, strategy selector
  fundamentals.py    long-term multi-factor screen
  news.py            RSS aggregation + sentiment
  risk.py            position sizing, Zerodha cost model, kill switch
  ipo.py             IPO GMP, fundamentals, scoring, verdicts, GMP reality check
  markets.py         commodities, forex and crypto research
  freshness.py       trading calendar + data-freshness checks
  gates.py           7-gate pre-trade checklist + reject audit
  live.py            all-day live scanner and alert builder
  backtest.py        event-driven backtester
  journal.py         trade journal + analytics
  broker.py          paper broker + Kite Connect execution
  report.py          the HTML dashboard
tests/make_demo.py   synthetic data for offline testing
```

*Research tool, not investment advice. Trading involves risk of loss; SEBI found ~9 in 10 individual F&O traders lost money in FY24.*
