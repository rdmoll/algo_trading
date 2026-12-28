"""Command line: `algo-trading backtest`, `compare`, `trade`, `test-order` and `replay`."""
import argparse
import logging
import sys
from dataclasses import fields, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
from dotenv import find_dotenv, load_dotenv

from .backtest import format_report, run_backtest
from .compare import (DAILY, compare, compare_rotation, format_comparison, format_summary,
                      warmup_days)
from .config import AlpacaConfig, BacktestConfig, load_settings
from .data import (file_name, is_crypto, load_alpaca, load_alpaca_crypto,
                   load_alpaca_crypto_hours, load_alpaca_minutes, load_csv, load_hour_csv,
                   load_minute_csv)

STRATEGIES = {
    "rsi": "daily: buy a short dip in an uptrend (2-day RSI), hold for days",
    "vwap": "intraday: fade stretches away from VWAP on minute bars, flat by the close",
    "trend": "daily: own the symbol while above its long-term average (backtest only)",
    "breakout": "daily: buy a new 50-day high, sell a new 20-day low (trades crypto only)",
    "hourly-breakout": "hourly: buy new 72-hour highs in an uptrend (crypto, backtest only)",
    "rotation": "monthly: hold the ETFs or coins that rose most lately (backtest only)",
}
BACKTEST_ONLY = ("trend", "rotation", "hourly-breakout")


