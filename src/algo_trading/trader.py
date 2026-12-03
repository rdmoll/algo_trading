"""One trading check. Run it once each trading day before the market opens.

The bot saves nothing between runs. It asks Alpaca what it owns each time, so it
is safe to restart. It expects to be the only thing trading this symbol.
"""
import logging
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from alpaca.common.exceptions import APIError
from alpaca.trading.enums import (OrderClass, OrderSide, OrderType, QueryOrderStatus,
                                  TimeInForce)
from alpaca.trading.requests import (GetCalendarRequest, GetOrdersRequest,
                                     MarketOrderRequest, StopLossRequest, StopOrderRequest)

from .config import StrategyConfig
from .data import load_alpaca
from .strategy import Action, add_indicators, decide, position_size, stop_price

log = logging.getLogger(__name__)
NY = ZoneInfo("America/New_York")


class Trader:
    def __init__(self, trading, data, cfg: StrategyConfig, dry_run=False,
                 cancel_timeout=30.0, load_bars=load_alpaca):
        self.trading, self.data, self.cfg = trading, data, cfg
        self.dry_run, self.cancel_timeout, self.load_bars = dry_run, cancel_timeout, load_bars

    # ---- read from Alpaca ----
    def _position(self):
        try:
            return self.trading.get_open_position(self.cfg.symbol)
        except APIError as e:
            if e.status_code == 404:  # 404 = we own none
                return None
            raise

    def _open_orders(self):
        return self.trading.get_orders(GetOrdersRequest(
            status=QueryOrderStatus.OPEN, symbols=[self.cfg.symbol], nested=False, limit=500))

    def _last_session(self, now):
        """The most recent trading day that has finished."""
        days = self.trading.get_calendar(GetCalendarRequest(
            start=now.date() - timedelta(days=14), end=now.date()))
        naive = now.replace(tzinfo=None)
        return max(d.date for d in days if d.close <= naive)

    # ---- act ----
    def run(self):
        clock = self.trading.get_clock()
        now = clock.timestamp.astimezone(NY)
        account = self.trading.get_account()
        if account.trading_blocked or account.account_blocked:
            raise RuntimeError("Alpaca has blocked trading on this account")

        session = self._last_session(now)
        # Extra history lets the averages settle.
        bars = self.load_bars(self.data, self.cfg.symbol,
                              now - timedelta(days=self.cfg.trend_days * 2 + 60))
        bars = bars[bars.index.date <= session]
        if bars.empty or bars.index[-1].date() != session:
            raise RuntimeError(f"Prices are out of date: expected {session}. No new trade placed")
        row = add_indicators(bars, self.cfg).iloc[-1]
        if row[["trend", "exit_avg", "rsi"]].isna().any():
            raise RuntimeError("Not enough price history. No new trade placed")

        position, orders = self._position(), self._open_orders()
        qty = int(float(position.qty)) if position else 0
        if position and (float(position.qty) != qty or qty < 1):
            raise RuntimeError(f"Unexpected position of {position.qty} shares; check the account")
        action = decide(row, qty > 0, self.cfg)
        log.info("%s close=%.2f trend=%.2f rsi=%.1f exit_avg=%.2f shares=%d action=%s",
                 session, row["close"], row["trend"], row["rsi"], row["exit_avg"], qty, action.value)

        if qty:
            self._manage(position, qty, orders, action, float(row["close"]))
        elif orders:
            log.info("An order is already waiting; nothing to do")
        elif action is Action.BUY:
            if clock.is_open:
                log.warning("Market is already open; skipping the late buy")
            else:
                self._buy(account, float(row["close"]), session)

    def _buy(self, account, price, session):
        shares = position_size(float(account.equity), float(account.cash), price, self.cfg)
        if not shares:
            log.warning("Not enough money for one share")
            return
        stop = stop_price(price, self.cfg)
        log.info("Buy %d %s, stop %.2f%s", shares, self.cfg.symbol, stop,
                 " (dry run)" if self.dry_run else "")
        if self.dry_run:
            return
        # OTO: Alpaca turns on the stop-loss as soon as the buy fills. The fixed ID
        # makes Alpaca reject a second buy for the same signal.
        self.trading.submit_order(MarketOrderRequest(
            symbol=self.cfg.symbol, qty=shares, side=OrderSide.BUY,
            time_in_force=TimeInForce.GTC, order_class=OrderClass.OTO,
            stop_loss=StopLossRequest(stop_price=stop),
            client_order_id=f"rsi-buy-{self.cfg.symbol}-{session:%Y%m%d}"))

    def _manage(self, position, qty, orders, action, close):
        sells = [o for o in orders if o.side == OrderSide.SELL]
        if any(o.type == OrderType.MARKET for o in sells):
            log.info("A sell order is already waiting; nothing to do")
            return
        stops = [o for o in sells if o.type == OrderType.STOP]
        covered = sum(int(float(o.qty)) - int(float(o.filled_qty or 0)) for o in stops)
        missing = qty - covered
        stop = stop_price(float(position.avg_entry_price), self.cfg)
        if action is Action.SELL or (missing > 0 and close <= stop):
            self._sell(orders, stop)
        elif missing > 0:
            self._protect(missing, stop)

    def _protect(self, qty, stop):
        log.warning("Adding a missing stop: %d shares at %.2f%s", qty, stop,
                    " (dry run)" if self.dry_run else "")
        if not self.dry_run:
            self.trading.submit_order(StopOrderRequest(
                symbol=self.cfg.symbol, qty=qty, side=OrderSide.SELL,
                time_in_force=TimeInForce.GTC, stop_price=stop))

    def _sell(self, orders, stop):
        log.info("Sell all %s%s", self.cfg.symbol, " (dry run)" if self.dry_run else "")
        if self.dry_run:
            return
        try:
            # The stop reserves our shares, so cancel it before selling.
            for o in orders:
                self.trading.cancel_order_by_id(o.id)
            deadline = time.monotonic() + self.cancel_timeout
            while self._open_orders():
                if time.monotonic() > deadline:
                    raise RuntimeError("Timed out waiting for old orders to cancel")
                time.sleep(1)
            if self._position() is None:
                log.info("The stop already sold the shares")
                return
            # close_position can only sell what we own, so it cannot go short.
            self.trading.close_position(self.cfg.symbol)
        except Exception:
            # Don't leave the shares without a stop-loss.
            log.exception("Sell failed; putting the stop back if needed")
            left = self._position()
            if left and not self._open_orders():
                self._protect(int(float(left.qty)), stop)
            raise


def make_clients(alpaca):
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.trading.client import TradingClient
    return (TradingClient(alpaca.api_key, alpaca.secret_key, paper=alpaca.paper),
            StockHistoricalDataClient(alpaca.api_key, alpaca.secret_key))
