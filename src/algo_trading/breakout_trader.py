"""Live breakout trading for one crypto pair. Run it once a day, just after midnight UTC.

It reads the finished daily bars, works out the same levels as the backtest
(`breakout.channels`), and buys or sells at market. The bot saves nothing between runs:
it asks Alpaca what it owns each time, so it is safe to run twice or to restart.
Orders get IDs starting "breakout-<PAIR>-", which is how it recognises its own trades.
It refuses to start if the account holds anything else.
"""
import logging
import time
from datetime import datetime, timedelta, timezone

from alpaca.common.exceptions import APIError
from alpaca.trading.enums import OrderSide, QueryOrderStatus, TimeInForce
from alpaca.trading.requests import GetOrdersRequest, MarketOrderRequest

from .breakout import channels
from .config import BreakoutConfig
from .data import load_alpaca_crypto

log = logging.getLogger(__name__)
DUST = 1.0        # a position worth less than this many dollars counts as none
MIN_ORDER = 10.0  # smallest buy worth sending, in dollars
FILLED = ("filled", "partially_filled")


def plain(symbol: str) -> str:
    """Alpaca names crypto positions without the slash: BTC/USD is BTCUSD."""
    return symbol.replace("/", "").upper()


def _value(enum_or_text) -> str:
    return str(getattr(enum_or_text, "value", enum_or_text)).lower()


