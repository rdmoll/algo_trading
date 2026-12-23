import numpy as np
import pandas as pd
import pytest

from algo_trading.backtest import _curve_stats, periods_per_year, run_backtest
from algo_trading.cli import main
from algo_trading.config import StrategyConfig, TrendConfig
from algo_trading.data import file_name, is_crypto, round_down
from algo_trading.strategy import position_size
from algo_trading.trend import run_trend_backtest


def test_names_and_rounding():
    assert is_crypto("BTC/USD") and not is_crypto("SPY")
    assert file_name("BTC/USD") == "btc-usd.csv" and file_name("BRK.B") == "brk.b.csv"
    assert round_down(2.9, False) == 2 and round_down(-1, False) == 0
    assert round_down(0.12345678, True) == pytest.approx(0.123456)


def test_fractional_size_for_expensive_coins():
    cfg = StrategyConfig(symbol="BTC/USD")
    assert position_size(100_000, 100_000, 90_000, cfg) == 0
    size = position_size(100_000, 100_000, 90_000, cfg, fractional=True)
    assert 0 < size * 90_000 <= 95_000


def calendar_days(n, step=0.001):
    idx = pd.date_range("2023-01-01", periods=n, freq="D")  # weekends included
    c = 50_000 * np.exp(np.cumsum(np.random.default_rng(2).normal(step, 0.03, n)))
    return pd.DataFrame({"open": c, "high": c * 1.01, "low": c * 0.99, "close": c,
                         "volume": 1.0}, index=idx)


def test_sharpe_uses_365_days_for_seven_day_prices():
    crypto, stock = calendar_days(30).close, calendar_days(30).close
    stock.index = pd.bdate_range("2023-01-02", periods=30)
    assert periods_per_year(crypto.index) == 365 and periods_per_year(stock.index) == 252
    ratio = _curve_stats(crypto)["sharpe"] / _curve_stats(stock)["sharpe"]
    assert ratio == pytest.approx((365 / 252) ** 0.5)


def test_backtests_buy_fractions_of_a_coin():
    b = calendar_days(400)
    t = run_trend_backtest(b, TrendConfig(trend_days=20), fractional=True)
    assert len(t.trades) and (t.trades.qty % 1 != 0).any()
    assert (run_trend_backtest(b, TrendConfig(trend_days=20)).trades.qty % 1 == 0).all()
    r = run_backtest(b, StrategyConfig(symbol="BTC/USD", trend_days=20, rsi_entry=30),
                     fractional=True)
    assert len(r.trades) and (r.trades.qty < 1).all()


def test_compare_several_symbols_from_a_folder(tmp_path, capsys):
    calendar_days(600).to_csv(tmp_path / "btc-usd.csv", index_label="date")
    stock = calendar_days(600)
    stock.index = pd.bdate_range("2021-01-01", periods=600)
    stock.to_csv(tmp_path / "spy.csv", index_label="date")
    cfg = tmp_path / "c.toml"
    cfg.write_text('[strategy]\ntrend_days=20\n[trend]\ntrend_days=20\n'
                   '[backtest]\nstart="2021-03-01"\ntest_years=0.5\n')
    out = tmp_path / "out"
    assert main(["compare", "--config", str(cfg), "--symbols", "spy,btc/usd",
                 "--csv-dir", str(tmp_path), "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert "BTC/USD: every daily strategy" in text and "Sharpe ratio in the test years" in text
    saved = pd.read_csv(out / "comparison.csv")
    assert set(saved.symbol) == {"SPY", "BTC/USD"} and len(saved) == 24


def test_crypto_cannot_trade_or_run_vwap(tmp_path):
    cfg = tmp_path / "c.toml"
    cfg.write_text('[strategy]\nsymbol="BTC/USD"\n')
    assert main(["trade", "--config", str(cfg), "--dry-run"]) == 1
    assert main(["backtest", "--strategy", "vwap", "--config", str(cfg),
                 "--csv", str(tmp_path / "none.csv")]) == 1
