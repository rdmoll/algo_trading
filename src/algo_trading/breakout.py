"""Breakout: buy when price closes at a new high, sell when it closes at a new low.

Buy when the close is above the highest high of the previous entry_days days. Sell when
the close is below the lowest low of the previous exit_days days. The exit level rises
as price rises, so it works as a trailing stop. Signals from one day's close are traded
at the next day's open, so the backtest never peeks at the future.
"""
import pandas as pd

from .backtest import BacktestResult, summarize
from .config import BreakoutConfig
from .data import round_down


def channels(bars: pd.DataFrame, cfg: BreakoutConfig) -> pd.DataFrame:
    """Entry and exit levels for each day, from the days before it (not including it).

    With trend_days, `trend` is the average close including that day; buys need a close
    above it. Without, it is 0 so every breakout counts.
    """
    trend = (bars["close"].rolling(cfg.trend_days).mean() if cfg.trend_days
             else pd.Series(0.0, index=bars.index))
    return pd.DataFrame({"upper": bars["high"].rolling(cfg.entry_days).max().shift(1),
                         "lower": bars["low"].rolling(cfg.exit_days).min().shift(1),
                         "trend": trend})


def run_breakout_backtest(bars: pd.DataFrame, cfg: BreakoutConfig, cash: float = 100_000.0,
                          slippage_bps: float = 2.0, start=None,
                          fractional: bool = False) -> BacktestResult:
    """fractional allows buying part of a unit, as with crypto."""
    levels = channels(bars, cfg)
    ready = levels.notna().all(axis=1)
    if start is not None:
        ready &= bars.index >= pd.Timestamp(start)
    if ready.sum() < 2:
        raise ValueError("Not enough data: need over "
                         f"{max(cfg.entry_days, cfg.exit_days, cfg.trend_days) + 1} "
                         "daily bars")
    first = int(ready.to_numpy().argmax())
    initial, slip = cash, slippage_bps / 10_000
    opens, closes = bars["open"].tolist(), bars["close"].tolist()
    upper, lower = levels["upper"].tolist(), levels["lower"].tolist()
    trend = levels["trend"].tolist()
    dates = list(bars.index)

    qty, entry_price, entry_date, held_days = 0, 0.0, None, 0
    curve, trades = {dates[first]: cash}, []

    def close_trade(date, raw_price, reason):
        nonlocal cash, qty
        price = raw_price * (1 - slip)
        cash += qty * price
        trades.append({"entry_date": entry_date, "exit_date": date, "qty": qty,
                       "entry_price": entry_price, "exit_price": price,
                       "pnl": qty * (price - entry_price),
                       "return": price / entry_price - 1, "reason": reason})
        qty = 0

    for i in range(first + 1, len(dates)):
        j = i - 1  # yesterday's close decides today's open
        if qty and closes[j] < lower[j]:
            close_trade(dates[i], opens[i], "new low")
        elif not qty and closes[j] > upper[j] and closes[j] > trend[j]:
            price = opens[i] * (1 + slip)
            qty = round_down(cash * cfg.max_position_pct / price, fractional)
            if qty:
                entry_price, entry_date = price, dates[i]
                cash -= qty * price
        held_days += qty > 0
        if i == len(dates) - 1 and qty:
            close_trade(dates[i], closes[i], "end of data")
        curve[dates[i]] = cash + qty * closes[i]

    held = bars["close"].iloc[first:]
    return summarize(pd.Series(curve, name="equity"),
                     (initial * held / held.iloc[0]).rename("buy_and_hold"), trades, held_days)
