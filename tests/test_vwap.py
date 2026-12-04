from datetime import time

import numpy as np
import pandas as pd
import pytest

from algo_trading.cli import main
from algo_trading.config import VwapConfig, load_settings
from algo_trading.data import load_minute_csv
from algo_trading.vwap import Signal, add_vwap, decide, position_size, stop_for
from algo_trading.vwap_backtest import run_vwap_backtest

CFG = VwapConfig(start_time="09:30", band_sigma=1.0, stop_sigma=4.0, confirm=False)


def minutes(rows, day="2024-03-04", start="09:30"):
    """rows: (open, high, low, close, volume) per minute."""
    idx = pd.date_range(f"{day} {start}", periods=len(rows), freq="min")
    return pd.DataFrame(rows, index=idx, columns=["open", "high", "low", "close", "volume"],
                        dtype=float)


def flat(price, n, vol=1000):
    return [(price, price, price, price, vol)] * n


def test_vwap_and_sigma():
    b = add_vwap(minutes([(10, 10, 10, 10, 1), (20, 20, 20, 20, 3)]))
    assert b.vwap.tolist() == [10, 17.5]
    assert b.sigma.iloc[0] == 0
    assert b.sigma.iloc[1] == pytest.approx(np.sqrt((1 * 7.5**2 + 3 * 2.5**2) / 4))


def test_vwap_restarts_each_day_and_uses_bar_vwap():
    b = pd.concat([minutes(flat(10, 2)), minutes(flat(50, 2), day="2024-03-05")])
    assert add_vwap(b).vwap.tolist() == [10, 10, 50, 50]
    b = minutes([(10, 12, 8, 10, 1)]).assign(bar_vwap=11.0)
    assert add_vwap(b).vwap.iloc[0] == 11


def test_decide():
    row = {"open": 97, "close": 98, "vwap": 100, "sigma": 1}
    cfg = VwapConfig(band_sigma=1.5, stop_sigma=3)
    ten = time(10, 30)
    assert decide(row, 0, cfg, ten) is Signal.LONG
    assert decide({**row, "close": 96}, 0, cfg, ten) is Signal.HOLD     # still falling
    assert decide(row, 0, cfg, time(9, 45)) is Signal.HOLD              # too early
    assert decide(row, 0, cfg, time(15, 31)) is Signal.HOLD             # too late
    assert decide(row, 0, cfg, ten, last_entry=time(10)) is Signal.HOLD  # half day
    assert decide(row, 0, cfg, ten, entries_today=4) is Signal.HOLD
    up = {"open": 103, "close": 102, "vwap": 100, "sigma": 1}
    assert decide(up, 0, cfg, ten) is Signal.SHORT
    assert decide(up, 0, VwapConfig(allow_short=False), ten) is Signal.HOLD
    assert decide(row, 1, cfg, ten) is Signal.HOLD
    assert decide({**row, "close": 100}, 1, cfg, ten) is Signal.EXIT
    assert decide({**up, "close": 100}, -1, cfg, ten) is Signal.EXIT
    assert decide({**row, "sigma": float("nan")}, 0, cfg, ten) is Signal.HOLD


def test_stop_and_size():
    row = {"vwap": 100, "sigma": 0.5}
    assert stop_for(row, 1, VwapConfig()) == 98.5 and stop_for(row, -1, VwapConfig()) == 101.5
    cfg = VwapConfig(risk_pct=0.01)
    assert position_size(100_000, 100_000, 99, 98, 1, cfg) == 959     # capped by money
    assert position_size(10_000_000, 10_000_000, 99, 98, 1, cfg) == 95959
    assert position_size(100_000, 5_000, 99, 98, 1, cfg) == 47        # cash limits longs
    assert position_size(100_000, 5_000, 99, 100, -1, cfg) == 252     # shorts: 25% of equity
    small = VwapConfig(risk_pct=0.01, max_position_pct=0.1)
    assert position_size(100_000, 100_000, 99, 100, -1, small) == 101  # lower cap wins
    assert position_size(100_000, 100_000, 99, 99, 1, cfg) == 0


