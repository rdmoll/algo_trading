from datetime import date, datetime
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
from alpaca.common.exceptions import APIError
from alpaca.trading.enums import OrderClass, OrderSide, OrderType

from algo_trading.config import VwapConfig
from algo_trading.vwap_trader import VwapTrader

NY = ZoneInfo("America/New_York")
CFG = VwapConfig(start_time="09:30", band_sigma=1.0, stop_sigma=4.0, confirm=False)
DAY = date(2024, 3, 4)
BASE = [(100, 100, 100, 100, 1000)] * 10
DIP = BASE + [(99, 99, 98, 98, 1000)]                         # long signal on the 09:40 bar
BACK = DIP + [(98, 101, 98, 101, 1000)]                        # back above VWAP at 09:41


def frame(rows):
    idx = pd.date_range(f"{DAY} 09:30", periods=len(rows), freq="min")
    return pd.DataFrame(rows, index=idx, columns=["open", "high", "low", "close", "volume"],
                        dtype=float)


class Fake:
    def __init__(self, qty=0, orders=(), history=(), now="09:41:05", close_hour=16, equity=100_000):
        self.qty, self.orders, self.history = qty, list(orders), list(history)
        self.now = datetime.fromisoformat(f"{DAY} {now}").replace(tzinfo=NY)
        self.equity = equity
        self.close_hour, self.sent, self.closed = close_hour, [], False

    def get_clock(self):
        return NS(timestamp=self.now, is_open=True)

    def get_account(self):
        return NS(trading_blocked=False, account_blocked=False, equity=str(self.equity),
                  last_equity="100000", cash="100000")

    def get_calendar(self, _):
        return [NS(date=DAY, open=datetime(2024, 3, 4, 9, 30),
                   close=datetime(2024, 3, 4, self.close_hour))]

    def get_open_position(self, _):
        if not self.qty:
            raise APIError("{}", NS(response=NS(status_code=404), request=None))
        return NS(qty=str(self.qty))

    def get_orders(self, req):
        return list(self.orders) if req.status.value == "open" else list(self.history)

    def submit_order(self, o):
        self.sent.append(o)

    def cancel_order_by_id(self, oid):
        self.orders = [o for o in self.orders if o.id != oid]

    def close_position(self, _):
        self.closed, self.qty = True, 0


def trader(fake, rows, **kw):
    t = VwapTrader(fake, None, CFG, "SPY", load_bars=lambda *a, **k: frame(rows),
                   cancel_timeout=0, sleep=lambda s: None, **kw)
    t.session = t._load_session(DAY)
    return t


def step(fake, rows, **kw):
    t = trader(fake, rows, **kw)
    t.step(fake.now.replace(tzinfo=None))
    return fake


def stop(qty, side=OrderSide.SELL):
    return NS(id=1, side=side, type=OrderType.STOP, qty=str(qty), filled_qty="0", stop_price="96")


def entry(stamp="20240304-0940", filled="10"):
    return NS(client_order_id=f"vwap-SPY-{stamp}", filled_qty=filled)


def test_long_entry_has_stop_and_unique_id():
    o, = step(Fake(), DIP).sent
    assert o.side == OrderSide.BUY and o.order_class == OrderClass.OTO
    assert o.stop_loss.stop_price < 98 and o.client_order_id == "vwap-SPY-20240304-0940"


def test_unfinished_bar_is_ignored():
    # At 09:40:30 the 09:40 bar is not finished, so the dip is not seen yet.
    assert not step(Fake(now="09:40:30"), DIP).sent


def test_no_entry_when_dry_run_waiting_or_at_limit():
    assert not step(Fake(), DIP, dry_run=True).sent
    assert not step(Fake(orders=[stop(5)]), DIP).sent
    assert not step(Fake(history=[entry(f"20240304-09{m}") for m in "1234"]), DIP).sent


def test_stale_bars_are_skipped():
    assert not step(Fake(now="09:46:05"), DIP).sent


def test_exit_cancels_stop_then_closes():
    f = step(Fake(qty=10, orders=[stop(10)], now="09:42:05"), BACK)
    assert f.closed and not f.orders


def test_short_exit_and_missing_stop():
    up = [(200 - o, 200 - l, 200 - h, 200 - c, v) for o, h, l, c, v in DIP]
    o, = step(Fake(), up).sent
    assert o.side == OrderSide.SELL
    # Holding a short with no stop: a buy stop goes back in.
    o, = step(Fake(qty=-10, now="09:41:05"), up).sent
    assert o.side == OrderSide.BUY and o.qty == 10 and o.stop_price > 102


def test_failed_close_restores_stop():
    f = Fake(qty=10, orders=[stop(10)], now="09:42:05")
    f.close_position = lambda _: (_ for _ in ()).throw(RuntimeError("down"))
    with pytest.raises(RuntimeError, match="down"):
        step(f, BACK)
    assert f.sent[0].side == OrderSide.SELL and f.sent[0].stop_price == 96


def test_refuses_position_it_did_not_open():
    with pytest.raises(RuntimeError, match="did not open"):
        trader(Fake(qty=10), DIP)._check_start_position()


def test_closes_leftover_from_earlier_day():
    f = Fake(qty=10, history=[entry("20240301-1500")])
    trader(f, DIP)._check_start_position()
    assert f.closed
    f = Fake(qty=10, history=[entry()])
    trader(f, DIP)._check_start_position()
    assert not f.closed


def test_run_flattens_and_quits_at_flatten_time():
    f = Fake(qty=10, orders=[stop(10)], history=[entry()], now="15:56:00")
    trader(f, DIP).run()
    assert f.closed


def test_half_day_limits():
    t = trader(Fake(close_hour=13), DIP)
    flatten, last = t._limits()
    assert (flatten.time().isoformat(), last.time().isoformat()) == ("12:55:00", "12:50:00")


def test_short_size_is_capped():
    up = [(200 - o, 200 - l, 200 - h, 200 - c, v) for o, h, l, c, v in DIP]
    o, = step(Fake(), up).sent
    assert o.qty == int(25_000 / 102)


def test_daily_loss_limit_blocks_new_trades():
    assert step(Fake(equity=99_100), DIP).sent
    assert not step(Fake(equity=99_000), DIP).sent


def test_daily_loss_limit_closes_trades_even_without_prices():
    for qty, side in ((10, OrderSide.SELL), (-10, OrderSide.BUY)):
        f = step(Fake(qty=qty, orders=[stop(10, side)], equity=98_900), [])
        assert f.closed and not f.orders
    f = step(Fake(qty=10, orders=[stop(10)], equity=98_900), [], dry_run=True)
    assert not f.closed and f.orders


def test_daily_loss_limit_cancels_waiting_entry():
    f = step(Fake(orders=[stop(5)], equity=98_900), DIP)
    assert not f.orders and not f.closed


def test_daily_loss_limit_keeps_waiting_close_order():
    close = NS(id=2, side=OrderSide.SELL, type=OrderType.MARKET, qty="10", filled_qty="0")
    f = step(Fake(qty=10, orders=[close], equity=98_900), DIP)
    assert f.orders == [close] and not f.closed


def test_daily_loss_limit_lasts_all_day():
    f = Fake(equity=98_900)
    t = trader(f, DIP)
    t.step(f.now.replace(tzinfo=None))
    f.equity = 100_000
    t.step(f.now.replace(tzinfo=None))
    assert not f.sent
