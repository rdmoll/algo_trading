"""Momentum rotation: each month, hold the few symbols that rose the most lately.

At each month's last close, rank the symbols by their return over the past
lookback_days. Hold the top `hold` of them in equal shares, but only those that rose
(when `absolute` is on); a slot with no such symbol stays in cash. Trades happen at the
next day's open, so the backtest never peeks at the future.

Symbols that stay in the top group are left alone; only the ones that drop out are sold,
and newcomers get an equal share of the account. Prices are lined up on the days every
symbol has a price, so a mix of stocks and crypto uses stock-market days.
"""
import pandas as pd

from .backtest import BacktestResult, summarize
from .config import RotationConfig
from .data import is_crypto, round_down

COLUMNS = ["symbol", "entry_date", "exit_date", "qty", "entry_price", "exit_price", "pnl",
           "return", "reason"]


def align(prices: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(opens, closes): one column per symbol, on the days that every symbol has a price."""
    opens = pd.concat({s: b["open"] for s, b in prices.items()}, axis=1, join="inner")
    closes = pd.concat({s: b["close"] for s, b in prices.items()}, axis=1, join="inner")
    if opens.empty:
        raise ValueError("The symbols share no days with prices")
    return opens, closes


def month_ends(index: pd.DatetimeIndex) -> pd.Series:
    """True on the last day of each month in the data (not the very last row)."""
    months = index.to_period("M")
    return pd.Series(list(months[1:] != months[:-1]) + [False], index=index)


def picks(momentum: pd.Series, cfg: RotationConfig) -> list:
    """The symbols to hold, best first."""
    ranked = momentum.dropna().sort_values(ascending=False)
    if cfg.absolute:
        ranked = ranked[ranked > 0]
    return list(ranked.index[:cfg.hold])


def run_rotation_backtest(prices: dict, cfg: RotationConfig, cash: float = 100_000.0,
                          slippage_bps: float = 2.0, start=None) -> BacktestResult:
    """`prices` maps each symbol to its daily bars. The benchmark is buying and holding
    cfg.benchmark, which must be one of the symbols."""
    if cfg.benchmark not in prices:
        raise ValueError(f"The benchmark {cfg.benchmark} must be one of the symbols")
    opens, closes = align(prices)
    momentum = closes / closes.shift(cfg.lookback_days) - 1
    ready = momentum.notna().all(axis=1)
    if start is not None:
        ready &= closes.index >= pd.Timestamp(start)
    if ready.sum() < 2:
        raise ValueError(f"Not enough data: need over {cfg.lookback_days + 1} days that all "
                         "the symbols share")
    first = int(ready.to_numpy().argmax())
    initial, slip = cash, slippage_bps / 10_000
    dates, rebalance = list(closes.index), month_ends(closes.index).tolist()
    fractional = {s: is_crypto(s) for s in prices}

    held = {}  # symbol -> (qty, entry price, entry date)
    trades, curve, days_in = [], {dates[first]: cash}, 0
    # Start invested: pick on the first day, as if it were a month end.
    target = picks(momentum.iloc[first], cfg)

    def sell(symbol, date, raw_price, reason):
        nonlocal cash
        qty, entry_price, entry_date = held.pop(symbol)
        price = raw_price * (1 - slip)
        cash += qty * price
        trades.append({"symbol": symbol, "entry_date": entry_date, "exit_date": date,
                       "qty": qty, "entry_price": entry_price, "exit_price": price,
                       "pnl": qty * (price - entry_price),
                       "return": price / entry_price - 1, "reason": reason})

    for i in range(first + 1, len(dates)):
        date, row_open, row_close = dates[i], opens.iloc[i], closes.iloc[i]
        if target is not None:
            for symbol in [s for s in held if s not in target]:
                sell(symbol, date, row_open[symbol], "dropped out")
            equity = cash + sum(q * row_open[s] for s, (q, _, _) in held.items())
            for symbol in [s for s in target if s not in held]:
                price = row_open[symbol] * (1 + slip)
                budget = min(equity * cfg.max_position_pct / cfg.hold, cash)
                qty = round_down(budget / price, fractional[symbol])
                if qty:
                    cash -= qty * price
                    held[symbol] = (qty, price, date)
            target = None
        days_in += bool(held)
        if i == len(dates) - 1:
            for symbol in list(held):
                sell(symbol, date, row_close[symbol], "end of data")
        elif rebalance[i]:
            target = picks(momentum.iloc[i], cfg)
        curve[date] = cash + sum(q * row_close[s] for s, (q, _, _) in held.items())

    bench = closes[cfg.benchmark].iloc[first:]
    return summarize(pd.Series(curve, name="equity"),
                     (initial * bench / bench.iloc[0]).rename("buy_and_hold"),
                     trades, days_in, columns=COLUMNS)
