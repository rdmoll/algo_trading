"""Hourly breakout for crypto: buy new highs in an uptrend, sell new lows. No shorting.

Every rule uses hourly closes, and orders fill at the next hour's open, so the backtest
never peeks at the future. Highs and lows are ignored on purpose: Alpaca's crypto bars
contain false spikes there, while their opens and closes match other exchanges.
That includes the stop-loss, so a fast drop inside an hour can lose more than planned.
"""
import math

import pandas as pd

from .backtest import BacktestResult, _curve_stats
from .config import BreakoutConfig

UNIT = 1e8  # crypto trades in fractions; sizes are rounded down to 0.00000001


def add_signals(bars: pd.DataFrame, cfg: BreakoutConfig) -> pd.DataFrame:
    """Entry and exit signals plus the stop distance. Blank until there is enough history."""
    close = bars["close"]
    earlier = close.shift(1)  # a breakout is measured against the hours before it
    out = pd.DataFrame({
        "high": earlier.rolling(cfg.entry_hours).max(),
        "low": earlier.rolling(cfg.exit_hours).min(),
        "average": close.rolling(cfg.trend_hours).mean(),
        "stop_pct": close.pct_change().rolling(cfg.vol_hours).std() * cfg.stop_vols,
    }, index=bars.index)
    out["ready"] = out.notna().all(axis=1)
    out["buy"] = out["ready"] & (close > out["high"]) & (close > out["average"])
    out["sell"] = out["ready"] & (close < out["low"])
    return out


def position_size(cash: float, price: float, stop_pct: float, cfg: BreakoutConfig) -> float:
    """Units to buy so that a stop-out loses about risk_pct, within max_position_pct."""
    share = cfg.max_position_pct
    if stop_pct > 0:
        share = min(share, cfg.risk_pct / stop_pct)
    return math.floor(cash * share / price * UNIT) / UNIT


def run_breakout_backtest(bars: pd.DataFrame, cfg: BreakoutConfig, cash: float = 100_000.0,
                          slippage_bps: float = 10.0, start=None) -> BacktestResult:
    signals = add_signals(bars, cfg)
    ready = signals["ready"]
    if start is not None:
        ready = ready & (bars.index >= pd.Timestamp(start))
    if ready.sum() < 2:
        need = max(cfg.trend_hours, cfg.entry_hours + 1, cfg.exit_hours + 1, cfg.vol_hours + 1)
        raise ValueError(f"Not enough data: need over {need} hourly bars")
    first = int(ready.to_numpy().argmax())
    initial, slip = cash, slippage_bps / 10_000
    opens, closes = bars["open"].tolist(), bars["close"].tolist()
    buy, sell = signals["buy"].tolist(), signals["sell"].tolist()
    stop_pct, dates = signals["stop_pct"].tolist(), list(bars.index)

    qty, stop, entry_price, entry_date, held = 0.0, 0.0, 0.0, None, 0
    curve, trades = [cash], []

    def close_trade(date, raw_price, reason):
        nonlocal cash, qty
        price = raw_price * (1 - slip)
        cash += qty * price
        trades.append({"entry_date": entry_date, "exit_date": date, "qty": qty,
                       "entry_price": entry_price, "exit_price": price,
                       "pnl": qty * (price - entry_price),
                       "return": price / entry_price - 1, "reason": reason})
        qty = 0.0

    for i in range(first + 1, len(dates)):
        prev = i - 1
        if qty:
            if closes[prev] <= stop:
                close_trade(dates[i], opens[i], "stop-loss")
            elif sell[prev]:
                close_trade(dates[i], opens[i], "exit signal")
        elif buy[prev]:
            planned_stop = closes[prev] * (1 - stop_pct[prev])
            if opens[i] > planned_stop:
                price = opens[i] * (1 + slip)
                qty = position_size(cash, price, stop_pct[prev], cfg)
                if qty:
                    stop, entry_price, entry_date = planned_stop, price, dates[i]
                    cash -= qty * price
        held += qty > 0
        if i == len(dates) - 1 and qty:
            close_trade(dates[i], closes[i], "end of data")
        curve.append(cash + qty * closes[i])

    equity = pd.Series(curve, index=bars.index[first:], name="equity")
    prices = bars["close"].iloc[first:]
    benchmark = (initial * prices / prices.iloc[0]).rename("buy_and_hold")
    table = pd.DataFrame(trades, columns=["entry_date", "exit_date", "qty", "entry_price",
                                          "exit_price", "pnl", "return", "reason"])
    wins, losses = table.loc[table.pnl > 0, "pnl"].sum(), -table.loc[table.pnl < 0, "pnl"].sum()
    stats = {
        "strategy": _hourly_stats(equity),
        "buy_and_hold": _hourly_stats(benchmark),
        "trades": len(table),
        "win_rate": float((table.pnl > 0).mean()) if len(table) else 0.0,
        "profit_factor": float(wins / losses) if losses else float("inf") if wins else 0.0,
        "stopped_out": int((table.reason == "stop-loss").sum()),
        "time_in_market": held / (len(equity) - 1),
        "time_unit": "hours",
    }
    return BacktestResult(equity, table, benchmark, stats)


def _hourly_stats(curve: pd.Series) -> dict:
    """Worst drop from every hour; Sharpe from daily changes, over crypto's 365-day year."""
    daily = curve.resample("D").last().ffill()
    return _curve_stats(curve) | {"sharpe": _curve_stats(daily, 365)["sharpe"]}
