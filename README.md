# InsideOutside liquidity-sweep alerts

This starter scans completed candles for the three-candle liquidity-sweep pattern and sends matching alerts to Telegram. It runs in GitHub Actions; it does **not** place, change, or manage trades.

> **Public-site-only status: not a complete or authorized no-key deployment.** Yahoo Finance's current terms prohibit automated data gathering without express prior permission ([section 2.4.9](https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html)); TradingView's terms restrict its market data to display use and prohibit non-display, machine-driven processing ([section 3](https://www.tradingview.com/policies/)). This project does not scrape either site or use their chart endpoints. Limited checks of Yahoo's undocumented chart endpoint returned representative 5-minute data for `EURUSD=X`, `GC=F`, `SI=F`, and `BTC-USD`, and 4-hour data for `BTC-USD`; `XAUUSD=X` returned 404. Those checks do not establish full symbol coverage, published rate limits, a stable service, or permission to automate access. Binance's documented public market-data endpoint needs no key, but covers only its listed crypto spot markets and is still an API endpoint. There is no verified, authorized public source here for all requested FX, OTC metal spot, and exchange-traded metal futures candles. **Do not treat this repository as a no-key full-market monitor.**

The existing implementation below still needs an OANDA API access token for the FX and OANDA metal quote feeds. It covers neither exchange-traded gold/silver futures nor a guaranteed physical-spot metal source. The scheduled workflow remains five-minute best-effort polling, but the complete public-site-only request is not deployable with verified sources. Yahoo or TradingView automation would require written authorization covering automated retrieval and non-display use; otherwise keep those charts for manual viewing.

## What is monitored

| Instruments | Feed used |
|---|---|
| EUR/USD, USD/JPY, GBP/USD, USD/CHF, USD/CAD, AUD/USD, NZD/USD | OANDA v20 candle API |
| XAU/USD and XAG/USD | OANDA account-specific `XAU_USD` / `XAG_USD` quote instruments |
| BTC, ETH, BNB, XRP, SOL, DOGE, ADA | Binance Spot, quoted against USDT |

Every listed feed is scanned on 5-minute, 15-minute, 30-minute, and 4-hour candles. OANDA instrument availability and product terms vary by account and region; the metal symbols are OANDA OTC quotes, **not exchange-traded futures and not a promise of a universal physical-spot feed**. This starter does not scan gold or silver futures. It deliberately does not substitute a metal quote for a futures contract. Confirm the products and data rights available in your jurisdiction before relying on them. Binance public market-data access may also be restricted in some regions.

The scanner makes separate candle requests for each instrument and timeframe: 36 OANDA requests and 28 Binance requests in a full scan. OANDA requires a v20 account and a personal API token; its free demo account is suitable for trying the setup where offered. OANDA's API guidance recommends at most two new connections per second; the scanner spaces its OANDA requests to stay within that recommendation. Binance's public kline endpoint does not need an API key. Binance applies IP-based, route-weighted limits; on HTTP 429/418 the scanner pauses that source, honors `Retry-After` when supplied, and saves the cooldown with the monitor state. Provider availability, terms, rate limits, and GitHub runner access can change; partial provider failures are printed in the workflow log and may leave that market unscanned for that run.

Official references:

- [Yahoo Terms of Service](https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html)
- [TradingView Terms of Use](https://www.tradingview.com/policies/)
- [Binance Spot REST API public market-data endpoint and limits](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md)
- [OANDA v20 API getting started and account/token setup](https://developer.oanda.com/rest-live-v20/introduction/)
- [OANDA v20 API reference](https://developer.oanda.com/rest-live-v20/)
- [OANDA API connection guidance](https://developer.oanda.com/rest-live-v20/best-practices/)
- [Binance Spot REST API candle endpoint](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#klinecandlestick-data) and [rate limits](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#limits)
- [GitHub Actions scheduled workflows](https://docs.github.com/actions/using-workflows/events-that-trigger-workflows#schedule)
- [Telegram Bot API](https://core.telegram.org/bots/api)

## How the pattern is checked

1. Candle 2 must be inside Candle 1: its high is at or below Candle 1's high and its low is at or above Candle 1's low. There is no separate Candle 1 size threshold because the setup did not specify one.
2. A buy requires Candle 3 to trade below Candle 2's low, close above Candle 2's high, and close green. A sell requires a sweep above Candle 2's high, a close below Candle 2's low, and a red close. A wick alone does not count.
3. A signal is sent only after Candle 3 has completed. It is **strong** only when its close also clears Candle 1's high (buy) or low (sell); otherwise it is standard.

“Near the end of a fall/rise” is subjective. As a simple, tunable approximation, the default requires the net close-to-close move across the **three candles immediately before Candle 1** to be downward for buys or upward for sells. It does not claim that a trend has ended or that a signal is profitable. Set the repository Actions variable `CONTEXT_LOOKBACK` to `0` to disable this filter, or to `2`–`20` to change the number of preceding candles. The comparison uses the first and last close in that lookback; it does not require every candle to move in one direction.

Alerts include the feed, symbol, timeframe, Candle 3 close time, direction, standard/strong status, entry reference (Candle 3 close), stop reference (Candle 3 low for buys or high for sells), and whether Candle 1's far extreme was cleared. These are pattern-derived reference levels only, not recommendations, guaranteed execution prices, or a substitute for a spread/buffer.

## Set it up (no coding required)

### 1. Create a Telegram bot and find your chat ID

1. In Telegram, message [@BotFather](https://t.me/BotFather), use `/newbot`, and follow its prompts. Copy the bot token it gives you.
2. Open the new bot and press **Start** or send `/start` so the bot is allowed to message you.
3. To find your private chat ID, open `https://api.telegram.org/bot<YOUR_BOT_TOKEN>/getUpdates` in a private browser tab after sending `/start`. In the response, copy the number at `message.chat.id`. The URL contains your secret bot token: do not share it, and revoke/regenerate the token with BotFather if it is exposed. For a group, add the bot, send a message in that group, and use that update's chat ID.

### 2. Create an OANDA API token

1. Create or sign in to an OANDA v20 account. A free demo account is a reasonable starting point where OANDA offers one.
2. In OANDA's account-management portal, open **Manage API Access** and create a personal access token.
3. Keep the token private. OANDA describes this as an API access token; the monitor only calls the candle-reading endpoint and contains no trading code, but the token itself should still be treated as sensitive. Start with a demo account.

### 3. Save the secrets in GitHub

In the repository, open **Settings → Secrets and variables → Actions → New repository secret** and add:

| Secret name | Value |
|---|---|
| `OANDA_ACCESS_TOKEN` | Your OANDA personal API token |
| `TELEGRAM_BOT_TOKEN` | The token from BotFather |
| `TELEGRAM_CHAT_ID` | Your Telegram chat ID |

Never put these values in a source file, README, issue, or chat message. The workflow uses OANDA's practice endpoint by default. To use a live OANDA endpoint, only after confirming your account, token, product access, and local rules, add the Actions **variable** `OANDA_ENV` with value `live`. Otherwise leave it unset. An optional `CONTEXT_LOOKBACK` variable controls the heuristic above.

### 4. Enable and test the workflow

After this workflow is present on the repository's default branch, make sure GitHub Actions is enabled for the repository. The **Actions → Liquidity sweep alerts** workflow will run on GitHub's scheduled `*/5 * * * *` cadence and can also be started with **Run workflow**. For consistent deduplication, manually run it on the default branch because Actions caches are branch-scoped. Scheduled runs are best-effort: GitHub may delay or drop a scheduled start, so this is not a guaranteed real-time five-minute service.

For a Telegram delivery check, manually run the workflow with **Send a separate Telegram test message after the scan** enabled. This sends a clearly labeled test message in addition to any real signals. Do not expect a signal on every scan. Check the workflow run log for provider warnings or errors.

### 5. Read alerts and troubleshoot

- **BUY** means the completed green Candle 3 swept Candle 2's low and closed above Candle 2's high. **SELL** means a completed red candle swept Candle 2's high and closed below its low.
- **STRONG** means Candle 3's close also cleared Candle 1's far extreme. **STANDARD** means it did not.
- The entry and stop fields are references calculated from Candle 3; no order is submitted.
- If an OANDA symbol is unavailable for your account/region, or a provider request fails, its symbol/timeframe error appears in the Actions log. Check OANDA product availability, API token, endpoint/environment, and the Binance service's regional availability.
- If Telegram is silent, check that the bot has been started, the chat ID is correct, and all three secrets are saved under **Actions** secrets.
- GitHub Actions cache stores the last processed candle times and recently alerted signal IDs before Telegram delivery, preventing repeat alerts during normal polling. If the cache is purged or unavailable, the first run may inspect only the latest candle for each feed and recent duplicates are possible. A notification failure after state is saved can mean that signal is not retried; this favors at-most-once alerts over duplicate messages.
- Candle timestamps and candle boundaries follow each provider. OANDA's 4-hour candles need not align exactly with Binance's UTC 4-hour candles.

## Run the tests

The project uses Python's standard library; tests use fixture data and make no live requests:

```powershell
python -m unittest discover -s tests -v
```
