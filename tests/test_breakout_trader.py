from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pandas as pd
import pytest
from alpaca.common.exceptions import APIError
from alpaca.trading.enums import OrderSide, QueryOrderStatus

from algo_trading.breakout_trader import BreakoutTrader, plain
from algo_trading.cli import main
from algo_trading.config import BreakoutConfig
from algo_trading.data import daily_from_hourly

CFG = BreakoutConfig(entry_days=3, exit_days=2, trend_days=0)
UP = [100., 100, 100, 100, 110]    # last close beats the 3-day high: buy
DOWN = [100., 100, 100, 100, 90]   # last close breaks the 2-day low: sell
FLAT = [100., 100, 100, 100, 100]
NOW = datetime(2027, 1, 10, 0, 10, tzinfo=timezone.utc)


def bars(closes, last="2027-01-09"):
    idx = pd.date_range(end=last, periods=len(closes), freq="D")
    c = pd.Series(closes, index=idx)
    return pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1.0})


def our_buy(oid="breakout-BTCUSD-20270101-buy"):
    return NS(client_order_id=oid, side=OrderSide.BUY, status="filled", id="b1")


class Fake:
    def __init__(self, positions=(), history=(), waiting=(), crypto="ACTIVE", duplicate=False):
        self.positions, self.history = list(positions), list(history)
        self.waiting, self.crypto, self.duplicate = list(waiting), crypto, duplicate
        self.sent, self.requests = [], []

    def get_clock(self):
        return NS(timestamp=NOW)

    def get_account(self):
        return NS(trading_blocked=False, account_blocked=False, crypto_status=self.crypto,
                  cash="100000", non_marginable_buying_power="100000")

    def get_all_positions(self):
        return list(self.positions)

    def get_orders(self, req):
        self.requests.append(req)
        return list(self.waiting if req.status == QueryOrderStatus.OPEN else self.history)

    def submit_order(self, o):
        if self.duplicate:
            raise APIError('{"message": "client_order_id must be unique"}',
                           NS(response=NS(status_code=422), request=None))
        self.sent.append(o)
        if o.side == OrderSide.BUY:
            self.positions = [NS(symbol="BTCUSD", qty="0.5", market_value="50")]
        else:
            self.positions = []
        return NS(id=f"o{len(self.sent)}", client_order_id=o.client_order_id)

    def get_order_by_id(self, oid):
        o = self.sent[int(oid[1:]) - 1]
        return NS(id=oid, client_order_id=o.client_order_id, status="filled",
                  filled_qty="0.5", filled_avg_price="100")


def go(fake, closes, **kw):
    trader = BreakoutTrader(fake, CFG, "BTC/USD", load_bars=lambda *a: bars(closes), **kw)
    return trader.run(), fake


def held(qty="1.5", value="150000"):
    return NS(symbol="BTCUSD", qty=qty, market_value=value)


def test_names():
    assert plain("btc/usd") == "BTCUSD" and plain("ETHUSD") == "ETHUSD"
    with pytest.raises(ValueError, match="crypto pairs only"):
        BreakoutTrader(Fake(), CFG, "SPY")


def test_buy_spends_most_of_the_cash_once_a_day():
    action, f = go(Fake(), UP)
    o, = f.sent
    assert action == "buy" and o.side == OrderSide.BUY and o.notional == 98_000
    assert o.client_order_id == "breakout-BTCUSD-20270109-buy" and o.symbol == "BTC/USD"


def test_dry_run_and_no_signal_send_nothing():
    assert go(Fake(), UP, dry_run=True)[1].sent == []
    action, f = go(Fake(), FLAT)
    assert action == "wait" and not f.sent


def test_sell_all_on_new_low():
    action, f = go(Fake([held()], [our_buy()]), DOWN)
    o, = f.sent
    assert action == "sell" and o.side == OrderSide.SELL and o.qty == 1.5
    assert o.client_order_id == "breakout-BTCUSD-20270109-sell"
    action, f = go(Fake([held()], [our_buy()]), UP)
    assert action == "hold" and not f.sent


