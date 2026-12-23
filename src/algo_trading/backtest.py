"""Replay the strategy on past daily prices.

To avoid peeking at the future, a signal from one day's close is traded at the
next day's open. Leftover cash earns no interest.
"""
from dataclasses import dataclass

import pandas as pd

from .config import StrategyConfig
from .strategy import Action, add_indicators, decide, position_size, stop_price


@dataclass
class BacktestResult:
    equity: pd.Series
    trades: pd.DataFrame
    benchmark: pd.Series
    stats: dict


def periods_per_year(index: pd.DatetimeIndex) -> int:
    """Trading days a year: 365 if prices include weekends (crypto), else 252."""
    return 365 if (index.day_of_week >= 5).any() else 252


def _curve_stats(curve: pd.Series) -> dict:
    daily = curve.pct_change().dropna()
    years = (curve.index[-1] - curve.index[0]).days / 365.25
    growth = curve.iloc[-1] / curve.iloc[0]
    std = daily.std()
    return {
        "total_return": growth - 1,
        "cagr": growth ** (1 / years) - 1 if years > 0 else 0.0,
        "max_drawdown": (curve / curve.cummax() - 1).min(),
        "sharpe": daily.mean() / std * periods_per_year(curve.index) ** 0.5 if std > 0 else 0.0,
    }


TRADE_COLUMNS = ["entry_date", "exit_date", "qty", "entry_price", "exit_price", "pnl",
                 "return", "reason"]


def summarize(equity: pd.Series, benchmark: pd.Series, trades: list, held_days: int,
              stopped_out: int = 0, columns=TRADE_COLUMNS) -> BacktestResult:
    """Package a daily backtest: the equity curve, a trade table and the usual stats."""
    table = pd.DataFrame(trades, columns=columns)
    wins, losses = table.loc[table.pnl > 0, "pnl"].sum(), -table.loc[table.pnl < 0, "pnl"].sum()
    stats = {
        "strategy": _curve_stats(equity),
        "buy_and_hold": _curve_stats(benchmark),
        "trades": len(table),
        "win_rate": float((table.pnl > 0).mean()) if len(table) else 0.0,
        "profit_factor": float(wins / losses) if losses else float("inf") if wins else 0.0,
        "stopped_out": stopped_out,
        "time_in_market": held_days / (len(equity) - 1),
    }
    return BacktestResult(equity, table, benchmark, stats)


def run_backtest(bars: pd.DataFrame, cfg: StrategyConfig, cash: float = 100_000.0,
                 slippage_bps: float = 2.0, start=None, fractional: bool = False) -> BacktestResult:
    """slippage_bps makes each fill worse: 2 = 0.02%. `start` is the first trade date.

    fractional allows buying part of a unit, as with crypto.
    """
    data = add_indicators(bars, cfg)
    ready = data[["trend", "exit_avg", "rsi"]].notna().all(axis=1)
    if start is not None:
        ready &= data.index >= pd.Timestamp(start)
    if ready.sum() < 2:
        raise ValueError(f"Not enough data: need over {cfg.trend_days + 1} daily bars")
    first = int(ready.to_numpy().argmax())
    initial = cash
    slip = slippage_bps / 10_000
    rows = data.to_dict("records")
    dates = list(data.index)

    qty, stop, entry_price, entry_date, held_days = 0, 0.0, 0.0, None, 0
    pending = decide(rows[first], False, cfg)
    curve, trades = [(dates[first], cash)], []

    def close_trade(date, raw_price, reason):
        nonlocal cash, qty
        price = raw_price * (1 - slip)
        cash += qty * price
        trades.append({"entry_date": entry_date, "exit_date": date, "qty": qty,
                       "entry_price": entry_price, "exit_price": price,
                       "pnl": qty * (price - entry_price),
                       "return": price / entry_price - 1, "reason": reason})
        qty = 0

    for i in range(first + 1, len(rows)):
        row, prev, date = rows[i], rows[i - 1], dates[i]
        if qty and pending is Action.SELL:
            close_trade(date, row["open"], "exit signal")
        elif not qty and pending is Action.BUY:
            planned_stop = stop_price(prev["close"], cfg)
            # If price opens below the stop, the trade is skipped.
            if row["open"] > planned_stop:
                size = position_size(cash, cash, prev["close"], cfg, fractional)
                price = row["open"] * (1 + slip)
                if size and size * price <= cash:
                    qty, stop, entry_price, entry_date = size, planned_stop, price, date
                    cash -= qty * price
        if qty:
            held_days += 1
            if row["low"] <= stop:
                # If price gaps below the stop, we only get the open price.
                close_trade(date, min(row["open"], stop), "stop-loss")
        pending = decide(row, qty > 0, cfg)
        if i == len(rows) - 1 and qty:
            close_trade(date, row["close"], "end of data")
        curve.append((date, cash + qty * row["close"]))

    equity = pd.Series(dict(curve), name="equity")
    closes = data["close"].iloc[first:]
    benchmark = (initial * closes / closes.iloc[0]).rename("buy_and_hold")
    table = pd.DataFrame(trades, columns=["entry_date", "exit_date", "qty", "entry_price",
                                          "exit_price", "pnl", "return", "reason"])
    wins, losses = table.loc[table.pnl > 0, "pnl"].sum(), -table.loc[table.pnl < 0, "pnl"].sum()
    stats = {
        "strategy": _curve_stats(equity),
        "buy_and_hold": _curve_stats(benchmark),
        "trades": len(table),
        "win_rate": float((table.pnl > 0).mean()) if len(table) else 0.0,
        "profit_factor": float(wins / losses) if losses else float("inf") if wins else 0.0,
        "stopped_out": int((table.reason == "stop-loss").sum()),
        "time_in_market": held_days / (len(equity) - 1),
    }
    return BacktestResult(equity, table, benchmark, stats)


def format_report(r: BacktestResult) -> str:
    s, b = r.stats["strategy"], r.stats["buy_and_hold"]
    lines = [f"{r.equity.index[0]:%Y-%m-%d} to {r.equity.index[-1]:%Y-%m-%d}",
             f"{'':20}{'Strategy':>12}{'Buy & hold':>12}"]
    for label, key in (("Total return", "total_return"), ("Return per year", "cagr"),
                       ("Worst drop", "max_drawdown")):
        lines.append(f"{label:20}{s[key]:>12.1%}{b[key]:>12.1%}")
    lines.append(f"{'Sharpe ratio':20}{s['sharpe']:>12.2f}{b['sharpe']:>12.2f}")
    lines += ["", f"Trades          {r.stats['trades']}",
              f"Winning trades  {r.stats['win_rate']:.1%}",
              f"Profit factor   {r.stats['profit_factor']:.2f}  (money won / money lost)",
              f"Stopped out     {r.stats['stopped_out']}",
              f"Time in market  {r.stats['time_in_market']:.1%} of "
              f"{r.stats.get('time_unit', 'days')}"]
    if "avg_trade" in r.stats:
        lines.append(f"Average trade   ${r.stats['avg_trade']:,.2f}  "
                     f"(${r.stats['avg_per_share']:.3f} per share)")
    return "\n".join(lines)