# Price drifts at 100 to build VWAP, drops to 98 at 09:40, then recovers.
DIP = flat(100, 10) + [(99, 99, 98, 98, 1000), (98, 99, 98, 99, 1000),
                       (99, 101, 99, 101, 1000)] + flat(101, 3)


def test_long_round_trip():
    r = run_vwap_backtest(minutes(DIP), CFG, slippage_bps=0)
    t = r.trades.iloc[0]
    assert t.side == "long" and t.entry_time == pd.Timestamp("2024-03-04 09:41")
    assert t.entry_price == 98 and t.exit_price == 101 and t.reason == "back to vwap"
    assert r.equity.iloc[-1] == pytest.approx(100_000 + r.trades.pnl.sum())


def test_short_round_trip():
    up = [(200 - o, 200 - l, 200 - h, 200 - c, v) for o, h, l, c, v in DIP]
    t = run_vwap_backtest(minutes(up), CFG, slippage_bps=0).trades.iloc[0]
    assert t.side == "short" and (t.entry_price, t.exit_price) == (102, 99)
    assert t.pnl == pytest.approx(3 * t.qty)


def test_stop_fills_at_stop_or_gap():
    sig = add_vwap(minutes(DIP)).iloc[10]
    stop = stop_for(sig, 1, CFG)
    falls = DIP[:11] + [(98, 98, 90, 91, 1000)] + flat(91, 3)
    t = run_vwap_backtest(minutes(falls), CFG, slippage_bps=0).trades.iloc[0]
    assert t.reason == "stop-loss" and t.exit_price == stop
    gaps = DIP[:12] + [(80, 80, 80, 80, 1000)] + flat(80, 3)
    t = run_vwap_backtest(minutes(gaps), CFG, slippage_bps=0).trades.iloc[0]
    assert t.reason == "stop-loss" and t.exit_price == 80


def test_flat_at_flatten_time_and_day_end():
    late = minutes(DIP[:11] + flat(98, 10), start="15:43")
    t = run_vwap_backtest(late, VwapConfig(band_sigma=1, stop_sigma=4, confirm=False,
                                           start_time="09:30", last_entry="15:54"),
                          slippage_bps=0).trades.iloc[0]
    assert t.reason == "end of day" and t.exit_time == pd.Timestamp("2024-03-04 15:55")
    short_day = minutes(DIP[:12])
    t = run_vwap_backtest(short_day, CFG, slippage_bps=0).trades.iloc[0]
    assert t.reason == "end of day" and t.exit_price == 99


def test_no_trades_past_daily_limit():
    swings = (DIP[:13]) * 4
    cfg = VwapConfig(start_time="09:30", band_sigma=1, stop_sigma=4, confirm=False,
                     max_trades_per_day=1)
    assert len(run_vwap_backtest(minutes(swings), cfg).trades) == 1


def limit_cfg(limit):
    return VwapConfig(start_time="09:30", band_sigma=1, stop_sigma=50, confirm=False,
                      risk_pct=0.5, daily_loss_limit_pct=limit)


def test_daily_loss_limit_closes_and_blocks_until_tomorrow():
    # Long at 98, then down to 96 (about -2%), recovery, then another dip.
    day = DIP[:11] + [(98, 98, 96, 96, 1000), (95, 95, 95, 95, 1000)] + flat(102, 5) \
        + flat(90, 3) + flat(102, 3)
    b = pd.concat([minutes(day), minutes(DIP, day="2024-03-05")])
    t = run_vwap_backtest(b, limit_cfg(0.01), slippage_bps=0).trades
    first = t[t.entry_time < "2024-03-05"]
    assert len(first) == 1 and first.iloc[0].reason == "daily loss limit"
    assert first.iloc[0].exit_price == 95                      # the next bar's open
    assert (t.entry_time >= "2024-03-05").any()                # trades again next day
    off = run_vwap_backtest(b, limit_cfg(0.0), slippage_bps=0).trades
    assert "daily loss limit" not in set(off.reason)


