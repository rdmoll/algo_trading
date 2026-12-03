"""Load daily prices from Alpaca or a CSV file."""
from datetime import datetime, timedelta, timezone

import pandas as pd

COLUMNS = ["open", "high", "low", "close", "volume"]


def clean(bars: pd.DataFrame) -> pd.DataFrame:
    missing = [c for c in COLUMNS if c not in bars.columns]
    if missing:
        raise ValueError(f"Price data is missing columns: {missing}")
    bars = bars[COLUMNS].astype(float).sort_index()
    if bars.index.has_duplicates or bars.isna().any().any() or (bars[COLUMNS[:4]] <= 0).any().any():
        raise ValueError("Price data has repeated dates, blanks, or prices at or below zero")
    return bars


def load_csv(path) -> pd.DataFrame:
    df = pd.read_csv(path, parse_dates=["date"], index_col="date")
    return clean(df)


def load_alpaca(client, symbol: str, start: datetime, end: datetime | None = None) -> pd.DataFrame:
    from alpaca.data.enums import Adjustment, DataFeed
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame

    # Alpaca's free plan blocks the newest 15 minutes of full-market data.
    latest = datetime.now(timezone.utc) - timedelta(minutes=16)
    request = StockBarsRequest(
        symbol_or_symbols=symbol, timeframe=TimeFrame.Day, start=start,
        end=min(end, latest) if end else latest,
        adjustment=Adjustment.ALL, feed=DataFeed.SIP)
    df = client.get_stock_bars(request).df
    if df.empty:
        raise ValueError(f"Alpaca returned no prices for {symbol}")
    df = df.xs(symbol, level="symbol")
    # Keep only the New York calendar date.
    df.index = df.index.tz_convert("America/New_York").normalize().tz_localize(None)
    return clean(df)