def main(argv=None):
    load_dotenv(find_dotenv(usecwd=True))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(prog="algo-trading")
    sub = parser.add_subparsers(dest="command", required=True)
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--config", default="config.toml", help="settings file")
    shared.add_argument("--strategy", choices=STRATEGIES, default="rsi",
                        help="; ".join(f"{k} = {v}" for k, v in STRATEGIES.items())
                        + " (default: rsi)")
    # Backtest options left off the command line use the settings file.
    bt = sub.add_parser("backtest", parents=[shared], help="test a strategy on past prices")
    bt.add_argument("--csv", help="price file: daily for rsi and trend, minute bars for vwap, "
                    "hourly for hourly-breakout")
    bt.add_argument("--start", help="first possible trade date")
    bt.add_argument("--end", help="last date")
    bt.add_argument("--cash", type=float, help="starting money")
    bt.add_argument("--slippage-bps", type=float, help="2 means 0.02%% per fill")
    bt.add_argument("--out", help="folder for trades.csv and equity.csv")
    bt.add_argument("--csv-dir", help="rotation: read each symbol's prices from this folder "
                    "(spy.csv, btc-usd.csv); otherwise download from Alpaca")
    cmp = sub.add_parser("compare", help="backtest every daily strategy side by side, "
                         "with the newest years held back as a test period")
    cmp.add_argument("--config", default="config.toml", help="settings file")
    cmp.add_argument("--strategies", default=",".join(DAILY),
                     help=f"comma-separated, from: {', '.join(DAILY)}, rotation "
                     f"(default: {','.join(DAILY)}). rotation uses the symbols in [rotation]")
    cmp.add_argument("--symbols", help="comma-separated, like SPY,AAPL,BTC/USD "
                     "(default: the symbol in the settings file)")
    cmp.add_argument("--csv", help="daily price file, for one symbol")
    cmp.add_argument("--csv-dir", help="with --symbols: read each symbol's prices from "
                     "this folder (spy.csv, btc-usd.csv); otherwise download from Alpaca")
    cmp.add_argument("--start", help="first possible trade date")
    cmp.add_argument("--end", help="last date")
    cmp.add_argument("--test-start", help="first day of the test years")
    cmp.add_argument("--test-years", type=float, help="years to hold back, if no --test-start")
    cmp.add_argument("--cash", type=float, help="starting money")
    cmp.add_argument("--slippage-bps", type=float, help="2 means 0.02%% per fill")
    cmp.add_argument("--out", help="folder for comparison.csv")
    keys = argparse.ArgumentParser(add_help=False)
    keys.add_argument("--env-file", help="read the Alpaca keys from this file instead of "
                      ".env, like .env.btc")
    tr = sub.add_parser("trade", parents=[shared, keys],
                        help="rsi and breakout: check once and quit; vwap: trade until the close")
    tr.add_argument("--dry-run", action="store_true", help="log the plan but send no orders")
    to = sub.add_parser("test-order", parents=[keys],
                        help="breakout: buy a few dollars of the pair, then sell it, "
                        "to check the order code (paper accounts only)")
    to.add_argument("--config", default="config.toml", help="settings file")
    to.add_argument("--notional", type=float, default=20.0, help="dollars to buy (default 20)")
    rp = sub.add_parser("replay", parents=[keys],
                        help="breakout: replay the rules over the paper days and line them "
                        "up with the paper account's fills")
    rp.add_argument("--config", default="config.toml", help="settings file")
    rp.add_argument("--start", required=True, help="first paper-trading day, like 2027-01-05")
    rp.add_argument("--out", help="folder for replay_days.csv and replay_trades.csv")
    args = parser.parse_args(argv)
    try:
        if getattr(args, "env_file", None):
            if not Path(args.env_file).is_file():
                raise ValueError(f"No such file: {args.env_file}")
            load_dotenv(args.env_file, override=True)
        settings = load_settings(args.config)
        if args.command == "test-order":
            _test_order(settings, args.notional)
            return 0
        if args.command == "replay":
            _replay(settings, args.start, args.out)
            return 0
        if args.command == "compare":
            given = {f.name: getattr(args, f.name, None) for f in fields(BacktestConfig)}
            bt_cfg = replace(settings.backtest, **{k: v for k, v in given.items() if v is not None})
            names = _names(args.strategies)
            daily = [n for n in names if n != "rotation"]
            if daily or "rotation" not in names:
                _compare(bt_cfg, settings, daily, _names(args.symbols or ""), args.csv_dir)
            if "rotation" in names:
                _compare_rotation(bt_cfg, settings, args.csv_dir)
        elif args.command == "backtest":
            given = {f.name: getattr(args, f.name, None) for f in fields(BacktestConfig)}
            if args.strategy == "vwap":
                given["minute_csv"], given["csv"] = given["csv"], None
            if args.strategy == "hourly-breakout":
                given["hour_csv"], given["csv"] = given["csv"], None
            bt_cfg = replace(settings.backtest, **{k: v for k, v in given.items() if v is not None})
            if args.strategy == "vwap":
                _backtest_vwap(bt_cfg, settings)
            elif args.strategy == "trend":
                _backtest_trend(bt_cfg, settings)
            elif args.strategy == "breakout":
                _backtest_breakout(bt_cfg, settings)
            elif args.strategy == "hourly-breakout":
                _backtest_hourly_breakout(bt_cfg, settings)
            elif args.strategy == "rotation":
                _backtest_rotation(bt_cfg, settings, args.csv_dir)
            else:
                _backtest(bt_cfg, settings.strategy)
        else:
            symbol = settings.strategy.symbol
            if args.strategy in BACKTEST_ONLY:
                raise ValueError(f"The {args.strategy} strategy can only be backtested for now")
            if args.strategy == "breakout" and not is_crypto(symbol):
                raise ValueError("The breakout bot trades crypto pairs only, like BTC/USD")
            if is_crypto(symbol) and args.strategy != "breakout":
                raise ValueError(f"The {args.strategy} strategy can't trade crypto; "
                                 "use --strategy breakout")
            from .trader import make_clients
            alpaca = AlpacaConfig.from_env()
            logging.info("Account type: %s, strategy: %s, symbol: %s",
                         "PAPER" if alpaca.paper else "LIVE (real money)", args.strategy, symbol)
            if args.strategy == "breakout":
                from .breakout_trader import BreakoutTrader
                BreakoutTrader(make_clients(alpaca)[0], settings.breakout, symbol,
                               dry_run=args.dry_run).run()
            elif args.strategy == "vwap":
                from .vwap_trader import VwapTrader
                VwapTrader(*make_clients(alpaca), settings.vwap, settings.strategy.symbol,
                           dry_run=args.dry_run).run()
            else:
                from .trader import Trader
                Trader(*make_clients(alpaca), settings.strategy, dry_run=args.dry_run).run()
            # AWS counts this line to notice a day with no run.
            logging.info("Run finished")
    except Exception:
        logging.exception("Run failed")
        return 1
    return 0


def _crypto_trader(settings, dry_run=False):
    symbol = settings.strategy.symbol
    if not is_crypto(symbol):
        raise ValueError("Set a crypto pair like BTC/USD as `symbol` in the settings file")
    from .breakout_trader import BreakoutTrader
    from .trader import make_clients
    alpaca = AlpacaConfig.from_env()
    return BreakoutTrader(make_clients(alpaca)[0], settings.breakout, symbol,
                          dry_run=dry_run), alpaca


def _test_order(settings, notional):
    trader, alpaca = _crypto_trader(settings)
    logging.info("Test order: buy $%.2f of %s, then sell it", notional, trader.symbol)
    trader.test_order(notional, alpaca.paper)
    logging.info("Test order done")


