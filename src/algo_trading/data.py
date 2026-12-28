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


def clean_minutes(bars: pd.DataFrame) -> pd.DataFrame:
    """Regular-session minute bars, indexed by bar start in New York time (no time zone).

    Keeps a per-bar `bar_vwap` column when the source has one; VWAP then uses it.
    """
    bars = bars.rename(columns={"vwap": "bar_vwap"})
    extra = ["bar_vwap"] if "bar_vwap" in bars.columns else []
    index = pd.DatetimeIndex(bars.index)
    if index.tz is not None:
        index = index.tz_convert("America/New_York").tz_localize(None)
    bars = bars.set_axis(index)
    minutes = index.hour * 60 + index.minute
    bars = bars[(minutes >= 9 * 60 + 30) & (minutes < 16 * 60)]
    out = clean(bars)
    if extra:
        out["bar_vwap"] = bars["bar_vwap"].astype(float)
        # Some sources leave it blank or zero; fall back to the typical price there.
        typical = (out["high"] + out["low"] + out["close"]) / 3
        out["bar_vwap"] = out["bar_vwap"].where(out["bar_vwap"] > 0, typical)
    return out


def load_minute_csv(path) -> pd.DataFrame:
    """CSV with timestamp,open,high,low,close,volume and optionally vwap.

    Timestamps are bar starts: New York time, or any time zone if it is written in.
    """
    df = pd.read_csv(path)
    if "timestamp" not in df.columns:
        raise ValueError("Minute price file needs a timestamp column")
    raw = df.pop("timestamp")
    try:
        stamps = pd.to_datetime(raw)
    except ValueError:  # offsets change across daylight saving time
        stamps = pd.to_datetime(raw, utc=True)
    return clean_minutes(df.set_axis(pd.DatetimeIndex(stamps)))


def load_alpaca_minutes(client, symbol: str, start: datetime, end: datetime | None = None,
                        feed: str = "sip") -> pd.DataFrame:
    """Minute bars from Alpaca, split-adjusted. Free plans: "sip" needs `end` 15+ minutes ago."""
    from alpaca.data.enums import Adjustment, DataFeed
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame

    request = StockBarsRequest(
        symbol_or_symbols=symbol, timeframe=TimeFrame.Minute, start=start, end=end,
        adjustment=Adjustment.SPLIT, feed=DataFeed.IEX if feed == "iex" else DataFeed.SIP)
    df = client.get_stock_bars(request).df
    if df.empty:
        return pd.DataFrame(columns=COLUMNS, index=pd.DatetimeIndex([]), dtype=float)
    return clean_minutes(df.xs(symbol, level="symbol"))


def load_hour_csv(path) -> pd.DataFrame:
    """CSV with timestamp,open,high,low,close,volume. Timestamps are bar starts in UTC."""
    df = pd.read_csv(path)
    if "timestamp" not in df.columns:
        raise ValueError("Hourly price file needs a timestamp column")
    stamps = pd.DatetimeIndex(pd.to_datetime(df.pop("timestamp"), utc=True))
    return clean(df.set_axis(stamps.tz_localize(None).rename("timestamp")))


def load_alpaca_crypto(symbol: str, start: datetime, end: datetime | None = None,
                       hourly: bool = False) -> pd.DataFrame:
    """Finished daily or hourly crypto bars, by UTC start time. No keys are needed."""
    from alpaca.data.historical import CryptoHistoricalDataClient
    from alpaca.data.requests import CryptoBarsRequest
    from alpaca.data.timeframe import TimeFrame

    request = CryptoBarsRequest(symbol_or_symbols=symbol, start=start, end=end,
                                timeframe=TimeFrame.Hour if hourly else TimeFrame.Day)
    df = CryptoHistoricalDataClient().get_crypto_bars(request).df
    if df.empty:
        raise ValueError(f"Alpaca returned no crypto prices for {symbol}")
    df = df.xs(symbol, level="symbol")
    # The newest bar is still changing.
    df = df[df.index < pd.Timestamp.now(tz="UTC").floor("h" if hourly else "D")]
    df.index = df.index.tz_localize(None)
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
