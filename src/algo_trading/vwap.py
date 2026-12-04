"""VWAP mean-reversion rules for minute bars. The backtest and the live bot both use this file.

VWAP is the volume-weighted average price since the open; it restarts every day.
Sigma is the volume-weighted standard deviation of price around it. A trade fades a
stretch beyond VWAP +/- band_sigma, aims to get back to VWAP, and is stopped out at
VWAP +/- stop_sigma. Every trade is closed by flatten_time, so nothing is held overnight.
"""
import math
from datetime import time
from enum import Enum

import pandas as pd

from .config import VwapConfig


class Signal(str, Enum):
    LONG = "long"
    SHORT = "short"
    EXIT = "exit"
    HOLD = "hold"


def add_vwap(bars: pd.DataFrame) -> pd.DataFrame:
    """Add session `vwap` and `sigma` columns, restarting each day."""
    out = bars.copy()
    if "bar_vwap" in out.columns:
        price = out["bar_vwap"]
    else:
        price = (out["high"] + out["low"] + out["close"]) / 3
    day = out.index.normalize()
    vol = out["volume"]
    v = vol.groupby(day).cumsum()
    pv = (price * vol).groupby(day).cumsum()
    p2v = (price * price * vol).groupby(day).cumsum()
    vwap = (pv / v).where(v > 0)
    out["vwap"] = vwap
    out["sigma"] = (p2v / v - vwap * vwap).clip(lower=0) ** 0.5
    return out


def decide(row, side: int, cfg: VwapConfig, now: time, entries_today: int = 0,
           last_entry: time | None = None) -> Signal:
    """Pick a signal from one finished bar. `side` is +1 long, -1 short, 0 flat."""
    vwap, sigma, close = row["vwap"], row["sigma"], row["close"]
    if pd.isna(vwap) or pd.isna(sigma):
        return Signal.HOLD
    if side > 0:
        return Signal.EXIT if close >= vwap else Signal.HOLD
    if side < 0:
        return Signal.EXIT if close <= vwap else Signal.HOLD
    start, cfg_last, _ = cfg.times
    if not start <= now <= (last_entry or cfg_last) or entries_today >= cfg.max_trades_per_day:
        return Signal.HOLD
    if sigma <= 0:
        return Signal.HOLD
    if close < vwap - cfg.band_sigma * sigma and (not cfg.confirm or close > row["open"]):
        return Signal.LONG
    if (cfg.allow_short and close > vwap + cfg.band_sigma * sigma
            and (not cfg.confirm or close < row["open"])):
        return Signal.SHORT
    return Signal.HOLD


def stop_for(row, side: int, cfg: VwapConfig) -> float:
    """Stop-loss price for a trade on `side`, set from the signal bar."""
    return round(row["vwap"] - side * cfg.stop_sigma * row["sigma"], 2)


def daily_limit_hit(equity: float, day_start: float, cfg: VwapConfig) -> bool:
    """True once today's loss, counting any open trade, reaches the daily limit."""
    limit = cfg.daily_loss_limit_pct
    return limit > 0 and equity <= day_start * (1 - limit)


def position_size(equity: float, cash: float, price: float, stop: float, side: int,
                  cfg: VwapConfig) -> int:
    """Whole shares. Longs never use borrowed money; shorts are capped by max_short_pct."""
    risk_per_share = abs(price - stop)
    if risk_per_share <= 0 or price <= 0:
        return 0
    by_risk = equity * cfg.risk_pct / risk_per_share
    budget = equity if side < 0 else min(equity, cash)
    cap = min(cfg.max_position_pct, cfg.max_short_pct) if side < 0 else cfg.max_position_pct
    by_cap = budget * cap / price
    return max(0, math.floor(min(by_risk, by_cap)))
