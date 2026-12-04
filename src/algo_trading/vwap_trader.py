"""Live VWAP trading. Start it before the open; it runs until flatten time, then quits.

Each minute it reads the bars finished so far today, decides, and trades. Every entry
goes in with a stop-loss that Alpaca holds, so a crash mid-trade still leaves a stop.
The bot saves nothing between runs: it asks Alpaca what it owns, so it is safe to
restart. Entry orders get IDs starting "vwap-<SYMBOL>-", which is how it recognises
its own trades. It refuses to touch a position it did not open.
"""
import logging
import time as clock_time
from datetime import datetime, timedelta, time
from zoneinfo import ZoneInfo

from alpaca.common.exceptions import APIError
from alpaca.trading.enums import (OrderClass, OrderSide, OrderType, QueryOrderStatus,
                                  TimeInForce)
from alpaca.trading.requests import (GetCalendarRequest, GetOrdersRequest,
                                     MarketOrderRequest, StopLossRequest, StopOrderRequest)

from .config import VwapConfig
from .data import load_alpaca_minutes
from .vwap import Signal, add_vwap, daily_limit_hit, decide, position_size, stop_for

log = logging.getLogger(__name__)
NY = ZoneInfo("America/New_York")
STALE = timedelta(minutes=3)  # skip a minute if the newest bar is older than this


