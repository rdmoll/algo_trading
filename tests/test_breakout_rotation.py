import numpy as np
import pandas as pd
import pytest

from algo_trading.breakout import channels, run_breakout_backtest
from algo_trading.cli import main
from algo_trading.config import BreakoutConfig, RotationConfig, load_settings
from algo_trading.rotation import month_ends, picks, run_rotation_backtest

BO = BreakoutConfig(entry_days=3, exit_days=2, max_position_pct=1.0)


def bars(pairs, start="2024-01-01", freq="B"):
    return pd.DataFrame([{"open": float(o), "high": max(o, c) + 0.5, "low": min(o, c) - 0.5,
                          "close": float(c), "volume": 1.} for o, c in pairs],
                        index=pd.date_range(start, periods=len(pairs), freq=freq))


def walk(n, seed, drift=0.0005, start="2020-01-01", freq="B"):
    c = 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(drift, 0.012, n)))
    return bars([(x, x) for x in c], start, freq)


# ---- breakout

def test_levels_use_only_earlier_days():
    b = bars([(10, 10), (11, 11), (12, 12), (13, 13)])
    lv = channels(b, BO)
    assert np.isnan(lv.upper.iloc[2]) and lv.upper.iloc[3] == 12.5
    assert lv.lower.iloc[3] == 10.5


def test_buys_new_high_and_sells_new_low_at_next_open():
    b = bars([(10, 10), (10, 10), (10, 10), (10, 12), (13, 14), (14, 14), (14, 9), (8, 8)])
    r = run_breakout_backtest(b, BO, slippage_bps=0)
    t, = r.trades.itertuples()
    assert (t.entry_date, t.entry_price) == (b.index[4], 13)
    assert (t.exit_date, t.exit_price, t.reason) == (b.index[7], 8, "new low")
    assert r.equity.iloc[-1] == pytest.approx(100_000 + t.pnl)


def test_breakout_has_no_lookahead_and_fractions():
    b = walk(400, 1)
    changed = b.copy()
    changed.iloc[250:, :4] *= 2
    cfg = BreakoutConfig(entry_days=20, exit_days=10)
    a, z = run_breakout_backtest(b, cfg), run_breakout_backtest(changed, cfg)
    assert len(a.trades) > 3
    pd.testing.assert_series_equal(a.equity[:b.index[249]], z.equity[:b.index[249]])
    pricey = b.copy()
    pricey.iloc[:, :4] *= 2000
    assert (run_breakout_backtest(pricey, cfg, fractional=True).trades.qty % 1 != 0).any()


# ---- rotation

ROT = RotationConfig(symbols=("AAA", "BBB", "CCC"), lookback_days=20, hold=1, benchmark="AAA",
                     max_position_pct=1.0)


def test_picks_and_month_ends():
    m = pd.Series({"A": 0.1, "B": 0.3, "C": -0.2, "D": None})
    assert picks(m, RotationConfig(symbols=tuple("ABCD"), benchmark="A", hold=3)) == ["B", "A"]
    assert picks(m, RotationConfig(symbols=tuple("ABCD"), benchmark="A", hold=3,
                                   absolute=False)) == ["B", "A", "C"]
    ends = month_ends(pd.bdate_range("2024-01-29", "2024-02-02"))
    assert list(ends) == [False, False, True, False, False]


def test_rotation_holds_the_leader_and_switches_at_month_end():
    days = pd.bdate_range("2024-01-01", "2024-04-30")
    n = len(days)
    up = np.linspace(100, 200, n)
    flat = np.full(n, 100.0)
    # BBB leads until the end of February, then CCC takes over.
    late = np.where(days < "2024-03-01", 100.0, np.linspace(100, 400, n))
    early = np.where(days < "2024-03-01", np.linspace(100, 300, n), 300.0)
    mk = lambda c: pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1.0},
                                index=days)
    prices = {"AAA": mk(flat), "BBB": mk(early), "CCC": mk(late)}
    r = run_rotation_backtest(prices, ROT, slippage_bps=0)
    assert r.trades.symbol.iloc[0] == "BBB"
    assert "CCC" in set(r.trades.symbol)
    switch = r.trades[r.trades.symbol == "BBB"].exit_date.iloc[0]
    assert switch.month == 4 and switch == days[days >= "2024-04-01"][0]
    assert r.trades.reason.iloc[-1] == "end of data"
    total = r.trades.pnl.sum()
    assert r.equity.iloc[-1] == pytest.approx(100_000 + total)


