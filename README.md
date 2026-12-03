# SPY trading bot

Buys SPY after a short dip, but only when the long-term trend is up.
Uses practice money (Alpaca paper trading) by default.

## Rules

Each rule uses the finished day's prices. Orders fill at the next market open.

| Step | Rule |
|---|---|
| Buy | SPY closes above its 200-day average, and its 2-day RSI is below 10 |
| Sell | SPY closes above its 5-day average |
| Stop-loss | Sell if SPY falls 3% below the closing price that triggered the buy |
| Trade size | Aim to lose about 1% of the account if the stop is hit |

RSI is a 0-100 score. A low score means the price has been falling.

A stop-loss is not a guaranteed price. If SPY opens below the stop, the loss is bigger.

## Set up

Needs Python 3.11 or newer.

```sh
python3.11 -m venv .venv
.venv/bin/pip install -e '.[dev]'
cp .env.example .env      # then add your Alpaca paper keys
.venv/bin/pytest
```

## Settings

Edit `config.toml`. It holds the symbol, strategy rules and backtest settings.
Anything you leave out uses its default. A misspelled setting gives an error.

Keys and the paper/live switch stay in `.env`. Never put keys in `config.toml`.

Backtest command options, such as `--start`, override the file for one run.
Use `--config other.toml` to load a different file. Run commands from this folder.

## Backtest

```sh
.venv/bin/algo-trading backtest --out results
```

Useful options: `--start`, `--end`, `--slippage-bps`, and `--csv prices.csv`.
A CSV needs these columns: `date,open,high,low,close,volume`. Alpaca keys are not needed.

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
.venv/bin/algo-trading trade --dry-run   # show the plan, send nothing
.venv/bin/algo-trading trade             # paper trade
```

This checks once, then quits. Run it every weekday around 9:00 AM New York time.
On a missed or late run, it skips new buys once the market is open.

Use an Alpaca account where nothing else trades SPY. The bot treats all SPY
shares and orders in the account as its own.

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
4. Keep the Alpaca keys in AWS Secrets Manager.
5. Send logs to CloudWatch, and alert when a task exits with an error.

No server or database is needed. Alpaca holds the stop-loss order between runs.

## Code

| File in `src/algo_trading` | Job |
|---|---|
| `strategy.py` | Trading rules, shared by the backtest and the live bot |
| `backtest.py` | Replays the rules on old prices |
| `trader.py` | Sends and checks Alpaca orders |
| `data.py` | Loads prices |
| `config.py` | Reads `config.toml` and the Alpaca keys |
| `cli.py` | Runs the commands |