def _replay(settings, start, out):
    from alpaca.common.enums import Sort
    from alpaca.trading.enums import QueryOrderStatus
    from alpaca.trading.requests import GetOrdersRequest

    from .breakout_trader import plain
    from .replay import decisions, fills_from_orders, format_replay, line_up
    trader, _ = _crypto_trader(settings)
    cfg, first = settings.breakout, pd.Timestamp(start)
    warmup = timedelta(days=max(cfg.entry_days, cfg.exit_days, cfg.trend_days) + 30)
    bars = load_alpaca_crypto(trader.symbol, (first - warmup).tz_localize(timezone.utc))
    days = decisions(bars, cfg, first)
    orders, after = [], first.tz_localize(timezone.utc) - timedelta(days=1)
    while True:  # Alpaca returns at most 500 orders a call
        batch = trader.trading.get_orders(GetOrdersRequest(
            status=QueryOrderStatus.CLOSED, symbols=[trader.symbol], nested=False, limit=500,
            after=after, direction=Sort.ASC))
        orders += batch
        if len(batch) < 500:
            break
        after = max(pd.Timestamp(o.submitted_at) for o in batch)
    fills = fills_from_orders(orders, f"breakout-{plain(trader.symbol)}-")
    table = line_up(days, bars, fills)
    print(f"{trader.symbol} breakout replay from {first.date()}, prices from Alpaca")
    print(format_replay(days, table))
    if out:
        folder = Path(out)
        folder.mkdir(parents=True, exist_ok=True)
        days.to_csv(folder / "replay_days.csv", index=False)
        table.to_csv(folder / "replay_trades.csv", index=False)
        print(f"\nSaved details to {folder}/")


def _names(text):
    return [n.strip() for n in text.split(",") if n.strip()]


def _dates(bt):
    start = datetime.fromisoformat(bt.start)
    end = datetime.fromisoformat(bt.end) if bt.end else None
    return start, end


def _daily_bars(bt, symbol, trend_days):
    """Daily prices up to `end`, with enough early history for the averages."""
    start, end = _dates(bt)
    if bt.csv:
        bars = load_csv(bt.csv)
    elif is_crypto(symbol):
        warmup = timedelta(days=trend_days * 2)
        bars = load_alpaca_crypto(symbol, (start - warmup).replace(tzinfo=timezone.utc),
                                  (end + timedelta(days=1)).replace(tzinfo=timezone.utc)
                                  if end else None)
    else:
        from .trader import make_clients
        _, data = make_clients(AlpacaConfig.from_env())
        warmup = timedelta(days=trend_days * 2)
        bars = load_alpaca(data, symbol, (start - warmup).replace(tzinfo=timezone.utc),
                           (end + timedelta(days=1)).replace(tzinfo=timezone.utc) if end else None)
    if end:
        bars = bars[bars.index <= end]
    return bars, start


def _compare(bt, settings, names, symbols, csv_dir):
    if symbols and bt.csv and not csv_dir:
        logging.info("With --symbols, prices come from Alpaca; use --csv-dir for files")
    tables = {}
    for symbol in symbols or [settings.strategy.symbol]:
        one = settings._replace(strategy=replace(settings.strategy, symbol=symbol))
        symbol = one.strategy.symbol
        csv = str(Path(csv_dir) / file_name(symbol)) if csv_dir else "" if symbols else bt.csv
        bars, _ = _daily_bars(replace(bt, csv=csv), symbol, warmup_days(one))
        tables[symbol] = compare(bars, one, bt, names)
        print(format_comparison(tables[symbol],
                                f"{symbol}: every daily strategy, same prices and costs"),
              end="\n\n")
    if len(tables) > 1:
        print(format_summary(tables), end="\n\n")
    print(f"Costs: {bt.slippage_bps:g} bps per fill. Crypto Sharpe ratios count 365 days a "
          "year, stocks 252. vwap needs minute prices: use `backtest --strategy vwap`.")
    if bt.out:
        out = Path(bt.out)
        out.mkdir(parents=True, exist_ok=True)
        table = pd.concat(tables, names=["symbol"]).reset_index(level=0)
        table.to_csv(out / "comparison.csv", index=False)
        print(f"Saved details to {out}/comparison.csv")


def _rotation_prices(bt, settings, csv_dir):
    days = settings.rotation.lookback_days + 1
    prices = {}
    for symbol in settings.rotation.symbols:
        csv = str(Path(csv_dir) / file_name(symbol)) if csv_dir else ""
        prices[symbol], _ = _daily_bars(replace(bt, csv=csv), symbol, days)
    return prices


def _compare_rotation(bt, settings, csv_dir):
    cfg = settings.rotation
    table = compare_rotation(_rotation_prices(bt, settings, csv_dir), settings, bt)
    print(format_comparison(table, f"Momentum rotation: hold the top {cfg.hold} of "
                            f"{', '.join(cfg.symbols)}; buy & hold is {cfg.benchmark}"))
    print(f"\nCosts: {bt.slippage_bps:g} bps per fill.")
    if bt.out:
        out = Path(bt.out)
        out.mkdir(parents=True, exist_ok=True)
        table.to_csv(out / "rotation_comparison.csv", index=False)
        print(f"Saved details to {out}/rotation_comparison.csv")


