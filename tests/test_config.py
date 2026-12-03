from pathlib import Path

import pytest

from algo_trading.cli import main
from algo_trading.config import BacktestConfig, StrategyConfig, load_config


def load(tmp_path, text):
    p = tmp_path / "c.toml"
    p.write_text(text)
    return load_config(p)


def test_shipped_file_lists_every_setting():
    import tomllib
    from dataclasses import asdict
    path = Path(__file__).parent.parent / "config.toml"
    raw = tomllib.loads(path.read_text())
    assert set(raw["strategy"]) == set(asdict(StrategyConfig()))
    assert set(raw["backtest"]) == set(asdict(BacktestConfig()))
    load_config(path)  # values must be valid, but you are free to change them


def test_values_and_defaults(tmp_path):
    s, b = load(tmp_path, '[strategy]\nsymbol="qqq"\nrsi_entry=15\n[backtest]\nstart=2020-01-01\n')
    assert (s.symbol, s.rsi_entry, s.trend_days) == ("QQQ", 15.0, 200)
    assert (b.start, b.cash) == ("2020-01-01", 100_000)


@pytest.mark.parametrize("text", [
    "[strategy]\nstop_pc=0.03", "[strategy]\nstop_pct=3", "[strategy]\ntrend_days=2.5",
    '[strategy]\nstop_pct="0.03"', "[strategy]\ntrend_days=true", '[strategy]\nsymbol=" "',
    "[backtests]\ncash=1", "[backtest]\ncash=0", '[backtest]\nstart="soon"',
    '[backtest]\nend="2010-01-01"', "stop_pct=0.03", "not toml"])
def test_bad_settings_are_rejected(tmp_path, text):
    with pytest.raises(ValueError, match="c.toml"):
        load(tmp_path, text)


def test_missing_file(tmp_path):
    with pytest.raises(ValueError, match="not found"):
        load_config(tmp_path / "nope.toml")


def test_command_line_beats_file(tmp_path, capsys):
    prices = tmp_path / "p.csv"
    days = [f"2024-01-{d:02d},{d},{d},{d},{d},1" for d in range(1, 29)]
    prices.write_text("date,open,high,low,close,volume\n" + "\n".join(days))
    cfg = tmp_path / "c.toml"
    cfg.write_text(f'[strategy]\ntrend_days=3\n[backtest]\ncsv="{prices}"\nstart="2024-01-05"\n')
    assert main(["backtest", "--config", str(cfg)]) == 0
    assert "2024-01-05 to 2024-01-28" in capsys.readouterr().out
    assert main(["backtest", "--config", str(cfg), "--start", "2024-01-10"]) == 0
    assert "2024-01-10 to" in capsys.readouterr().out