class VwapTrader:
    def __init__(self, trading, data, cfg: VwapConfig, symbol: str, dry_run=False,
                 cancel_timeout=30.0, load_bars=load_alpaca_minutes, sleep=clock_time.sleep):
        self.trading, self.data, self.cfg, self.symbol = trading, data, cfg, symbol
        self.dry_run, self.cancel_timeout = dry_run, cancel_timeout
        self.load_bars, self.sleep = load_bars, sleep
        self.prefix = f"vwap-{symbol}-"
        self.halted = None   # the date the daily loss limit was hit
        self.session = None  # (open, close) of today, naive New York time

    # ---- read from Alpaca ----
    def _now(self):
        return self.trading.get_clock().timestamp.astimezone(NY).replace(tzinfo=None)

    def _position(self):
        try:
            return self.trading.get_open_position(self.symbol)
        except APIError as e:
            if e.status_code == 404:
                return None
            raise

    def _qty(self):
        p = self._position()
        if p is None:
            return 0
        q = float(p.qty)
        if q != int(q) or q == 0:
            raise RuntimeError(f"Unexpected position of {p.qty} shares; check the account")
        return int(q)

    def _open_orders(self):
        return self.trading.get_orders(GetOrdersRequest(
            status=QueryOrderStatus.OPEN, symbols=[self.symbol], nested=False, limit=500))

    def _our_entries(self, since: datetime):
        orders = self.trading.get_orders(GetOrdersRequest(
            status=QueryOrderStatus.ALL, symbols=[self.symbol], nested=False, limit=500,
            after=since.replace(tzinfo=NY)))
        return [o for o in orders if (o.client_order_id or "").startswith(self.prefix)]

    def _entries_today(self, day):
        tag = f"{self.prefix}{day:%Y%m%d}"
        opened = self._our_entries(datetime.combine(day, time(0)))
        return sum(1 for o in opened
                   if o.client_order_id.startswith(tag) and float(o.filled_qty or 0) > 0)

    def _load_session(self, day):
        days = self.trading.get_calendar(GetCalendarRequest(start=day, end=day))
        today = [d for d in days if d.date == day]
        if not today:
            return None
        return today[0].open, today[0].close

    # ---- schedule ----
    def _limits(self):
        """Flatten and last-entry times for today; earlier on half days."""
        open_, close = self.session
        start, last, flatten = self.cfg.times
        day = open_.date()
        flatten_at = min(datetime.combine(day, flatten), close - timedelta(minutes=5))
        last_at = min(datetime.combine(day, last), flatten_at - timedelta(minutes=5))
        return flatten_at, last_at

    def run(self):
        clock = self.trading.get_clock()
        now = clock.timestamp.astimezone(NY).replace(tzinfo=None)
        account = self.trading.get_account()
        if account.trading_blocked or account.account_blocked:
            raise RuntimeError("Alpaca has blocked trading on this account")
        self.session = self._load_session(now.date())
        if self.session is None:
            log.info("The market is closed today; nothing to do")
            return
        open_, close = self.session
        if now >= close:
            log.info("Today's session is over; nothing to do")
            return
        if now < open_:
            log.info("Waiting for the open at %s", open_.strftime("%H:%M"))
            self.sleep((open_ - now).total_seconds())
        self._check_start_position()
        flatten_at, _ = self._limits()
        while True:
            now = self._now()
            if now >= flatten_at:
                break
            self.step(now)
            # Wake a few seconds after the next minute, once its bar is published.
            wake = now.replace(second=0, microsecond=0) + timedelta(minutes=1, seconds=5)
            self.sleep(max(0.0, (min(wake, flatten_at) - self._now()).total_seconds()))
        if self._qty():
            self._close("end of day")
        log.info("Done for the day")

    def _check_start_position(self):
        """Refuse a position the bot did not open; close one left from an earlier day."""
        qty = self._qty()
        if not qty:
            return
        today = self.session[0].date()
        ours = self._our_entries(datetime.combine(today - timedelta(days=7), time(0)))
        if not ours:
            raise RuntimeError(
                f"The account holds {qty} {self.symbol} shares that the vwap bot did not open "
                "(another strategy?). Use a separate Alpaca account for each strategy.")
        latest = max(o.client_order_id[len(self.prefix):len(self.prefix) + 8] for o in ours)
        if latest != f"{today:%Y%m%d}":
            log.warning("Found a vwap trade left over from %s; closing it", latest)
            self._close("left over from an earlier day")

    # ---- one minute ----
    def _loss_limit_hit(self, day):
        """Check today's loss. Past the limit, close any trade and block new ones.

        Runs before prices are loaded, so missing prices cannot skip it. Alpaca's
        last_equity is the account value at the previous close, so a restart still
        counts today's earlier losses.
        """
        if self.halted != day:
            account = self.trading.get_account()
            equity, start = float(account.equity), float(account.last_equity)
            if not daily_limit_hit(equity, start, self.cfg):
                return False
            self.halted = day
            log.warning("Daily loss limit hit: account went from %.2f to %.2f. No new trades today",
                        start, equity)
        qty, orders = self._qty(), self._open_orders()
        exit_side = OrderSide.SELL if qty > 0 else OrderSide.BUY
        if qty and any(o.side == exit_side and o.type == OrderType.MARKET for o in orders):
            log.info("A closing order is already waiting")
        elif qty or orders:
            self._close("daily loss limit")
        return True

    def step(self, now: datetime):
        open_, _ = self.session
        if self._loss_limit_hit(open_.date()):
            return
        _, last_at = self._limits()
        minute = now.replace(second=0, microsecond=0)
        bars = self.load_bars(self.data, self.symbol, open_.replace(tzinfo=NY),
                              feed=self.cfg.feed)
        bars = bars[(bars.index >= open_) & (bars.index < minute)]
        if bars.empty:
            log.info("No finished bars yet")
            return
        data = add_vwap(bars)
        row, bar_time = data.iloc[-1], data.index[-1]
        if minute - bar_time > STALE:
            log.warning("Newest bar is from %s; skipping this minute", bar_time.strftime("%H:%M"))
            return
        qty, orders = self._qty(), self._open_orders()
        side = (qty > 0) - (qty < 0)
        entries = self._entries_today(open_.date())
        signal = decide(row, side, self.cfg, bar_time.time(), entries, last_at.time())
        log.info("%s close=%.2f vwap=%.2f sigma=%.3f shares=%d entries=%d signal=%s",
                 bar_time.strftime("%H:%M"), row["close"], row["vwap"], row["sigma"], qty,
                 entries, signal.value)
        if qty:
            if signal is Signal.EXIT:
                self._close("back to vwap")
            else:
                self._check_stop(qty, orders, row)
        elif orders:
            log.info("An order is already waiting; nothing to do")
        elif signal in (Signal.LONG, Signal.SHORT):
            self._enter(1 if signal is Signal.LONG else -1, row, bar_time)

    # ---- act ----
    def _enter(self, side, row, bar_time):
        account = self.trading.get_account()
        price, stop = float(row["close"]), stop_for(row, side, self.cfg)
        shares = position_size(float(account.equity), float(account.cash), price, stop, side,
                               self.cfg)
        if not shares:
            log.warning("Trade too small for one share")
            return
        log.info("%s %d %s, stop %.2f%s", "Buy" if side > 0 else "Short", shares, self.symbol,
                 stop, " (dry run)" if self.dry_run else "")
        if self.dry_run:
            return
        # OTO: Alpaca turns on the stop as soon as the entry fills. The ID is unique
        # per bar, so a restart cannot send the same entry twice.
        self.trading.submit_order(MarketOrderRequest(
            symbol=self.symbol, qty=shares, side=OrderSide.BUY if side > 0 else OrderSide.SELL,
            time_in_force=TimeInForce.GTC, order_class=OrderClass.OTO,
            stop_loss=StopLossRequest(stop_price=stop),
            client_order_id=f"{self.prefix}{bar_time:%Y%m%d-%H%M}"))

    def _check_stop(self, qty, orders, row):
        """Put back a missing stop. If price is already past it, close instead."""
        exit_side = OrderSide.SELL if qty > 0 else OrderSide.BUY
        if any(o.side == exit_side and o.type == OrderType.MARKET for o in orders):
            log.info("A closing order is already waiting")
            return
        stops =[o for o in orders if o.side == exit_side and o.type == OrderType.STOP]
        covered = sum(int(float(o.qty)) - int(float(o.filled_qty or 0)) for o in stops)
        missing = abs(qty) - covered
        if missing <= 0:
            return
        side = 1 if qty > 0 else -1
        stop = stop_for(row, side, self.cfg)
        if side * (row["close"] - stop) <= 0:
            self._close("past the stop with no stop order")
        else:
            self._protect(side * missing, stop)

    def _protect(self, qty, stop):
        log.warning("Adding a missing stop: %d shares at %.2f%s", abs(qty), stop,
                    " (dry run)" if self.dry_run else "")
        if not self.dry_run:
            self.trading.submit_order(StopOrderRequest(
                symbol=self.symbol, qty=abs(qty), time_in_force=TimeInForce.GTC,
                side=OrderSide.SELL if qty > 0 else OrderSide.BUY, stop_price=stop))

    def _close(self, reason):
        log.info("Close %s: %s%s", self.symbol, reason, " (dry run)" if self.dry_run else "")
        if self.dry_run:
            return
        orders = self._open_orders()
        stops = [o for o in orders if o.type == OrderType.STOP]
        stop = float(stops[0].stop_price) if stops else None
        try:
            # The stop reserves the shares, so cancel it first.
            for o in orders:
                self.trading.cancel_order_by_id(o.id)
            deadline = clock_time.monotonic() + self.cancel_timeout
            while self._open_orders():
                if clock_time.monotonic() > deadline:
                    raise RuntimeError("Timed out waiting for old orders to cancel")
                self.sleep(1)
            if self._position() is None:
                log.info("The stop already closed the trade")
                return
            # Sells a long or buys back a short; it cannot flip the position.
            self.trading.close_position(self.symbol)
        except Exception:
            log.exception("Close failed; putting the stop back if needed")
            left = self._qty()
            if left and stop is not None and not self._open_orders():
                self._protect(left, stop)
            raise
