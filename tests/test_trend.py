import tomllib
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from algo_trading.cli import main
from algo_trading.config import TrendConfig, load_settings
from algo_trading.trend import run_trend_backtest

CFG = TrendConfig(trend_days=3, max_position_pct=1.0)


def bars(pairs):
    return pd.DataFrame([{"open": float(o), "high": max(o, c) + 1., "low": min(o, c) - 1.,
                          "close": float(c), "volume": 1.} for o, c in pairs],
                        index=pd.bdate_range("2024-01-01", periods=len(pairs)))


UP_THEN_DOWN = [(10, 10), (10, 10), (10, 13), (14, 15), (15, 9), (8, 8), (8, 7)]


def test_trades_at_next_open_and_profit_adds_up():
    r = run_trend_backtest(bars(UP_THEN_DOWN), CFG, slippage_bps=0)
    t, = r.trades.itertuples()
    assert (t.entry_price, t.exit_price, t.reason) == (14, 8, "below average")
    assert r.equity.iloc[-1] == pytest.approx(100_000 + t.pnl)


def test_costs_make_both_fills_worse_and_never_borrows():
    r = run_trend_backtest(bars(UP_THEN_DOWN), CFG, slippage_bps=100)
    t = r.trades.iloc[0]
    assert t.entry_price == pytest.approx(14.14) and t.exit_price == pytest.approx(7.92)
    assert t.qty * t.entry_price <= 100_000


def test_open_trade_closes_at_end():
    r = run_trend_backtest(bars(UP_THEN_DOWN[:4]), CFG, slippage_bps=0)
    assert r.trades.iloc[0].reason == "end of data" and r.trades.iloc[0].exit_price == 15


def test_no_lookahead():
    """Changing the future must not change the past."""
    c = 100 + np.cumsum(np.random.default_rng(1).normal(0, 1, 300))
    b = bars([(x, x) for x in c])
    changed = b.copy()
    changed.iloc[200:, :4] *= 2
    a, z = run_trend_backtest(b, CFG), run_trend_backtest(changed, CFG)
    assert len(a.trades) > 5
    pd.testing.assert_series_equal(a.equity[:b.index[199]], z.equity[:b.index[199]])


def test_start_date_and_too_little_data():
    b = bars(UP_THEN_DOWN)
    assert run_trend_backtest(b, CFG, start=b.index[3]).equity.index[0] == b.index[3]
    with pytest.raises(ValueError, match="Not enough"):
        run_trend_backtest(b[:3], CFG)


def test_settings(tmp_path):
    path = Path(__file__).parent.parent / "config.toml"
    assert set(tomllib.loads(path.read_text())["trend"]) == set(asdict(TrendConfig()))
    p = tmp_path / "c.toml"
    p.write_text("[trend]\ntrend_days=1")
    with pytest.raises(ValueError):
        load_settings(p)


def test_command_line(tmp_path, capsys):
    prices, cfg = tmp_path / "p.csv", tmp_path / "c.toml"
    bars(UP_THEN_DOWN).to_csv(prices, index_label="date")
    cfg.write_text(f'[trend]\ntrend_days=3\n[backtest]\ncsv="{prices}"\nstart="2024-01-01"\n')
    assert main(["backtest", "--strategy", "trend", "--config", str(cfg)]) == 0
    assert "trend strategy" in capsys.readouterr().out
    assert main(["trade", "--strategy", "trend", "--config", str(cfg)]) == 1
