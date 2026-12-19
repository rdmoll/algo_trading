"""The trading rules. The backtest and the live bot both use this file."""
from enum import Enum

import pandas as pd

from .config import StrategyConfig
from .data import round_down


class Action(str, Enum):
    BUY = "buy"
    SELL = "sell"
    HOLD = "hold"


def rsi(close: pd.Series, days: int) -> pd.Series:
    """Wilder's RSI: 0 means prices only fell lately, 100 means they only rose."""
    change = close.diff()
    gain = change.clip(lower=0).ewm(alpha=1 / days, adjust=False, min_periods=days).mean()
    loss = (-change.clip(upper=0)).ewm(alpha=1 / days, adjust=False, min_periods=days).mean()
    total = gain + loss
    return (100 * gain / total).where(total != 0, 50.0).where(total.notna())


def add_indicators(bars: pd.DataFrame, cfg: StrategyConfig) -> pd.DataFrame:
    out = bars.copy()
    out["trend"] = out["close"].rolling(cfg.trend_days).mean()
    out["exit_avg"] = out["close"].rolling(cfg.exit_days).mean()
    out["rsi"] = rsi(out["close"], cfg.rsi_days)
    return out


def decide(row, in_position: bool, cfg: StrategyConfig) -> Action:
    """Pick an action from one finished day. Trades happen at the next open."""
    if pd.isna(row["trend"]) or pd.isna(row["exit_avg"]) or pd.isna(row["rsi"]):
        return Action.HOLD
    if in_position:
        return Action.SELL if row["close"] > row["exit_avg"] else Action.HOLD
    if row["close"] > row["trend"] and row["rsi"] < cfg.rsi_entry:
        return Action.BUY
    return Action.HOLD


def stop_price(price: float, cfg: StrategyConfig) -> float:
    return round(price * (1 - cfg.stop_pct), 2)


def position_size(equity: float, cash: float, price: float, cfg: StrategyConfig,
                  fractional: bool = False) -> float:
    """Whole shares to buy, or a fraction if allowed. Never uses borrowed money."""
    by_risk = equity * cfg.risk_pct / (price * cfg.stop_pct)
    by_cap = min(equity * cfg.max_position_pct, cash * cfg.max_position_pct) / price
    return round_down(min(by_risk, by_cap), fractional)
