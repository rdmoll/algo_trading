"""Download BTC/USD prices from Alpaca: data/btc-alpaca.csv (daily) and data/btc-hourly.csv.

Alpaca's crypto prices start in January 2021 and need no keys.
Times are UTC. The unfinished day and hour are left out.
"""
from datetime import datetime, timezone
from pathlib import Path

from algo_trading.data import load_alpaca_crypto

SYMBOL = "BTC/USD"
DATA = Path(__file__).resolve().parent.parent / "data"


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    for name, label, hourly in (("btc-alpaca.csv", "date", False),
                                ("btc-hourly.csv", "timestamp", True)):
        bars = load_alpaca_crypto(SYMBOL, datetime(2021, 1, 1, tzinfo=timezone.utc), hourly=hourly)
        bars.to_csv(DATA / name, index_label=label)
        print(f"Saved {len(bars)} {'hours' if hourly else 'days'} "
              f"({bars.index[0]} to {bars.index[-1]}) to {DATA / name}")


if __name__ == "__main__":
    main()
