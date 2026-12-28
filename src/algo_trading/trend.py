"""Trend filter: own the symbol while it is above its long-term average, else hold cash.

A signal from one day's close is traded at the next day's open, so the backtest never
peeks at the future. There is no stop-loss: dropping below the average is the exit.
Leftover cash earns no interest.
"""

import pandas as pd

from .backtest import BacktestResult, _curve_stats
from .config import TrendConfig
from .data import round_down


def wants_to_own(bars: pd.DataFrame, cfg: TrendConfig) -> pd.Series:
    """True/False for each day, or missing until there is enough history."""
    average = bars["close"].rolling(cfg.trend_days).mean()
    return (bars["close"] > average).astype(object).where(average.notna(), None)


def run_trend_backtest(bars: pd.DataFrame, cfg: TrendConfig, cash: float = 100_000.0,
                       slippage_bps: float = 2.0, start=None,
                       fractional: bool = False) -> BacktestResult:
    """fractional allows buying part of a unit, as with crypto."""
    signal = wants_to_own(bars, cfg)
    ready = signal.notna()
    if start is not None:
        ready &= bars.index >= pd.Timestamp(start)
    if ready.sum() < 2:
        raise ValueError(f"Not enough data: need over {cfg.trend_days} daily bars")
    first = int(ready.to_numpy().argmax())
    initial, slip = cash, slippage_bps / 10_000
    opens, closes, want = bars["open"].tolist(), bars["close"].tolist(), signal.tolist()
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
        own = want[i - 1]
        if qty and not own:
            close_trade(dates[i], opens[i], "below average")
        elif not qty and own:
            price = opens[i] * (1 + slip)
            qty = round_down(cash * cfg.max_position_pct / price, fractional)
            if qty:
                entry_price, entry_date = price, dates[i]
                cash -= qty * price
        held_days += qty > 0
        if i == len(dates) - 1 and qty:
            close_trade(dates[i], closes[i], "end of data")
        curve[dates[i]] = cash + qty * closes[i]

    equity = pd.Series(curve, name="equity")
    held = bars["close"].iloc[first:]
    benchmark = (initial * held / held.iloc[0]).rename("buy_and_hold")
    table = pd.DataFrame(trades, columns=["entry_date", "exit_date", "qty", "entry_price",
                                          "exit_price", "pnl", "return", "reason"])
    wins, losses = table.loc[table.pnl > 0, "pnl"].sum(), -table.loc[table.pnl < 0, "pnl"].sum()
    stats = {
        "strategy": _curve_stats(equity),
        "buy_and_hold": _curve_stats(benchmark),
        "trades": len(table),
        "win_rate": float((table.pnl > 0).mean()) if len(table) else 0.0,
        "profit_factor": float(wins / losses) if losses else float("inf") if wins else 0.0,
        "stopped_out": 0,
        "time_in_market": held_days / (len(equity) - 1),
    }
    return BacktestResult(equity, table, benchmark, stats)
