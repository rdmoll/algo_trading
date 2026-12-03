"""Command line: `algo-trading backtest` and `algo-trading trade`."""
import argparse
import logging
import sys
from dataclasses import fields, replace
from datetime import datetime, timedelta
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

from .backtest import format_report, run_backtest
from .config import AlpacaConfig, BacktestConfig, load_config
from .data import load_alpaca, load_csv


def main(argv=None):
    load_dotenv(find_dotenv(usecwd=True))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(prog="algo-trading")
    sub = parser.add_subparsers(dest="command", required=True)
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--config", default="config.toml", help="settings file")
    # Backtest options left off the command line use the settings file.
    bt = sub.add_parser("backtest", parents=[shared], help="test the strategy on past prices")
    bt.add_argument("--csv", help="price file (date,open,high,low,close,volume)")
    bt.add_argument("--start", help="first possible trade date")
    bt.add_argument("--end", help="last date")
    bt.add_argument("--cash", type=float, help="starting money")
    bt.add_argument("--slippage-bps", type=float, help="2 means 0.02%% per fill")
    bt.add_argument("--out", help="folder for trades.csv and equity.csv")
    tr = sub.add_parser("trade", parents=[shared], help="check once and trade if the rules say so")
    tr.add_argument("--dry-run", action="store_true", help="log the plan but send no orders")
    args = parser.parse_args(argv)
    try:
        cfg, bt_cfg = load_config(args.config)
        if args.command == "backtest":
            given = {f.name: getattr(args, f.name) for f in fields(BacktestConfig)
                     if getattr(args, f.name) is not None}
            _backtest(replace(bt_cfg, **given), cfg)
        else:
            from .trader import Trader, make_clients
            alpaca = AlpacaConfig.from_env()
            logging.info("Account type: %s", "PAPER" if alpaca.paper else "LIVE (real money)")
            Trader(*make_clients(alpaca), cfg, dry_run=args.dry_run).run()
    except Exception:
        logging.exception("Run failed")
        return 1
    return 0


def _backtest(bt, cfg):
    start = datetime.fromisoformat(bt.start)
    end = datetime.fromisoformat(bt.end) if bt.end else None
    if bt.csv:
        bars = load_csv(bt.csv)
    else:
        from datetime import timezone
        from .trader import make_clients
        _, data = make_clients(AlpacaConfig.from_env())
        warmup = timedelta(days=cfg.trend_days * 2)
        bars = load_alpaca(data, cfg.symbol, (start - warmup).replace(tzinfo=timezone.utc),
                           (end + timedelta(days=1)).replace(tzinfo=timezone.utc) if end else None)
    if end:
        bars = bars[bars.index <= end]
    result = run_backtest(bars, cfg, bt.cash, bt.slippage_bps, start)
    print(f"{cfg.symbol}, prices from {bt.csv or 'Alpaca'}")
    print(format_report(result))
    if bt.out:
        out = Path(bt.out)
        out.mkdir(parents=True, exist_ok=True)
        result.trades.to_csv(out / "trades.csv", index=False)
        result.equity.to_frame().join(result.benchmark).to_csv(out / "equity.csv", index_label="date")
        print(f"\nSaved details to {out}/")


if __name__ == "__main__":
    sys.exit(main())
