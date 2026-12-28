"""Command line: `algo-trading backtest` and `algo-trading trade`, for every strategy."""
import argparse
import logging
import sys
from dataclasses import fields, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

from .backtest import format_report, run_backtest
from .config import AlpacaConfig, BacktestConfig, load_settings
from .data import (
    load_alpaca, load_alpaca_crypto, load_alpaca_minutes, load_csv, load_hour_csv, load_minute_csv)

STRATEGIES = {
    "rsi": "daily: buy a short dip in an uptrend (2-day RSI), hold for days",
    "vwap": "intraday: fade stretches away from VWAP on minute bars, flat by the close",
    "trend": "daily: own the symbol while above its long-term average (backtest only)",
    "breakout": "hourly: buy new highs in an uptrend, for crypto (backtest only)",
}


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
                                 "hourly for breakout")
    bt.add_argument("--start", help="first possible trade date")
    bt.add_argument("--end", help="last date")
    bt.add_argument("--cash", type=float, help="starting money")
    bt.add_argument("--slippage-bps", type=float, help="2 means 0.02%% per fill")
    bt.add_argument("--out", help="folder for trades.csv and equity.csv")
    tr = sub.add_parser("trade", parents=[shared],
                        help="rsi: check once and quit; vwap: trade until the close")
    tr.add_argument("--dry-run", action="store_true", help="log the plan but send no orders")
    args = parser.parse_args(argv)
    try:
        settings = load_settings(args.config)
        if args.command == "backtest":
            given = {f.name: getattr(args, f.name, None) for f in fields(BacktestConfig)}
            if args.strategy == "vwap":
                given["minute_csv"], given["csv"] = given["csv"], None
            if args.strategy == "breakout":
                given["hour_csv"], given["csv"] = given["csv"], None
            bt_cfg = replace(settings.backtest, **{k: v for k, v in given.items() if v is not None})
            if args.strategy == "vwap":
                _backtest_vwap(bt_cfg, settings)
            elif args.strategy == "trend":
                _backtest_trend(bt_cfg, settings)
            elif args.strategy == "breakout":
                _backtest_breakout(bt_cfg, settings)
            else:
                _backtest(bt_cfg, settings.strategy)
        else:
            if args.strategy in ("trend", "breakout"):
                raise ValueError(f"The {args.strategy} strategy can only be backtested for now")
            from .trader import make_clients
            alpaca = AlpacaConfig.from_env()
            logging.info("Account type: %s, strategy: %s",
                         "PAPER" if alpaca.paper else "LIVE (real money)", args.strategy)
            if args.strategy == "vwap":
                from .vwap_trader import VwapTrader
                VwapTrader(*make_clients(alpaca), settings.vwap, settings.strategy.symbol,
                           dry_run=args.dry_run).run()
            else:
                from .trader import Trader
                Trader(*make_clients(alpaca), settings.strategy, dry_run=args.dry_run).run()
    except Exception:
        logging.exception("Run failed")
        return 1
    return 0


def _dates(bt):
    start = datetime.fromisoformat(bt.start)
    end = datetime.fromisoformat(bt.end) if bt.end else None
    return start, end


def _daily_bars(bt, symbol, trend_days):
    """Daily prices up to `end`, with enough early history for the averages."""
    start, end = _dates(bt)
    if bt.csv:
        bars = load_csv(bt.csv)
    else:
        from .trader import make_clients
        _, data = make_clients(AlpacaConfig.from_env())
        warmup = timedelta(days=trend_days * 2)
        bars = load_alpaca(data, symbol, (start - warmup).replace(tzinfo=timezone.utc),
                           (end + timedelta(days=1)).replace(tzinfo=timezone.utc) if end else None)
    if end:
        bars = bars[bars.index <= end]
    return bars, start


def _backtest_trend(bt, settings):
    from .trend import run_trend_backtest
    symbol, cfg = settings.strategy.symbol, settings.trend
    bars, start = _daily_bars(bt, symbol, cfg.trend_days)
    result = run_trend_backtest(bars, cfg, bt.cash, bt.slippage_bps, start)
    _report(result, f"{symbol} trend strategy, prices from {bt.csv or 'Alpaca'}", bt)


def _backtest_breakout(bt, settings):
    from .breakout import run_breakout_backtest
    symbol, cfg = settings.strategy.symbol, settings.breakout
    if "/" not in symbol:
        raise ValueError(f"breakout needs a crypto symbol like BTC/USD, not {symbol} "
                         "(try --config btc.toml)")
    start, end = _dates(bt)
    stop = end + timedelta(days=1) if end else None
    if bt.hour_csv:
        bars = load_hour_csv(bt.hour_csv)
    else:
        warmup = timedelta(hours=2 * max(cfg.trend_hours, cfg.entry_hours, cfg.exit_hours,
                                         cfg.vol_hours))
        bars = load_alpaca_crypto(symbol, (start - warmup).replace(tzinfo=timezone.utc),
                                  stop.replace(tzinfo=timezone.utc) if stop else None, hourly=True)
    if stop:
        bars = bars[bars.index < stop]
    result = run_breakout_backtest(bars, cfg, bt.cash, bt.slippage_bps, start)
    _report(result, f"{symbol} breakout strategy, hourly prices from {bt.hour_csv or 'Alpaca'}", bt)


def _backtest(bt, cfg):
    bars, start = _daily_bars(bt, cfg.symbol, cfg.trend_days)
    result = run_backtest(bars, cfg, bt.cash, bt.slippage_bps, start)
    _report(result, f"{cfg.symbol} rsi strategy, prices from {bt.csv or 'Alpaca'}", bt)


def _backtest_vwap(bt, settings):
    from .vwap_backtest import run_vwap_backtest
    symbol = settings.strategy.symbol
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
