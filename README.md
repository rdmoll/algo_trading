# SPY trading bot

Three strategies for trading SPY. Pick one with `--strategy`:

| Strategy | Style | Summary |
|---|---|---|
| `rsi` (default) | Daily, holds for days | Buys a short dip, but only when the long-term trend is up |
| `vwap` | Intraday, flat by the close | Fades stretches away from VWAP on 1-minute bars |
| `trend` (backtest only) | Daily, holds for months | Owns SPY while it is above its 200-day average, else holds cash |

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

### Get prices without Alpaca keys

```sh
.venv/bin/python scripts/download_data.py
```

This downloads Yahoo Finance prices for the symbol in `config.toml` and saves
them as `data/<symbol>.csv`. Set `csv` in `config.toml` to that file to use it.
Run it again for newer prices. Yahoo does not officially support this download.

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

## Docker

```sh
docker build -t algo-trading .
docker run --rm --env-file .env algo-trading trade --dry-run
```

The image includes `config.toml`. Rebuild it after changing settings.

## AWS (not built yet)

The plan:

1. Store the Docker image in Amazon ECR.
2. Run it as a short ECS Fargate task.
3. Start it with EventBridge Scheduler: `cron(0 9 ? * MON-FRI *)`, time zone `America/New_York`.
   For vwap, use the command `trade --strategy vwap`. The task then runs until about
   16:00, so give it a timeout of 8 hours rather than a few minutes.
4. Keep the Alpaca keys in AWS Secrets Manager.
5. Send logs to CloudWatch, and alert when a task exits with an error.

No server or database is needed. Alpaca holds the stop-loss order between runs.

## Code

| File in `src/algo_trading` | Job |
|---|---|
| `strategy.py` | rsi trading rules, shared by the backtest and the live bot |
| `backtest.py` | Replays the rsi rules on old prices |
| `trader.py` | Sends and checks Alpaca orders for rsi |
| `trend.py` | trend rules and backtest |
| `vwap.py` | vwap trading rules, shared by its backtest and live bot |
| `vwap_backtest.py` | Replays the vwap rules on old minute prices |
| `vwap_trader.py` | Trades vwap live, minute by minute |
| `data.py` | Loads daily and minute prices |
| `config.py` | Reads `config.toml` and the Alpaca keys |
| `cli.py` | Runs the commands |
