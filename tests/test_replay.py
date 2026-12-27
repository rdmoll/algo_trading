from types import SimpleNamespace as NS

import pandas as pd

from algo_trading.config import BreakoutConfig
from algo_trading.replay import decisions, fills_from_orders, format_replay, line_up

CFG = BreakoutConfig(entry_days=3, exit_days=2, trend_days=0)


def bars():
    #        warm-up      | replay: buy on 01-05, hold, sell on 01-08, wait
    closes = [100., 100, 100, 100, 110, 112, 111, 95, 96]
    idx = pd.date_range("2027-01-01", periods=len(closes), freq="D")
    c = pd.Series(closes, index=idx)
    return pd.DataFrame({"open": c - 1, "high": c, "low": c, "close": c, "volume": 1.0})


def test_decisions_follow_the_rules_from_a_flat_start():
    days = decisions(bars(), CFG, "2027-01-04")
    assert list(days.action) == ["wait", "buy", "hold", "hold", "sell", "wait"]
    assert days.trade_date.iloc[1] == pd.Timestamp("2027-01-06")


def test_line_up_matches_fills_and_flags_the_rest():
    b = bars()
    days = decisions(b, CFG, "2027-01-04")
    fills = pd.DataFrame([
        {"date": pd.Timestamp("2027-01-06 00:10:03"), "side": "buy", "price": 111.111, "qty": 1.0},
        {"date": pd.Timestamp("2027-01-07 00:10:00"), "side": "sell", "price": 110.0, "qty": 1.0},
    ])
    table = line_up(days, b, fills)
    assert list(table.result) == ["matched", "paper only", "rules only"]
    assert round(table.cost_bps.iloc[0], 1) == 10.0   # 111.111 vs an open of 111
    text = format_replay(days, table)
    assert "Average fill cost: 10.0 bps over 1 fills" in text and "Mismatches: 2" in text


def test_newest_trade_not_due_yet_and_no_fills():
    b = bars().iloc[:5]   # the buy is decided on the last day, so it trades tomorrow
    days = decisions(b, CFG, "2027-01-04")
    table = line_up(days, b, pd.DataFrame(columns=["date", "side", "price", "qty"]))
    assert list(table.result) == ["not yet due"]


def test_fills_from_orders_keeps_only_the_bots_real_fills():
    def order(oid, status="filled", side="buy"):
        return NS(client_order_id=oid, status=status, side=side, filled_avg_price="100",
                  filled_qty="0.5", filled_at="2027-01-06T00:10:03Z")
    orders = [order("breakout-BTCUSD-20270105-buy"),
              order("breakout-BTCUSD-test-20270102-000000-buy"),
              order("breakout-BTCUSD-20270104-buy", status="canceled"),
              order("manual-1")]
    fills = fills_from_orders(orders, "breakout-BTCUSD-")
    assert list(fills.order_id) == ["breakout-BTCUSD-20270105-buy"]
    assert fills.date.iloc[0] == pd.Timestamp("2027-01-06 00:10:03")
