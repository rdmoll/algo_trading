import pandas as pd
import pytest

from algo_trading.backtest import run_backtest
from algo_trading.config import AlpacaConfig, StrategyConfig
from algo_trading.strategy import Action, decide, position_size, rsi

CFG = StrategyConfig(trend_days=3, rsi_days=2, rsi_entry=80, exit_days=2)


def bars(rows):
    return pd.DataFrame([dict(zip(("open", "high", "low", "close"), r), volume=1) for r in rows],
                        index=pd.bdate_range("2024-01-01", periods=len(rows))).astype(
                            {"open": float, "high": float, "low": float, "close": float})


# Day 4 closes above its 3-day average after a dip: a buy signal.
SETUP = [(90, 91, 89, 90), (90, 101, 90, 100), (100, 112, 100, 110), (110, 111, 105, 106)]


def test_rsi_limits():
    assert rsi(pd.Series([1., 2, 3, 4]), 2).iloc[-1] == 100
    assert rsi(pd.Series([4., 3, 2, 1]), 2).iloc[-1] == 0
    assert rsi(pd.Series([5., 5, 5, 5]), 2).iloc[-1] == 50


def test_decide():
    cfg = StrategyConfig()
    row = {"close": 100, "trend": 90, "rsi": 5, "exit_avg": 101}
    assert decide(row, False, cfg) is Action.BUY
    assert decide({**row, "trend": 110}, False, cfg) is Action.HOLD
    assert decide({**row, "rsi": 20}, False, cfg) is Action.HOLD
    assert decide(row, True, cfg) is Action.HOLD
    assert decide({**row, "exit_avg": 99}, True, cfg) is Action.SELL
    assert decide({**row, "trend": float("nan")}, False, cfg) is Action.HOLD


def test_position_size():
    assert position_size(100_000, 100_000, 500, StrategyConfig()) == 66
    assert position_size(100_000, 10_000, 500, StrategyConfig()) == 19
    assert position_size(100, 100, 500, StrategyConfig()) == 0


def test_buys_next_open_and_exits_next_open():
    b = bars(SETUP + [(105, 109, 104, 108), (107, 108, 106, 107)])
    t = run_backtest(b, CFG, slippage_bps=0).trades.iloc[0]
    assert (t.entry_price, t.exit_price, t.reason) == (105, 107, "exit signal")


def test_stop_fills_at_stop():
    b = bars(SETUP + [(104, 104, 100, 101)])
    t = run_backtest(b, CFG, slippage_bps=0).trades.iloc[0]
    assert t.reason == "stop-loss" and t.exit_price == 102.82


def test_stop_gap_fills_at_open():
    b = bars(SETUP + [(104, 104, 103, 103.5), (95, 96, 94, 95)])
    t = run_backtest(b, CFG, slippage_bps=0).trades.iloc[0]
    assert t.reason == "stop-loss" and t.exit_price == 95


def test_gap_below_stop_skips_entry():
    assert run_backtest(bars(SETUP + [(100, 101, 99, 100)]), CFG).trades.empty


def test_no_lookahead():
    """Changing the future must not change the past."""
    import numpy as np
    c = 100 + np.cumsum(np.random.default_rng(1).normal(0.1, 1, 300))
    b = bars([(x, x + 1, x - 1, x) for x in c])
    changed = b.copy()
    changed.iloc[200:, :4] *= 2
    a, z = run_backtest(b, CFG).equity, run_backtest(changed, CFG).equity
    cut = b.index[199]
    assert len(run_backtest(b, CFG).trades) > 5
    pd.testing.assert_series_equal(a[:cut], z[:cut])


def test_equity_matches_trade_profit():
    r = run_backtest(bars(SETUP + [(105, 109, 104, 108), (107, 108, 106, 107)]), CFG)
    assert r.equity.iloc[-1] == pytest.approx(100_000 + r.trades.pnl.sum())


def test_live_needs_confirmation(monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "x")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "x")
    monkeypatch.setenv("ALPACA_PAPER", "false")
    monkeypatch.delenv("CONFIRM_LIVE_TRADING", raising=False)
    with pytest.raises(ValueError):
        AlpacaConfig.from_env()