class BreakoutTrader:
    def __init__(self, trading, cfg: BreakoutConfig, symbol: str, dry_run=False,
                 load_bars=load_alpaca_crypto, wait_timeout=60.0, sleep=time.sleep):
        if "/" not in symbol:
            raise ValueError("The breakout bot trades crypto pairs only, like BTC/USD")
        self.trading, self.cfg, self.symbol = trading, cfg, symbol.upper()
        self.dry_run, self.load_bars = dry_run, load_bars
        self.wait_timeout, self.sleep = wait_timeout, sleep
        self.prefix = f"breakout-{plain(symbol)}-"

    # ---- read from Alpaca ----
    def _account(self):
        account = self.trading.get_account()
        if account.trading_blocked or account.account_blocked:
            raise RuntimeError("Alpaca has blocked trading on this account")
        status = getattr(account, "crypto_status", None)
        if status is not None and _value(status) != "active":
            raise RuntimeError(f"Crypto trading is not on for this account (status {_value(status)})")
        return account

    def _holding(self):
        """Coins of our pair held, as (qty, market value). Refuses any other holding."""
        qty = value = 0.0
        for p in self.trading.get_all_positions():
            if plain(p.symbol) == plain(self.symbol):
                qty, value = float(p.qty), abs(float(p.market_value or 0))
            elif abs(float(p.market_value or 0)) >= DUST:
                raise RuntimeError(
                    f"The account holds {p.symbol}, which the breakout bot does not trade. "
                    "Use a separate Alpaca account for each strategy.")
        if qty < 0:
            raise RuntimeError(f"Unexpected short position of {qty} {self.symbol}")
        if value < DUST:
            return 0.0, 0.0
        return qty, value

    def _orders(self, status, after=None):
        return self.trading.get_orders(GetOrdersRequest(
            status=status, symbols=[self.symbol], nested=False, limit=500, after=after))

    def _ours(self, orders):
        return [o for o in orders if (o.client_order_id or "").startswith(self.prefix)]

    def _check_ours(self, qty, now):
        """A holding must come from a buy this bot made."""
        if not qty:
            return
        filled = [o for o in self._ours(self._orders(QueryOrderStatus.CLOSED,
                                                     now - timedelta(days=730)))
                  if _value(o.side) == "buy" and _value(o.status) in FILLED
                  and "-test-" not in o.client_order_id]
        if not filled:
            raise RuntimeError(
                f"The account holds {qty:g} {self.symbol} that the breakout bot did not buy. "
                "Use a separate Alpaca account for each strategy.")

    # ---- decide ----
    def levels(self, now: datetime):
        """The last finished UTC day and its close, entry, exit and trend levels."""
        day = now.astimezone(timezone.utc).date() - timedelta(days=1)
        warmup = max(self.cfg.entry_days, self.cfg.exit_days, self.cfg.trend_days) + 30
        start = datetime.combine(day - timedelta(days=warmup), datetime.min.time(),
                                 tzinfo=timezone.utc)
        bars = self.load_bars(self.symbol, start)
        bars = bars[bars.index.date <= day]
        if bars.empty or bars.index[-1].date() != day:
            raise RuntimeError(f"Prices are out of date: expected {day}. No order sent")
        row = channels(bars, self.cfg).iloc[-1]
        if row.isna().any():
            raise RuntimeError("Not enough price history. No order sent")
        return day, float(bars["close"].iloc[-1]), row

    def run(self):
        now = self.trading.get_clock().timestamp.astimezone(timezone.utc)
        account = self._account()
        qty, value = self._holding()
        self._check_ours(qty, now)
        day, close, row = self.levels(now)
        if qty:
            action = "sell" if close < row["lower"] else "hold"
        else:
            action = "buy" if close > row["upper"] and close > row["trend"] else "wait"
        log.info("Decision %s %s close=%.2f upper=%.2f lower=%.2f trend=%.2f held=%g action=%s%s",
                 day, self.symbol, close, row["upper"], row["lower"], row["trend"], qty, action,
                 " (dry run)" if self.dry_run else "")

        waiting = self._orders(QueryOrderStatus.OPEN)
        if waiting:
            log.info("An order is already waiting (%s); nothing more to do",
                     ", ".join(o.client_order_id or str(o.id) for o in waiting))
            return action
        if action == "buy":
            self._buy(account, day)
        elif action == "sell":
            self._sell(day)
        return action

    # ---- act ----
    def _send(self, request):
        try:
            return self.trading.submit_order(request)
        except APIError as e:
            # The fixed ID makes Alpaca reject a second order for the same signal.
            if e.status_code == 422 and "client_order_id" in str(e):
                log.info("Today's order was already sent; nothing more to do")
                return None
            raise

    def _buy(self, account, day):
        cash = float(getattr(account, "non_marginable_buying_power", None) or account.cash)
        notional = round(min(cash, float(account.cash)) * self.cfg.max_position_pct, 2)
        if notional < MIN_ORDER:
            log.warning("Only $%.2f to spend; no buy sent", notional)
            return
        log.info("Buy $%.2f of %s at market%s", notional, self.symbol,
                 " (dry run)" if self.dry_run else "")
        if self.dry_run:
            return
        self._send(MarketOrderRequest(
            symbol=self.symbol, notional=notional, side=OrderSide.BUY,
            time_in_force=TimeInForce.GTC, client_order_id=f"{self.prefix}{day:%Y%m%d}-buy"))

    def _sell(self, day):
        qty, _ = self._holding()
        log.info("Sell all %g %s at market%s", qty, self.symbol,
                 " (dry run)" if self.dry_run else "")
        if self.dry_run:
            return
        self._send(MarketOrderRequest(
            symbol=self.symbol, qty=qty, side=OrderSide.SELL,
            time_in_force=TimeInForce.GTC, client_order_id=f"{self.prefix}{day:%Y%m%d}-sell"))

    # ---- week-one check of the order code ----
    def test_order(self, notional: float, paper: bool):
        """Buy a few dollars of the pair, then sell it all. Paper accounts only."""
        if not paper:
            raise RuntimeError("The test order only runs on a paper account")
        if notional < MIN_ORDER:
            raise ValueError(f"Use at least ${MIN_ORDER:g}")
        self._account()
        if self._holding()[0] or self._orders(QueryOrderStatus.OPEN):
            raise RuntimeError("The account already holds or is trading this pair; "
                               "the test order needs it empty")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        bought = self._wait(self.trading.submit_order(MarketOrderRequest(
            symbol=self.symbol, notional=round(notional, 2), side=OrderSide.BUY,
            time_in_force=TimeInForce.GTC, client_order_id=f"{self.prefix}test-{stamp}-buy")))
        qty, _ = self._holding_any()
        sold = self._wait(self.trading.submit_order(MarketOrderRequest(
            symbol=self.symbol, qty=qty, side=OrderSide.SELL,
            time_in_force=TimeInForce.GTC, client_order_id=f"{self.prefix}test-{stamp}-sell")))
        for name, o in (("Bought", bought), ("Sold", sold)):
            log.info("%s %s %s at %s", name, o.filled_qty, self.symbol, o.filled_avg_price)
        left, _ = self._holding_any()
        if left:
            log.warning("%g %s is left over after the test", left, self.symbol)
        return bought, sold

    def _holding_any(self):
        """Our pair's quantity, however small."""
        for p in self.trading.get_all_positions():
            if plain(p.symbol) == plain(self.symbol):
                return float(p.qty), abs(float(p.market_value or 0))
        return 0.0, 0.0

    def _wait(self, order):
        deadline = time.monotonic() + self.wait_timeout
        while True:
            order = self.trading.get_order_by_id(order.id)
            status = _value(order.status)
            if status == "filled":
                return order
            if status in ("canceled", "expired", "rejected"):
                raise RuntimeError(f"Test order {order.client_order_id} ended as {status}")
            if time.monotonic() > deadline:
                raise RuntimeError(f"Test order {order.client_order_id} is still {status}; "
                                   "check the account")
            self.sleep(1)
