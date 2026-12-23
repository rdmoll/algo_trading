from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from algo_trading.backtest import run_backtest
from algo_trading.cli import main
from algo_trading.compare import compare, format_comparison, split_dates
from algo_trading.config import (BacktestConfig, Settings, StrategyConfig, TrendConfig,
                                 VwapConfig)

SETTINGS = Settings(StrategyConfig(trend_days=20, exit_days=3), BacktestConfig(),
                    VwapConfig(), TrendConfig(trend_days=20))


def prices(days=900, seed=3):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-01", periods=days)
    c = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.012, days)))
    o = c * (1 + rng.normal(0, 0.003, days))
    return pd.DataFrame({"open": o, "high": np.maximum(o, c) * 1.004,
                         "low": np.minimum(o, c) * 0.996, "close": c, "volume": 1.0},
                        index=idx)


BT = BacktestConfig(start="2020-03-02", test_start="2022-06-01", slippage_bps=1.0)


def test_periods_split_at_test_start():
    b = prices()
    (_, a0, a1), (_, t0, t1), (_, h0, h1) = split_dates(b, BT)
    assert (a0, a1) == (pd.Timestamp("2020-03-02"), b.index[-1])
    assert t1 == pd.Timestamp("2022-05-31") and h0 == pd.Timestamp("2022-06-01")
    years = split_dates(b, replace(BT, test_start="", test_years=1.0))[2][1]
    assert abs((b.index[-1] - years).days - 365) <= 1


def test_each_period_matches_a_plain_backtest():
    b = prices()
    table = compare(b, SETTINGS, BT)
    assert len(table) == 12 and set(table.period) == {"all", "tuning", "test"}
    tuning = run_backtest(b[b.index <= "2022-05-31"], SETTINGS.strategy, BT.cash, 1.0,
                          "2020-03-02")
    row = table[(table.period == "tuning") & (table.name == "rsi")].iloc[0]
    assert row.cagr == pytest.approx(tuning.stats["strategy"]["cagr"])
    assert row.trades == tuning.stats["trades"]
    assert row.last_day <= pd.Timestamp("2022-05-31")


def test_tuning_years_never_see_test_prices():
    """The tuning years must not see test-year prices."""
    b = prices()
    changed = b.copy()
    changed.loc["2022-06-01":, ["open", "high", "low", "close"]] *= 3
    a, z = compare(b, SETTINGS, BT), compare(changed, SETTINGS, BT)
    pd.testing.assert_frame_equal(a[a.period == "tuning"], z[z.period == "tuning"])


def test_report_and_bad_choices():
    b = prices()
    text = format_comparison(compare(b, SETTINGS, BT), "SPY")
    assert "Test years" in text and "buy & hold" in text and "Beat buy & hold" in text
    with pytest.raises(ValueError, match="Unknown strategy"):
        compare(b, SETTINGS, BT, ["nope"])
    with pytest.raises(ValueError, match="test period"):
        compare(b, SETTINGS, replace(BT, test_start="2030-01-01"))


def test_settings_are_checked():
    with pytest.raises(ValueError, match="test_start"):
        BacktestConfig(start="2020-01-01", test_start="2019-01-01")
    with pytest.raises(ValueError, match="test_years"):
        BacktestConfig(test_years=0)


def test_command_line(tmp_path, capsys):
    csv, cfg = tmp_path / "p.csv", tmp_path / "c.toml"
    prices().to_csv(csv, index_label="date")
    cfg.write_text(f'[strategy]\ntrend_days=20\n[trend]\ntrend_days=20\n'
                   f'[backtest]\ncsv="{csv}"\nstart="2020-03-02"\n')
    out = tmp_path / "out"
    assert main(["compare", "--config", str(cfg), "--test-start", "2022-06-01",
                 "--strategies", "trend", "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert "2022-06-01 to" in text and "rsi " not in text
    saved = pd.read_csv(out / "comparison.csv")
    assert list(saved.name.unique()) == ["trend", "buy & hold"]
    assert main(["compare", "--config", str(cfg), "--strategies", "nope"]) == 1
