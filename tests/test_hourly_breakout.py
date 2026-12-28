import tomllib
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from algo_trading.hourly_breakout import position_size, run_hourly_breakout_backtest
from algo_trading.cli import main
from algo_trading.config import HourlyBreakoutConfig, load_settings
from algo_trading.data import load_hour_csv

CFG = HourlyBreakoutConfig(entry_hours=3, exit_hours=2, trend_hours=3, vol_hours=2, stop_vols=50.0,
                     risk_pct=0.99, max_position_pct=1.0)
ROOT = Path(__file__).parent.parent


def bars(pairs):
    return pd.DataFrame([{"open": float(o), "high": max(o, c) + 1., "low": min(o, c) - 1.,
                          "close": float(c), "volume": 1.} for o, c in pairs],
                        index=pd.date_range("2024-01-01", periods=len(pairs), freq="h"))


# Breaks out at the 13 close, buys at 14; the 11 close is a new low, sells at 10.5.
UP_THEN_DOWN = [(10, 10), (10, 10.1), (10, 10), (10, 13), (14, 15), (15, 14), (14, 11),
                (10.5, 10), (10, 10)]


def random_bars(n=600, seed=1):
    c = 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0, 0.01, n)))
    return bars(list(zip(np.r_[c[0], c[:-1]], c)))


def test_trades_at_next_open_and_profit_adds_up():
    r = run_hourly_breakout_backtest(bars(UP_THEN_DOWN), CFG, slippage_bps=0)
    t, = r.trades.itertuples()
    assert (t.entry_price, t.exit_price, t.reason) == (14, 10.5, "exit signal")
    assert r.equity.iloc[-1] == pytest.approx(100_000 + t.pnl)


def test_fractional_size_costs_and_no_borrowing():
    r = run_hourly_breakout_backtest(bars(UP_THEN_DOWN), CFG, cash=5, slippage_bps=100)
    t = r.trades.iloc[0]
    assert t.entry_price == pytest.approx(14.14) and t.exit_price == pytest.approx(10.395)
    assert 0 < t.qty < 1 and t.qty * t.entry_price <= 5


def test_stop_loss_and_risk_size():
    cfg = HourlyBreakoutConfig(entry_hours=3, exit_hours=100, trend_hours=3, vol_hours=100,
                         stop_vols=2.0, max_position_pct=0.95)
    b = random_bars()
    stopped = run_hourly_breakout_backtest(b, cfg, slippage_bps=0).trades.query("reason == 'stop-loss'")
    assert len(stopped) > 3
    for t in stopped.itertuples():  # sold at the open after a close at or below the stop
        assert b["open"][t.exit_date] == t.exit_price < t.entry_price
    assert position_size(100_000, 50_000, 0.05, cfg) == pytest.approx(0.4)  # 1% / 5% = 20%
    assert position_size(100_000, 50_000, 0.001, cfg) == pytest.approx(1.9)  # capped at 95%


def test_false_spikes_in_highs_and_lows_change_nothing():
    b = random_bars()
    spiked = b.copy()
    spiked.iloc[::7, 1] *= 1.5
    spiked.iloc[::5, 2] *= 0.1
    a, z = run_hourly_breakout_backtest(b, CFG), run_hourly_breakout_backtest(spiked, CFG)
    pd.testing.assert_series_equal(a.equity, z.equity)


def test_no_lookahead():
    """Changing the future must not change the past."""
    b = random_bars()
    changed = b.copy()
    changed.iloc[400:, :4] *= 2
    a, z = run_hourly_breakout_backtest(b, CFG), run_hourly_breakout_backtest(changed, CFG)
    assert len(a.trades) > 5
    pd.testing.assert_series_equal(a.equity[:b.index[399]], z.equity[:b.index[399]])


def test_open_trade_closes_at_end_start_date_and_too_little_data():
    b = bars(UP_THEN_DOWN)
    assert run_hourly_breakout_backtest(b[:5], CFG, slippage_bps=0).trades.iloc[0].reason == "end of data"
    assert run_hourly_breakout_backtest(b, CFG, start=b.index[4]).equity.index[0] == b.index[4]
    with pytest.raises(ValueError, match="Not enough"):
        run_hourly_breakout_backtest(b[:3], CFG)


def test_sharpe_uses_daily_changes_and_a_365_day_year():
    r = run_hourly_breakout_backtest(random_bars(), CFG)
    daily = r.equity.resample("D").last().pct_change().dropna()
    assert r.stats["strategy"]["sharpe"] == pytest.approx(daily.mean() / daily.std() * 365 ** 0.5)


def test_shipped_settings():
    path = ROOT / "hourly-btc.toml"
    shipped = tomllib.loads(path.read_text())["hourly_breakout"]
    assert set(shipped) == set(asdict(HourlyBreakoutConfig()))
    load_settings(path)


@pytest.mark.parametrize("text", ["entry_hours=0", "vol_hours=1", "stop_vols=0", "risk_pct=1.0"])
def test_bad_settings(tmp_path, text):
    p = tmp_path / "c.toml"
    p.write_text(f"[hourly_breakout]\n{text}")
    with pytest.raises(ValueError):
        load_settings(p)


def test_hour_csv_is_read_as_utc(tmp_path):
    p = tmp_path / "h.csv"
    p.write_text("timestamp,open,high,low,close,volume\n2024-01-01 01:00:00+01:00,1,1,1,1,0\n")
    assert load_hour_csv(p).index[0] == pd.Timestamp("2024-01-01 00:00")


def test_command_line(tmp_path, capsys):
    prices, cfg = tmp_path / "p.csv", tmp_path / "c.toml"
    random_bars(1500).to_csv(prices, index_label="timestamp")
    text = f'[strategy]\nsymbol="BTC/USD"\n[backtest]\nhour_csv="{prices}"\nstart="2024-01-01"\n'
    cfg.write_text(text)
    assert main(["backtest", "--strategy", "hourly-breakout", "--config", str(cfg)]) == 0
    assert "hourly-breakout strategy" in capsys.readouterr().out
    assert main(["trade", "--strategy", "hourly-breakout", "--config", str(cfg)]) == 1
    cfg.write_text(text.replace("BTC/USD", "SPY"))
    assert main(["backtest", "--strategy", "hourly-breakout", "--config", str(cfg)]) == 1
