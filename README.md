# SPY and crypto trading bot

Strategies for trading SPY, and breakout for crypto pairs. Pick one with `--strategy`:

| Strategy | Style | Summary |
|---|---|---|
| `rsi` (default) | Daily, holds for days | Buys a short dip, but only when the long-term trend is up |
| `vwap` | Intraday, flat by the close | Fades stretches away from VWAP on 1-minute bars |
| `trend` (backtest only) | Daily, holds for months | Owns SPY while it is above its 200-day average, else holds cash |
| `breakout` (trades crypto) | Daily, holds for weeks | Buys a new 50-day high, sells a new 20-day low |
| `hourly-breakout` (backtest only) | Hourly, holds for hours to days | Buys BTC at a new 72-hour high in an uptrend, sells at a new low |
| `rotation` (backtest only) | Monthly | Holds the 2 of a list of ETFs (or coins) that rose most over 6 months |

Uses practice money (Alpaca paper trading) by default.

## Rules: rsi

Each rule uses the finished day's prices. Orders fill at the next market open.

| Step | Rule |
|---|---|
| Buy | SPY closes above its 200-day average, and its 2-day RSI is below 10 |
| Sell | SPY closes above its 5-day average |
| Stop-loss | Sell if SPY falls 3% below the closing price that triggered the buy |
| Trade size | Aim to lose about 1% of the account if the stop is hit |

RSI is a 0-100 score. A low score means the price has been falling.

A stop-loss is not a guaranteed price. If SPY opens below the stop, the loss is bigger.

## Rules: trend

| Step | Rule |
|---|---|
| Buy | SPY closes above its 200-day average; buy at the next open |
| Sell | SPY closes at or below its 200-day average; sell at the next open |
| Stop-loss | None. Dropping below the average is the exit |
| Trade size | 98% of the account |

Change these in the `[trend]` section of `config.toml`. This strategy cannot trade live yet.

## Rules: breakout

| Step | Rule |
|---|---|
| Buy | SPY closes above the highest high of the previous 50 days; buy at the next open |
| Sell | SPY closes below the lowest low of the previous 20 days; sell at the next open |
| Stop-loss | None. The 20-day low rises with price, so it acts as a trailing stop |
| Trade size | 98% of the account |

Change these in the `[breakout]` section of `config.toml`. Set `trend_days = 200` to buy
only while the close is above its 200-day average; exits are unchanged. It trades
crypto pairs live (see Crypto breakout bots below); for stocks it is backtest only.

## Rules: hourly-breakout

A separate strategy from `breakout`, and not used by the paper bots. For crypto only,
with the settings in `hourly-btc.toml`. Each rule uses finished hourly closing
prices, day and night. Orders fill at the next hour's open.

| Step | Rule |
|---|---|
| Buy | BTC closes above its highest close of the past 72 hours, and above its 1,000-hour average |
| Sell | BTC closes below its lowest close of the past 72 hours |
| Stop-loss | Sell if BTC closes 5 typical hourly moves below the close that triggered the buy |
| Trade size | Aim to lose about 1% of the account if the stop is hit |

Highs and lows are ignored because Alpaca's hourly crypto bars contain false spikes there.
The stop is only checked once an hour, so a fast drop can lose more than planned.

The hours were chosen on 2021-2024 prices. Costs matter a lot: the shorter settings first
tried (24, 12 and 200 hours) traded more and lost money. Change them in the `[hourly_breakout]`
section of `hourly-btc.toml`. This strategy cannot trade live yet.

On 2025-2026 prices, which were not used to choose the hours, it lost 0.7% with costs of
0.10% per fill and 11.7% with 0.25%. It has not shown a profit on new data.

## Rules: rotation

| Step | Rule |
|---|---|
| Pick | At each month's last close, rank the `[rotation]` symbols by their return over the last 126 trading days (about 6 months) |
| Hold | The top 2, each with half the account, from the next open |
| Cash | A symbol whose 6-month return is below zero is not held; its half stays in cash |
| Switch | Sell a symbol only when it drops out of the top 2; keep the ones that stay |
| Compare with | Buying and holding SPY |