def test_no_lookahead():
    rng = np.random.default_rng(3)
    days = []
    for d in pd.bdate_range("2024-03-04", periods=4):
        c = 100 + np.cumsum(rng.normal(0, 0.15, 390))
        days.append(minutes([(x, x + .05, x - .05, x, 1000) for x in c], day=f"{d:%Y-%m-%d}"))
    b = pd.concat(days)
    changed = b.copy()
    changed.iloc[-390:, :4] *= 2
    a, z = run_vwap_backtest(b, CFG), run_vwap_backtest(changed, CFG)
    assert len(a.trades) > 5
    pd.testing.assert_series_equal(a.equity.iloc[:-1], z.equity.iloc[:-1])


def test_minute_csv(tmp_path):
    p = tmp_path / "m.csv"
    p.write_text("timestamp,open,high,low,close,volume,vwap\n"
                 "2024-03-04 09:30:00,1,1,1,1,5,1.1\n"
                 "2024-03-04 09:31:00,2,2,2,2,5,0\n"     # no bar vwap: typical price
                 "2024-03-04 16:00:00,3,3,3,3,5,3\n")    # after the close: dropped
    b = load_minute_csv(p)
    assert list(b.index.strftime("%H:%M")) == ["09:30", "09:31"]
    assert b.bar_vwap.tolist() == [1.1, 2.0]
    # Written-in time zones are converted, even across a daylight saving change.
    p.write_text("timestamp,open,high,low,close,volume\n"
                 "2024-03-08T14:30:00Z,1,1,1,1,5\n2024-03-11T13:30:00Z,1,1,1,1,5\n")
    assert list(load_minute_csv(p).index.strftime("%H:%M")) == ["09:30", "09:30"]


@pytest.mark.parametrize("text", [
    '[vwap]\nband_sigma=3.0\nstop_sigma=2.0', '[vwap]\nstart_time="9am"',
    '[vwap]\nlast_entry="16:00"', '[vwap]\nfeed="nasdaq"', '[vwap]\nconfirm="yes"',
    '[vwap]\nmax_trades_per_day=0', '[vwap]\nmax_short_pct=0', '[vwap]\nmax_short_pct=1.5',
    '[vwap]\ndaily_loss_limit_pct=-0.1', '[vwap]\ndaily_loss_limit_pct=1.0', '[vwap]\nbandsigma=2.0'])
def test_bad_vwap_settings(tmp_path, text):
    p = tmp_path / "c.toml"
    p.write_text(text)
    with pytest.raises(ValueError, match="c.toml"):
        load_settings(p)


def test_shipped_vwap_settings():
    import tomllib
    from dataclasses import asdict
    from pathlib import Path
    path = Path(__file__).parent.parent / "config.toml"
    assert set(tomllib.loads(path.read_text())["vwap"]) == set(asdict(VwapConfig()))


def test_cli_strategy_switch(tmp_path, capsys):
    prices = tmp_path / "m.csv"
    minutes(DIP).to_csv(prices, index_label="timestamp")
    cfg = tmp_path / "c.toml"
    cfg.write_text('[backtest]\nstart="2024-03-04"\n[vwap]\nstart_time="09:30"\n'
                   'band_sigma=1.0\nstop_sigma=4.0\nconfirm=false\n')
    assert main(["backtest", "--strategy", "vwap", "--config", str(cfg),
                 "--csv", str(prices), "--out", str(tmp_path / "o")]) == 0
    out = capsys.readouterr().out
    assert "vwap strategy" in out and "Average trade" in out
    assert (tmp_path / "o" / "trades.csv").is_file()
    with pytest.raises(SystemExit):
        main(["backtest", "--strategy", "macd"])
