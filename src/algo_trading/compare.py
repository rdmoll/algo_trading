"""Run every daily strategy on the same prices and costs, and line up the results.

The newest years are held back as a test period. Tune a strategy's settings while
looking only at the earlier, "tuning" years, then check the test years once. A strategy
that only does well in the years it was tuned on has probably been fitted to noise.

Each period starts fresh with the same cash. Earlier prices are still used to warm up
the averages, so a period's first trade can come on its first day.
"""
from datetime import date, timedelta

import pandas as pd

from .backtest import BacktestResult, run_backtest
from .breakout import run_breakout_backtest
from .config import BacktestConfig, Settings
from .data import is_crypto
from .rotation import align, run_rotation_backtest
from .trend import run_trend_backtest


def _rsi(bars, settings, bt, start):
    return run_backtest(bars, settings.strategy, bt.cash, bt.slippage_bps, start,
                        is_crypto(settings.strategy.symbol))


def _trend(bars, settings, bt, start):
    return run_trend_backtest(bars, settings.trend, bt.cash, bt.slippage_bps, start,
                              is_crypto(settings.strategy.symbol))


def _breakout(bars, settings, bt, start):
    return run_breakout_backtest(bars, settings.breakout, bt.cash, bt.slippage_bps, start,
                                 is_crypto(settings.strategy.symbol))


# Daily strategies that trade one symbol. Each takes (bars, settings, backtest config, start).
DAILY = {"rsi": _rsi, "trend": _trend, "breakout": _breakout}

COLUMNS = ["period", "first_day", "last_day", "name", "total_return", "cagr",
           "max_drawdown", "sharpe", "trades", "win_rate", "time_in_market"]


def warmup_days(settings: Settings) -> int:
    """Daily bars needed before the first trade, for the longest average."""
    return max(settings.strategy.trend_days, settings.trend.trend_days,
               settings.breakout.entry_days, settings.breakout.exit_days,
               settings.breakout.trend_days,
               settings.rotation.lookback_days) + 1


def split_dates(bars: pd.DataFrame, bt: BacktestConfig):
    """[(period name, first day, last day)] for the whole run, tuning years and test years."""
    start = pd.Timestamp(bt.start)
    last = bars.index[-1]
    if bt.test_start:
        test = pd.Timestamp(bt.test_start)
    else:
        test = pd.Timestamp(last.date() - timedelta(days=round(bt.test_years * 365.25)))
    if not start < test <= last:
        raise ValueError(f"The test period must start after {start:%Y-%m-%d} and by "
                         f"{last:%Y-%m-%d}, the last price; it starts {test:%Y-%m-%d}")
    return [("all", start, last), ("tuning", start, test - pd.Timedelta(days=1)),
            ("test", test, last)]


def _row(period, name, curve_stats, result: BacktestResult | None):
    row = {"period": period, "name": name, **curve_stats}
    if result is not None:
        row.update(first_day=result.equity.index[0], last_day=result.equity.index[-1],
                   trades=result.stats["trades"], win_rate=result.stats["win_rate"],
                   time_in_market=result.stats["time_in_market"])
    return row


def compare(bars: pd.DataFrame, settings: Settings, bt: BacktestConfig,
            names=None) -> pd.DataFrame:
    """One row per period and strategy, plus a buy-and-hold row for each period."""
    names = list(names or DAILY)
    unknown = [n for n in names if n not in DAILY]
    if unknown:
        raise ValueError(f"Unknown strategy: {', '.join(unknown)}; choose from {', '.join(DAILY)}")

    def run(first, last):
        window = bars[bars.index <= last]
        return [(name, DAILY[name](window, settings, bt, first)) for name in names]
    return _table(bars.index, bt, run)


def compare_rotation(prices: dict, settings: Settings, bt: BacktestConfig) -> pd.DataFrame:
    """The same periods and rows for momentum rotation across settings.rotation.symbols."""
    _, closes = align(prices)

    def run(first, last):
        window = {s: b[b.index <= last] for s, b in prices.items()}
        return [("rotation", run_rotation_backtest(window, settings.rotation, bt.cash,
                                                   bt.slippage_bps, first))]
    return _table(closes.index, bt, run)


def _table(index, bt, run) -> pd.DataFrame:
    """run(first day, last day) gives [(name, result)]; buy & hold comes from the first."""
    rows = []
    for period, first, last in split_dates(pd.DataFrame(index=index), bt):
        results = run(first, last)
        for name, result in results:
            rows.append(_row(period, name, result.stats["strategy"], result))
        hold = results[0][1]
        rows.append(_row(period, "buy & hold", hold.stats["buy_and_hold"], hold)
                    | {"trades": 1, "win_rate": float("nan"), "time_in_market": 1.0})
    return pd.DataFrame(rows, columns=COLUMNS)


TITLES = {"all": "Whole run", "tuning": "Tuning years (adjust settings using these)",
          "test": "Test years (held back: check, don't tune)"}


def format_summary(tables: dict) -> str:
    """Test-year Sharpe ratios: one row per symbol, one column per strategy."""
    test = pd.concat(tables, names=["symbol"]).reset_index(level=0)
    test = test[test.period == "test"]
    grid = test.pivot(index="symbol", columns="name", values="sharpe")
    names = [n for n in test.name.unique()]
    grid = grid.loc[list(tables), names]
    width = max(10, *(len(s) + 2 for s in grid.index))
    lines = ["Sharpe ratio in the test years (higher is better; compare each row "
             "with buy & hold)", f"{'':{width}}" + "".join(f"{n:>12}" for n in names)]
    for symbol, row in grid.iterrows():
        lines.append(f"{symbol:{width}}" + "".join(f"{v:>12.2f}" for v in row))
    return "\n".join(lines)


def format_comparison(table: pd.DataFrame, title: str) -> str:
    lines = [title]
    for period, group in table.groupby("period", sort=False):
        first, last = group.first_day.iloc[0], group.last_day.iloc[0]
        lines += ["", f"{TITLES[period]}: {first:%Y-%m-%d} to {last:%Y-%m-%d}",
                  f"{'':12}{'Per year':>10}{'Worst drop':>12}{'Sharpe':>8}"
                  f"{'Trades':>8}{'In market':>11}"]
        for r in group.itertuples():
            lines.append(f"{r.name:12}{r.cagr:>10.1%}{r.max_drawdown:>12.1%}{r.sharpe:>8.2f}"
                         f"{r.trades:>8}{r.time_in_market:>11.0%}")
    test = table[table.period == "test"].set_index("name")
    hold = test.loc["buy & hold"]
    beat = [n for n in test.index if n != "buy & hold" and test.loc[n, "sharpe"] > hold.sharpe]
    lines += ["", "Beat buy & hold on Sharpe ratio in the test years: "
              + (", ".join(beat) if beat else "none")]
    return "\n".join(lines)