The default list is SPY, QQQ (big tech), IWM (small companies), EFA (developed markets
outside the US), EEM (emerging markets), TLT (long US Treasury bonds) and GLD (gold).
Crypto pairs can go in the list too. Prices are lined up on the days every symbol has
a price, so a mix of stocks and crypto uses stock-market days. This strategy cannot
trade live yet.

## Rules: vwap

VWAP is the average price paid today, weighted by volume. It restarts every morning.
Sigma measures how far prices have spread around it. Each rule uses a finished
1-minute bar; in the backtest, orders fill at the next bar's open.

| Step | Rule |
|---|---|
| Buy | Between 10:00 and 15:30, a bar closes below VWAP minus 2 sigma, and closes up (above its open) |
| Short | The mirror image: closes above VWAP plus 2 sigma, and closes down |
| Exit | A bar closes back at or past VWAP |
| Stop-loss | VWAP minus 3 sigma for a buy (plus for a short), set when the signal fires |
| End of day | Close any trade at 15:55, or 5 minutes before an early close |
| Short size | At most 25% of the account (`max_short_pct`) |
| Daily loss limit | After losing 1% of the account in a day, close any trade and stop until tomorrow (`daily_loss_limit_pct`) |
| Limits | At most 4 trades a day; aim to lose about 0.5% of the account if the stop is hit |

The daily loss limit counts open trades and is checked once a minute. A sudden jump
can still lose more than 1%. The live bot compares the account with its value at the
previous close, so moving money in or out, or other trades, will affect it.

All of these are settings in the `[vwap]` section of `config.toml`.

This strategy loses on trend days, when price moves one way all day and stays
beyond the band. Check how often that happens in the backtest's trades before
trusting it. Its trades aim for small moves, so costs matter: SPY's spread is usually
one cent, which is about `--slippage-bps 0.2`; `config.toml` uses 0.5, which leaves a little
room for fees and slippage. Also test 1 and 2, which are more cautious.

## Set up

Use Python 3.11, the version the packages are locked for.

```sh
python3.11 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements-dev.lock
.venv/bin/pip install --no-deps -e .
cp .env.example .env      # then add your Alpaca paper keys
.venv/bin/pytest
```

### Package versions

Every package is locked to an exact version, with a checksum for each download.

- `requirements.lock`: what the bot needs. Docker uses this.
- `requirements-dev.lock`: the same, plus the test tools. Use this on your computer.

Do not edit the lock files by hand. To get newer versions, run this, then the tests:

```sh
python3.11 -m venv .lock-venv
.lock-venv/bin/pip install pip-tools
.lock-venv/bin/pip-compile --upgrade --generate-hashes --strip-extras --no-annotate -o requirements.lock pyproject.toml
.lock-venv/bin/pip-compile --upgrade --generate-hashes --strip-extras --no-annotate --extra dev -c requirements.lock -o requirements-dev.lock pyproject.toml
```

Then repeat the two `pip install` commands above and rebuild the Docker image.

## Settings

Edit `config.toml`. It holds the symbol, each strategy's rules and backtest settings.
Anything you leave out uses its default. A misspelled setting gives an error.

Keys and the paper/live switch stay in `.env`. Never put keys in `config.toml`.

Backtest command options, such as `--start`, override the file for one run.
Use `--config other.toml` to load a different file. Run commands from this folder.

## Backtest

```sh
.venv/bin/algo-trading backtest --out results
.venv/bin/algo-trading backtest --strategy trend --start 1994-01-01
.venv/bin/algo-trading backtest --strategy vwap --start 2024-01-01 --out results-vwap
```

Useful options: `--start`, `--end`, `--slippage-bps`, and `--csv prices.csv`.
With a CSV, Alpaca keys are not needed.

