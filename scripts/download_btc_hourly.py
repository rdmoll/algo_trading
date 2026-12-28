"""Download hourly BTC/USD prices from Alpaca to data/btc-hourly.csv.

Alpaca's crypto prices start in January 2021 and need no keys.
Times are UTC. The unfinished hour is left out.
"""
from datetime import datetime, timezone
from pathlib import Path

from algo_trading.data import load_alpaca_crypto_hours

PATH = Path(__file__).resolve().parent.parent / "data" / "btc-hourly.csv"


def main():
    bars = load_alpaca_crypto_hours("BTC/USD", datetime(2021, 1, 1, tzinfo=timezone.utc))
    PATH.parent.mkdir(parents=True, exist_ok=True)
    bars.to_csv(PATH, index_label="timestamp")
    print(f"Saved {len(bars)} hours ({bars.index[0]} to {bars.index[-1]}) to {PATH}")


if __name__ == "__main__":
    main()