def test_rotation_holds_cash_when_nothing_rose():
    falling = {s: walk(200, i, drift=-0.01) for i, s in enumerate(ROT.symbols)}
    r = run_rotation_backtest(falling, ROT, slippage_bps=0)
    assert r.trades.empty and r.equity.iloc[-1] == 100_000


def test_rotation_no_lookahead_and_mixed_calendars():
    prices = {"AAA": walk(500, 1), "BBB": walk(500, 2), "CCC": walk(700, 3, freq="D")}
    changed = {s: b.copy() for s, b in prices.items()}
    cut = prices["AAA"].index[300]
    for b in changed.values():
        b.loc[cut:, ["open", "high", "low", "close"]] *= 3
    a, z = run_rotation_backtest(prices, ROT), run_rotation_backtest(changed, ROT)
    assert len(a.trades) > 3
    before = a.equity.index[a.equity.index < cut]
    pd.testing.assert_series_equal(a.equity[before], z.equity[before])
    assert (a.equity.index.day_of_week < 5).all()  # stock days only


def test_rotation_settings(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[rotation]\nsymbols=["spy","btc/usd"]\nhold=1\n')
    assert load_settings(p).rotation.symbols == ("SPY", "BTC/USD")
    for bad in ('symbols=["SPY", 3]', 'symbols=["QQQ"]', "hold=9", "symbols=[]"):
        p.write_text(f"[rotation]\n{bad}\n")
        with pytest.raises(ValueError):
            load_settings(p)


def test_command_line(tmp_path, capsys):
    for i, s in enumerate(["aaa", "bbb", "ccc"]):
        walk(700, i).to_csv(tmp_path / f"{s}.csv", index_label="date")
    cfg = tmp_path / "c.toml"
    cfg.write_text(f'[strategy]\nsymbol="AAA"\ntrend_days=20\n[trend]\ntrend_days=20\n'
                   f'[breakout]\nentry_days=20\nexit_days=10\n'
                   f'[rotation]\nsymbols=["AAA","BBB","CCC"]\nlookback_days=20\nhold=1\n'
                   f'benchmark="AAA"\n'
                   f'[backtest]\ncsv="{tmp_path / "aaa.csv"}"\nstart="2020-03-02"\n'
                   f'test_years=1.0\n')
    assert main(["backtest", "--config", str(cfg), "--strategy", "breakout"]) == 0
    assert "breakout strategy" in capsys.readouterr().out
    assert main(["backtest", "--config", str(cfg), "--strategy", "rotation",
                 "--csv-dir", str(tmp_path)]) == 0
    assert "Momentum rotation" in capsys.readouterr().out
    out = tmp_path / "out"
    assert main(["compare", "--config", str(cfg), "--csv-dir", str(tmp_path),
                 "--strategies", "breakout,rotation", "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert "breakout" in text and "Momentum rotation: hold the top 1" in text
    assert set(pd.read_csv(out / "rotation_comparison.csv").name) == {"rotation", "buy & hold"}
    for name in ("breakout", "rotation"):
        assert main(["trade", "--config", str(cfg), "--strategy", name]) == 1


def test_shipped_file_lists_every_setting():
    import tomllib
    from dataclasses import asdict
    from pathlib import Path
    raw = tomllib.loads((Path(__file__).parent.parent / "config.toml").read_text())
    assert set(raw["breakout"]) == set(asdict(BreakoutConfig()))
    assert set(raw["rotation"]) == set(asdict(RotationConfig()))


def test_trend_filter_blocks_breakouts_below_the_average():
    # A long fall, then a small 3-day high that is still far below the 5-day average.
    pairs = [(20, 20)] * 3 + [(c, c) for c in (19, 18, 17, 10, 10, 10, 11, 12)] + [(12, 12)]
    b = bars(pairs)
    assert len(run_breakout_backtest(b, BO, slippage_bps=0).trades) == 1
    filtered = BreakoutConfig(entry_days=3, exit_days=2, trend_days=8, max_position_pct=1.0)
    assert run_breakout_backtest(b, filtered, slippage_bps=0).trades.empty
    with pytest.raises(ValueError):
        BreakoutConfig(trend_days=-1)