- rsi and trend need daily prices with these columns: `date,open,high,low,close,volume`.
- vwap needs 1-minute prices with `timestamp,open,high,low,close,volume`, and
  optionally `vwap` (each bar's own average price, which Alpaca provides). Timestamps
  are bar starts in New York time, unless the time zone is written in. Bars outside
  9:30 to 16:00 are ignored. Set `minute_csv` in `config.toml` to use a file by default.

Without a CSV, vwap downloads minute bars from Alpaca. That is about 100,000 bars a
year, so a long backtest takes a few minutes to download. Use `--start` to keep it short.

Prices are adjusted for dividends. Taxes and interest on cash are left out.

### Compare strategies

```sh
.venv/bin/algo-trading compare
.venv/bin/algo-trading compare --start 2000-01-01 --test-start 2020-01-01 --slippage-bps 2
```

This backtests every daily strategy (rsi, trend and breakout) on the same prices and costs,
next to buy-and-hold, and splits the run in two:

- **Tuning years:** change settings while looking at these.
- **Test years:** the newest years, held back (3 by default, or set `test_start` or
  `test_years` in `config.toml`). Check these only after you finish tuning. A strategy
  that does well in the tuning years but not the test years was probably fitted to luck.

Each period starts with fresh cash. `--strategies trend` picks some, and `--out results`
saves `comparison.csv`. vwap needs minute prices, so it is not included yet.

Rotation trades a list of symbols rather than one, so it gets its own report, against
buying and holding SPY. Ask for it by name:

```sh
.venv/bin/python scripts/download_data.py --symbols SPY,QQQ,IWM,EFA,EEM,TLT,GLD
.venv/bin/algo-trading compare --csv-dir data --strategies rsi,trend,breakout,rotation
.venv/bin/algo-trading backtest --strategy rotation --csv-dir data --out results-rotation
```

To compare several stocks, ETFs or crypto pairs at once, download them and point at the folder:

```sh
.venv/bin/python scripts/download_data.py --symbols SPY,QQQ,AAPL,NVDA,BTC/USD,ETH/USD
.venv/bin/algo-trading compare --csv-dir data --symbols SPY,QQQ,AAPL,NVDA,BTC/USD,ETH/USD
```

Each symbol gets its own report, then one table of test-year Sharpe ratios. Without
`--csv-dir`, prices come from Alpaca: stocks need your keys, crypto does not.

### Crypto

Write crypto pairs as Alpaca does, like `BTC/USD`. rsi and trend can backtest them;
vwap cannot. Only breakout can trade them (see Crypto breakout bots). A few differences from stocks:

- Crypto trades every day, so its days run midnight to midnight UTC, and Sharpe ratios
  count 365 days a year instead of 252.
- The backtest can buy a fraction of a coin (to 6 decimal places).
- Crypto spreads and fees are much bigger than SPY's. Alpaca charges up to 0.25% a
  side, so test with `--slippage-bps 25` or more.
- Alpaca's crypto prices only go back a few years. Yahoo's go back further.

### Get prices without Alpaca keys

```sh
.venv/bin/python scripts/download_data.py
```

This downloads Yahoo Finance prices for the symbol in `config.toml` and saves
them as `data/<symbol>.csv` (`BTC/USD` becomes `data/btc-usd.csv`). Add
`--symbols SPY,AAPL,BTC/USD` to download several. Set `csv` in `config.toml` to that file to use it.
Run it again for newer prices. Yahoo does not officially support this download.

### Hourly Bitcoin prices

```sh
.venv/bin/python scripts/download_btc_hourly.py
.venv/bin/algo-trading backtest --strategy hourly-breakout --config hourly-btc.toml
```

The first command saves hourly BTC prices from Alpaca to `data/btc-hourly.csv`. It needs no
keys. For other files, use `timestamp,open,high,low,close,volume` columns, in UTC.

## Trade

```sh
.venv/bin/algo-trading trade --dry-run                  # rsi: show the plan, send nothing
.venv/bin/algo-trading trade                            # rsi: paper trade
.venv/bin/algo-trading trade --strategy vwap --dry-run  # vwap: log signals all day
.venv/bin/algo-trading trade --strategy vwap            # vwap: paper trade
```

**rsi** checks once, then quits. Run it every weekday around 9:00 AM New York time.
On a missed or late run, it skips new buys once the market is open.

**vwap** runs all day. Start it before 9:30 AM New York time; it waits for the
open, checks every minute, closes any trade by 15:55, then quits. Every entry is
sent with a stop-loss that Alpaca holds, so a crash still leaves the stop in place.
Restart it if it stops: it picks up its own open trade, and it closes a trade left
over from an earlier day. On days the market is closed it quits straight away.

The free Alpaca plan gives live minute bars from the IEX exchange only (`feed = "iex"`).
IEX's volume is a small slice of the market's, so its VWAP is close to, but not the
same as, the full-market VWAP the backtest uses. Compare paper results with the
backtest before trusting either.

Use a separate Alpaca account for each strategy, with nothing else trading SPY.
The rsi bot treats all SPY shares and orders in the account as its own. The vwap bot
refuses to start if the account holds SPY that it did not buy.

Real money needs both `ALPACA_PAPER=false` and `CONFIRM_LIVE_TRADING=yes`.

## Crypto breakout bots

Each pair has its own bot, settings file, keys and Alpaca paper account:

| Bot | Settings | Keys |
|---|---|---|
| btc | `config-btc.toml` | `.env.btc` |
| eth | `config-eth.toml` | `.env.eth` |

The settings files hold the frozen rules for the paper test: buy a close above the
previous 50 days' high while above the 200-day average, sell a close below the previous
20 days' low, and spend 98% of the cash. Changing them restarts the test.

### Keys

1. In Alpaca, open a new paper account for each bot and make an API key pair in it.
2. `cp .env.btc.example .env.btc` and add the BTC account's keys. Same for eth.
3. git ignores every `.env.*` file except the examples. This repo is public, so check
   `git status` never lists a key file.

### Run it on your computer

```sh
.venv/bin/algo-trading trade --strategy breakout --config config-btc.toml --env-file .env.btc --dry-run
.venv/bin/algo-trading test-order --config config-btc.toml --env-file .env.btc --notional 20
.venv/bin/algo-trading replay --config config-btc.toml --env-file .env.btc --start 2027-01-05
```

- **trade** checks once, then quits. Run it every day just after midnight UTC (7:10 PM
  New York in winter). Days run midnight to midnight UTC and are built from Alpaca's
  hourly bars, because Alpaca's own daily crypto bars have started at midnight US
  Central time. `--dry-run` logs the day's levels and decision and sends nothing.
- It buys at market with 98% of the cash, and sells everything at market. Each order's
  ID holds the day, so a second run on the same day can't send it twice. An order still
  waiting from an earlier run is left alone.
- It refuses to start if the account holds anything else, or coins it did not buy, or
  if crypto trading is off for the account.
- **test-order** buys a few dollars of the pair and sells it straight away, to check the
  order code before any signal fires. Paper accounts only, and only while the account
  holds none of the pair.
- **replay** runs the rules over the days since `--start` (the first paper day) and
  lines each buy and sell they call for up with the paper account's fill that day. It
  shows each fill's cost against that day's open, the price the backtest uses, and
  lists any day that doesn't match. `--out folder` saves both tables.

### Run it on AWS

Each bot gets its own AWS stack, so it can't change the SPY bot. Its schedule runs every
day at 00:10 UTC. With the schedule on, you get an email if a day passes with no
finished run, as well as for failed runs.

```sh
cp infra/deploy-btc.env.example infra/deploy-btc.env   # then add your email
infra/deploy.sh deploy btc    # create the btc bot, paused, in dry-run mode
infra/deploy.sh keys btc      # copy the keys from .env.btc to AWS
infra/deploy.sh run btc       # test one run now
infra/deploy.sh logs btc      # watch it
```

Then set `SCHEDULE=ENABLED` in `infra/deploy-btc.env` and deploy again. Switch `MODE`
to `paper` after the dry-run week. Do the same with `eth`. Each bot costs well under
$1 a month, mostly for its key store.

## Docker

```sh
docker build -t algo-trading .
docker run --rm --env-file .env algo-trading trade --dry-run
```

The image includes `config.toml`. Rebuild it after changing settings.

## AWS

AWS starts the SPY bot at 9:00 AM New York time on weekdays. It emails you if a run fails.
The crypto bots have their own stacks; see Crypto breakout bots above.
A new deployment starts **paused** and **sends no orders**.

### First time

You need an AWS account, Docker, and Alpaca paper keys in `.env`.

```sh
brew install awscli
aws login                  # or however you sign in to AWS
cp infra/deploy.env.example infra/deploy.env    # then add your email
infra/deploy.sh deploy     # create everything on AWS
infra/deploy.sh keys       # copy the Alpaca keys from .env to AWS
infra/deploy.sh run        # test one run now
infra/deploy.sh logs       # watch it; Ctrl-C stops watching
```

AWS will email you a link. **Click it, or you won't get alerts.**

### Turn it on, pause it, or change it

Edit `infra/deploy.env`, commit any code changes, then run `infra/deploy.sh deploy`.

| Setting | Choices |
|---|---|
| `MODE` | `dry-run` (no orders), `paper` (practice money), `live` (real money) |
| `SCHEDULE` | `DISABLED` (paused), `ENABLED` (every weekday) |
| `STRATEGY` | `rsi`, `vwap` (`breakout` in the crypto bots' files) |

- **Pausing does not sell anything.** It also does not stop a run that has started.
  Any shares you own stay, along with their stop-loss.
- **Close open trades before changing strategy, or switching between paper and live.**
- **Paper and live need different Alpaca keys.** Update `.env`, then run `infra/deploy.sh keys`.
- **Changed `config.toml`?** Commit it and deploy again.

### Remove it

Close open trades first. This deletes the bot, its logs and its images from AWS:

```sh
aws cloudformation delete-stack --stack-name algo-trading-bot
aws cloudformation wait stack-delete-complete --stack-name algo-trading-bot
aws cloudformation delete-stack --stack-name algo-trading-images
```

A crypto bot's stack is named after it, like `algo-trading-btc`. Delete the images
stack only once every bot is gone.

Add `--region` if your `AWS_REGION` is not your default.

### How it works

| Part | Job |
|---|---|
| ECR | Stores the Docker image |
| ECS Fargate | Runs the bot, with no server to look after |
| EventBridge Scheduler | Starts the bot |
| Secrets Manager | Holds the Alpaca keys |
| CloudWatch | Keeps logs for 90 days |
| SNS | Sends email alerts |

If vwap crashes after running for at least a minute, AWS restarts it. A faster crash is
not restarted, so act on alert emails. Alpaca holds each stop-loss between runs.

## Code

| File in `src/algo_trading` | Job |
|---|---|
| `strategy.py` | rsi trading rules, shared by the backtest and the live bot |
| `backtest.py` | Replays the rsi rules on old prices |
| `trader.py` | Sends and checks Alpaca orders for rsi |
| `trend.py` | trend rules and backtest |
| `hourly_breakout.py` | hourly-breakout rules and backtest |
| `vwap.py` | vwap trading rules, shared by its backtest and live bot |
| `vwap_backtest.py` | Replays the vwap rules on old minute prices |
| `vwap_trader.py` | Trades vwap live, minute by minute |
| `data.py` | Loads daily and minute prices |
| `config.py` | Reads `config.toml` and the Alpaca keys |
| `breakout.py` | breakout rules and backtest |
| `breakout_trader.py` | Trades breakout live for one crypto pair, once a day |
| `replay.py` | Lines the breakout rules up with the paper account's fills |
| `cli.py` | Runs the commands |

The AWS files are in `infra`.
