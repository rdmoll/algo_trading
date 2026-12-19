"""Download daily prices from Yahoo Finance for the symbol in config.toml, or others.

Saves data/<symbol>.csv in the project folder, replacing any older copy. Crypto
pairs are written as Alpaca writes them, like BTC/USD, and saved as btc-usd.csv.
Prices are adjusted for dividends and splits. No keys are needed.
Yahoo does not officially support this address, so it may stop working.
"""
import argparse
import sys
import time
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import requests

from algo_trading.config import load_config
from algo_trading.data import COLUMNS, clean, file_name

ROOT = Path(__file__).resolve().parent.parent
URL = "https://query1.finance.yahoo.com/v8/finance/chart/"


def parse(payload: dict, now: float) -> pd.DataFrame:
    """Turn Yahoo's reply into clean daily prices."""
    chart = payload["chart"]
    if chart.get("error"):
        raise ValueError(f"Yahoo error: {chart['error'].get('description')}")
    result = chart["result"][0]
    meta = result["meta"]
    if meta.get("dataGranularity", "1d") != "1d":
        raise ValueError("Yahoo did not return daily prices")
    df = pd.DataFrame(result["indicators"]["quote"][0])[COLUMNS]
    adjusted = pd.Series(result["indicators"]["adjclose"][0]["adjclose"], dtype=float)
    ratio = adjusted / df["close"]
    for name in ("open", "high", "low", "close"):
        df[name] = df[name] * ratio

    def day(seconds):
        return (pd.to_datetime(seconds, unit="s", utc=True)
                .tz_convert(meta["exchangeTimezoneName"]).normalize().tz_localize(None))

    df.index = day(pd.Index(result["timestamp"])).rename("date")
    # Drop today's price if the market has not closed yet.
    session = meta["currentTradingPeriod"]["regular"]
    if now < session["end"]:
        df = df[df.index < day(session["start"])]
    blank = int(df.isna().any(axis=1).sum())
    if blank:
        print(f"Warning: skipped {blank} day(s) with missing prices", file=sys.stderr)
    df = df.dropna()
    # Yahoo sometimes repeats the latest day.
    df = df[~df.index.duplicated()]
    if df.empty:
        raise ValueError("Yahoo returned no prices")
    return clean(df)


def download(symbol: str) -> pd.DataFrame:
    now = time.time()
    # Yahoo writes share classes and crypto pairs with a dash: BRK-B, BTC-USD.
    response = requests.get(
        URL + quote(symbol.replace(".", "-").replace("/", "-"), safe=""),
        params={"period1": 0, "period2": int(now), "interval": "1d"},
        headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
    if response.status_code == 404:
        raise ValueError(f"Yahoo has no prices for {symbol}")
    response.raise_for_status()
    return parse(response.json(), now)


def output_path(symbol: str) -> Path:
    if not symbol or not all(c.isalnum() or c in ".-/" for c in symbol) \
            or not symbol[0].isalnum() or symbol.count("/") > 1:
        raise ValueError(f"Not a valid symbol: {symbol}")
    return ROOT / "data" / file_name(symbol)


def save(bars: pd.DataFrame, path: Path):
    """Write to a temporary file first, so a failure keeps the old file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    bars.to_csv(temp, index_label="date")
    temp.replace(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Download Yahoo prices for the symbol in config.toml")
    parser.add_argument("--config", default=ROOT / "config.toml", help="settings file")
    parser.add_argument("--symbols", help="comma-separated, like SPY,AAPL,BTC/USD "
                        "(default: the symbol in the settings file)")
    args = parser.parse_args(argv)
    try:
        strategy, backtest = load_config(args.config)
    except ValueError as e:
        print(f"Download failed: {e}", file=sys.stderr)
        return 1
    symbols = [s.strip().upper() for s in (args.symbols or "").split(",") if s.strip()]
    failed = 0
    for symbol in symbols or [strategy.symbol]:
        try:
            path = output_path(symbol)
            bars = download(symbol)
            save(bars, path)
        except (ValueError, KeyError, TypeError, IndexError, OSError) as e:
            print(f"Download failed for {symbol}: {type(e).__name__}: {e}", file=sys.stderr)
            failed += 1
            continue
        print(f"Saved {len(bars)} days of {symbol} prices "
              f"({bars.index[0]:%Y-%m-%d} to {bars.index[-1]:%Y-%m-%d}) to {path}")
    if failed:
        return 1
    if symbols:
        print("To compare them: algo-trading compare --csv-dir data --symbols " + ",".join(symbols))
    elif not backtest.csv or (ROOT / backtest.csv).resolve() != path:
        print(f'To use this file, set csv = "data/{path.name}" in your settings file')
    return 0


if __name__ == "__main__":
    sys.exit(main())
