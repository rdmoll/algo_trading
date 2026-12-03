from datetime import date, datetime
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
from alpaca.common.exceptions import APIError
from alpaca.trading.enums import OrderSide, OrderType

from algo_trading.config import StrategyConfig
from algo_trading.trader import Trader

CFG = StrategyConfig(trend_days=3, rsi_days=2, rsi_entry=80, exit_days=2)
BUY = [90., 100, 110, 106]
SELL = [90., 100, 104, 110]


class Fake:
    def __init__(self, qty=0, orders=(), is_open=False, fail_close=False):
        self.qty, self.orders, self.is_open, self.fail_close = qty, list(orders), is_open, fail_close
        self.sent, self.closed = [], False

    def get_clock(self):
        return NS(timestamp=datetime(2024, 1, 5, 9, 0, tzinfo=ZoneInfo("America/New_York")),
                  is_open=self.is_open)

    def get_account(self):
        return NS(trading_blocked=False, account_blocked=False, equity="100000", cash="100000")

    def get_calendar(self, _):
        return [NS(date=date(2024, 1, d), close=datetime(2024, 1, d, 16)) for d in (2, 3, 4, 5)]

    def get_open_position(self, _):
        if not self.qty:
            raise APIError("{}", NS(response=NS(status_code=404), request=None))
        return NS(qty=str(self.qty), avg_entry_price="105")

    def get_orders(self, _):
        return list(self.orders)

    def submit_order(self, o):
        self.sent.append(o)

    def cancel_order_by_id(self, oid):
        self.orders = [o for o in self.orders if o.id != oid]

    def close_position(self, _):
        if self.fail_close:
            raise RuntimeError("down")
        self.closed = True


def go(fake, closes, last="2024-01-04", **kw):
    frame = pd.DataFrame({"close": closes}, index=pd.bdate_range(end=last, periods=len(closes)))
    Trader(fake, None, CFG, load_bars=lambda *a: frame, cancel_timeout=0, **kw).run()
    return fake


def stop(qty=10):
    return NS(id=1, side=OrderSide.SELL, type=OrderType.STOP, qty=str(qty), filled_qty="0")


def test_buy_has_stop():
    o, = go(Fake(), BUY).sent
    assert o.side == OrderSide.BUY and o.stop_loss.stop_price == 102.82
    assert o.client_order_id == "rsi-buy-SPY-20240104"


def test_no_buy_when_order_waiting_open_or_dry_run():
    assert not go(Fake(orders=[stop()]), BUY).sent
    assert not go(Fake(is_open=True), BUY).sent
    assert not go(Fake(), BUY, dry_run=True).sent


def test_stale_prices_stop_the_run():
    with pytest.raises(RuntimeError, match="out of date"):
        go(Fake(), BUY, last="2024-01-03")


def test_sell_cancels_stop_first():
    f = go(Fake(10, [stop()]), SELL)
    assert f.closed and not f.orders


def test_failed_sell_restores_stop():
    f = Fake(10, [stop()], fail_close=True)
    with pytest.raises(RuntimeError, match="down"):
        go(f, SELL)
    assert f.sent[0].stop_price == 101.85


def test_missing_stop_is_added_and_existing_kept():
    o, = go(Fake(10, [stop(4)]), BUY).sent
    assert o.qty == 6
    assert not go(Fake(10, [stop()]), BUY).sent


def test_short_position_is_refused():
    with pytest.raises(RuntimeError, match="Unexpected"):
        go(Fake(-5), BUY)
