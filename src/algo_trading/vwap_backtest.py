"""Replay the VWAP strategy on past minute bars.

To avoid peeking at the future, a signal from one bar's close is traded at the next
bar's open. A stop fills at the stop price, or at the open if price gaps through it.
Each day ends flat: at the first bar at or after flatten_time, or at the last bar's
close on short days.
"""
import pandas as pd

from .backtest import BacktestResult, _curve_stats
from .config import VwapConfig
from .vwap import Signal, add_vwap, daily_limit_hit, decide, position_size, stop_for

COLUMNS = ["entry_time", "exit_time", "side", "qty", "entry_price", "exit_price", "pnl",
           "return", "reason"]


def run_vwap_backtest(bars: pd.DataFrame, cfg: VwapConfig, cash: float = 100_000.0,
                      slippage_bps: float = 2.0, start=None) -> BacktestResult:
    """`bars` are regular-session minute bars; `start` is the first trade date."""
    data = add_vwap(bars)
    if start is not None:
        data = data[data.index >= pd.Timestamp(start)]
    if data.empty:
        raise ValueError("No minute prices in the chosen dates")
    initial, slip = cash, slippage_bps / 10_000
    _, _, flatten = cfg.times
    idx = data.index
    days = idx.normalize()
    times = idx.time
    last_of_day = list(days[1:] != days[:-1]) + [True]
    rows = data.to_dict("records")

    qty = 0                      # signed: + long, - short
    stop = entry_price = 0.0
    entry_time = None
    pending, pending_stop = Signal.HOLD, 0.0
    entries, held_bars = 0, 0
    day_start, halted = cash, False
    trades, curve = [], {}

    def close_trade(when, raw_price, reason):
        nonlocal cash, qty
        side = 1 if qty > 0 else -1
        price = raw_price * (1 - side * slip)
        cash += qty * price
        trades.append({"entry_time": entry_time, "exit_time": when,
                       "side": "long" if side > 0 else "short", "qty": abs(qty),
                       "entry_price": entry_price, "exit_price": price,
                       "pnl": qty * (price - entry_price),
                       "return": side * (price / entry_price - 1), "reason": reason})
        qty = 0

    for i, row in enumerate(rows):
        when, now = idx[i], times[i]
        if i == 0 or days[i] != days[i - 1]:
            entries, pending = 0, Signal.HOLD
            day_start, halted = cash, False  # always flat overnight
        # 1. Act on the last bar's signal at this bar's open.
        if qty and pending is Signal.EXIT:
            close_trade(when, row["open"], "daily loss limit" if halted else "back to vwap")
        elif not qty and pending in (Signal.LONG, Signal.SHORT):
            side = 1 if pending is Signal.LONG else -1
            # If price opens beyond the stop, the trade is skipped.
            if side * (row["open"] - pending_stop) > 0:
                equity = cash
                size = position_size(equity, cash, row["open"], pending_stop, side, cfg)
                if size:
                    qty, stop = side * size, pending_stop
                    entry_price, entry_time = row["open"] * (1 + side * slip), when
                    cash -= qty * entry_price
                    entries += 1
        pending = Signal.HOLD
        # 2. Flatten time.
        if qty and now >= flatten:
            close_trade(when, row["open"], "end of day")
        # 3. Stop-loss inside the bar.
        if qty:
            held_bars += 1
            if qty > 0 and row["low"] <= stop:
                close_trade(when, min(row["open"], stop), "stop-loss")
            elif qty < 0 and row["high"] >= stop:
                close_trade(when, max(row["open"], stop), "stop-loss")
        # 4. Signal from this bar's close.
        if last_of_day[i]:
            if qty:
                close_trade(when, row["close"], "end of day")
            curve[days[i]] = cash
            continue
        side = (qty > 0) - (qty < 0)
        # Once the daily limit is hit, close any trade and stop until tomorrow.
        halted = halted or daily_limit_hit(cash + qty * row["close"], day_start, cfg)
        if halted:
            pending = Signal.EXIT if qty else Signal.HOLD
            continue
        pending = decide(row, side, cfg, now, entries)
        if pending in (Signal.LONG, Signal.SHORT):
            pending_stop = stop_for(row, 1 if pending is Signal.LONG else -1, cfg)

    first = days[0] - pd.Timedelta(days=1)
    equity = pd.Series({first: initial, **curve}, name="equity")
    day_close = data["close"].groupby(days).last()
    benchmark = pd.concat([pd.Series({first: initial}),
                           initial * day_close / data["open"].iloc[0]]).rename("buy_and_hold")
    table = pd.DataFrame(trades, columns=COLUMNS)
    wins, losses = table.loc[table.pnl > 0, "pnl"].sum(), -table.loc[table.pnl < 0, "pnl"].sum()
    stats = {
        "strategy": _curve_stats(equity),
        "buy_and_hold": _curve_stats(benchmark),
        "trades": len(table),
        "win_rate": float((table.pnl > 0).mean()) if len(table) else 0.0,
        "profit_factor": float(wins / losses) if losses else float("inf") if wins else 0.0,
        "stopped_out": int((table.reason == "stop-loss").sum()),
        "time_in_market": held_bars / len(rows),
        "time_unit": "minutes",
        "avg_trade": float(table.pnl.mean()) if len(table) else 0.0,
        "avg_per_share": float((table.pnl / table.qty).mean()) if len(table) else 0.0,
    }
    return BacktestResult(equity, table, benchmark, stats)