def test_trend_filter_blocks_buys_below_average():
    cfg = BreakoutConfig(entry_days=3, exit_days=2, trend_days=6)
    closes = [200., 200, 100, 100, 100, 110]  # breakout, but below the 6-day average
    t = BreakoutTrader(Fake(), cfg, "BTC/USD", load_bars=lambda *a: bars(closes))
    assert t.run() == "wait"


def test_refuses_coins_it_did_not_buy():
    with pytest.raises(RuntimeError, match="did not buy"):
        go(Fake([held()]), DOWN)
    test_only = our_buy("breakout-BTCUSD-test-20270101-000000-buy")
    with pytest.raises(RuntimeError, match="did not buy"):
        go(Fake([held()], [test_only]), DOWN)


def test_refuses_other_holdings_but_ignores_dust():
    with pytest.raises(RuntimeError, match="ETHUSD"):
        go(Fake([NS(symbol="ETHUSD", qty="2", market_value="6000")]), UP)
    dust = [NS(symbol="BTCUSD", qty="0.000001", market_value="0.09"),
            NS(symbol="ETHUSD", qty="0.0001", market_value="0.3")]
    action, f = go(Fake(dust), UP)
    assert action == "buy" and len(f.sent) == 1


def test_waiting_order_is_left_alone():
    action, f = go(Fake(waiting=[NS(id="x", client_order_id="breakout-BTCUSD-20270108-buy")]), UP)
    assert action == "buy" and not f.sent


def test_second_run_same_day_is_safe():
    action, f = go(Fake(duplicate=True), UP)
    assert action == "buy" and not f.sent


def test_stale_prices_and_crypto_off_stop_the_run():
    t = BreakoutTrader(Fake(), CFG, "BTC/USD", load_bars=lambda *a: bars(UP, "2027-01-08"))
    with pytest.raises(RuntimeError, match="out of date"):
        t.run()
    with pytest.raises(RuntimeError, match="not on"):
        go(Fake(crypto="INACTIVE"), UP)


def test_not_enough_history():
    with pytest.raises(RuntimeError, match="history"):
        go(Fake(), [100., 110])


def test_test_order_buys_then_sells_on_paper_only():
    f = Fake()
    t = BreakoutTrader(f, CFG, "BTC/USD", load_bars=None, sleep=lambda s: None)
    with pytest.raises(RuntimeError, match="paper"):
        t.test_order(20, paper=False)
    bought, sold = t.test_order(20, paper=True)
    buy, sell = f.sent
    assert buy.notional == 20 and sell.qty == 0.5 and sell.side == OrderSide.SELL
    assert buy.client_order_id.startswith("breakout-BTCUSD-test-") and not f.positions
    with pytest.raises(RuntimeError, match="empty"):
        BreakoutTrader(Fake([held()]), CFG, "BTC/USD").test_order(20, paper=True)


def test_days_run_midnight_to_midnight_utc():
    idx = pd.date_range("2027-01-01 00:00", "2027-01-03 05:00", freq="h", tz="UTC")
    n = len(idx)
    hourly = pd.DataFrame({"open": range(1, n + 1), "high": range(2, n + 2),
                           "low": [0.5] * n, "close": range(1, n + 1), "volume": 1.0},
                          index=idx).astype(float)
    days = daily_from_hourly(hourly, pd.Timestamp("2027-01-03"))
    assert list(days.index.strftime("%Y-%m-%d")) == ["2027-01-01", "2027-01-02"]
    first = days.iloc[0]
    assert (first.open, first.close, first.high, first.low, first.volume) == (1, 24, 25, 0.5, 24)
    central = hourly.tz_convert("America/Chicago")  # same bars, other time zone
    assert daily_from_hourly(central, pd.Timestamp("2027-01-03")).equals(days)


def test_cli_breakout_trades_crypto_only(tmp_path):
    cfg = tmp_path / "c.toml"
    cfg.write_text('[strategy]\nsymbol="SPY"\n')
    assert main(["trade", "--strategy", "breakout", "--config", str(cfg), "--dry-run"]) == 1
    assert main(["trade", "--config", str(cfg), "--env-file", str(tmp_path / "none")]) == 1