def _backtest_rotation(bt, settings, csv_dir):
    from .rotation import run_rotation_backtest
    cfg = settings.rotation
    start, _ = _dates(bt)
    result = run_rotation_backtest(_rotation_prices(bt, settings, csv_dir), cfg, bt.cash,
                                   bt.slippage_bps, start)
    _report(result, f"Momentum rotation over {', '.join(cfg.symbols)}, top {cfg.hold}; "
            f"buy & hold is {cfg.benchmark}; prices from {csv_dir or 'Alpaca'}", bt)


def _backtest_breakout(bt, settings):
    from .breakout import run_breakout_backtest
    symbol, cfg = settings.strategy.symbol, settings.breakout
    bars, start = _daily_bars(bt, symbol, max(cfg.entry_days, cfg.exit_days, cfg.trend_days) + 1)
    result = run_breakout_backtest(bars, cfg, bt.cash, bt.slippage_bps, start, is_crypto(symbol))
    _report(result, f"{symbol} breakout strategy, prices from {bt.csv or 'Alpaca'}", bt)


def _backtest_hourly_breakout(bt, settings):
    from .hourly_breakout import run_hourly_breakout_backtest
    symbol, cfg = settings.strategy.symbol, settings.hourly_breakout
    if not is_crypto(symbol):
        raise ValueError(f"hourly-breakout needs a crypto pair like BTC/USD, not {symbol} "
                         "(try --config hourly-btc.toml)")
    start, end = _dates(bt)
    stop = end + timedelta(days=1) if end else None
    if bt.hour_csv:
        bars = load_hour_csv(bt.hour_csv)
    else:
        warmup = timedelta(hours=2 * max(cfg.trend_hours, cfg.entry_hours, cfg.exit_hours,
                                         cfg.vol_hours))
        bars = load_alpaca_crypto_hours(symbol, (start - warmup).replace(tzinfo=timezone.utc),
                                        stop.replace(tzinfo=timezone.utc) if stop else None)
    if stop:
        bars = bars[bars.index < stop]
    result = run_hourly_breakout_backtest(bars, cfg, bt.cash, bt.slippage_bps, start)
    _report(result, f"{symbol} hourly-breakout strategy, hourly prices from "
            f"{bt.hour_csv or 'Alpaca'}", bt)


def _backtest_trend(bt, settings):
    from .trend import run_trend_backtest
    symbol, cfg = settings.strategy.symbol, settings.trend
    bars, start = _daily_bars(bt, symbol, cfg.trend_days)
    result = run_trend_backtest(bars, cfg, bt.cash, bt.slippage_bps, start, is_crypto(symbol))
    _report(result, f"{symbol} trend strategy, prices from {bt.csv or 'Alpaca'}", bt)


def _backtest(bt, cfg):
    bars, start = _daily_bars(bt, cfg.symbol, cfg.trend_days)
    result = run_backtest(bars, cfg, bt.cash, bt.slippage_bps, start, is_crypto(cfg.symbol))
    _report(result, f"{cfg.symbol} rsi strategy, prices from {bt.csv or 'Alpaca'}", bt)


def _backtest_vwap(bt, settings):
    from .vwap_backtest import run_vwap_backtest
    symbol = settings.strategy.symbol
    if is_crypto(symbol):
        raise ValueError("vwap is built around the stock market's hours; it can't test crypto")
    start, end = _dates(bt)
    stop = end + timedelta(days=1) if end else None
    if bt.minute_csv:
        bars = load_minute_csv(bt.minute_csv)
    else:
        from .trader import make_clients
        _, data = make_clients(AlpacaConfig.from_env())
        # Free Alpaca plans block the newest 15 minutes of full-market data.
        latest = datetime.now(timezone.utc) - timedelta(minutes=16)
        to = min(stop.replace(tzinfo=timezone.utc), latest) if stop else latest
        logging.info("Downloading %s minute bars from Alpaca; years of data take a few minutes",
                     symbol)
        bars = load_alpaca_minutes(data, symbol, start.replace(tzinfo=timezone.utc), to, "sip")
    if stop:
        bars = bars[bars.index < stop]
    result = run_vwap_backtest(bars, settings.vwap, bt.cash, bt.slippage_bps, start)
    _report(result, f"{symbol} vwap strategy, minute prices from {bt.minute_csv or 'Alpaca'}", bt)


def _report(result, title, bt):
    print(title)
    print(format_report(result))
    if bt.out:
        out = Path(bt.out)
        out.mkdir(parents=True, exist_ok=True)
        result.trades.to_csv(out / "trades.csv", index=False)
        result.equity.to_frame().join(result.benchmark).to_csv(out / "equity.csv", index_label="date")
        print(f"\nSaved details to {out}/")


if __name__ == "__main__":
    sys.exit(main())
