"""Settings, read from environment variables."""
import os
from dataclasses import dataclass, fields


@dataclass(frozen=True)
class StrategyConfig:
    symbol: str = "SPY"
    trend_days: int = 200          # long-term average
    rsi_days: int = 2
    rsi_entry: float = 10.0        # buy when RSI is below this
    exit_days: int = 5             # sell when price closes above this average
    stop_pct: float = 0.03         # stop-loss distance
    risk_pct: float = 0.01         # share of the account to lose if stopped out
    max_position_pct: float = 0.95 # most of the account to put in one trade

    def __post_init__(self):
        if min(self.trend_days, self.rsi_days, self.exit_days) < 1:
            raise ValueError("TREND_DAYS, RSI_DAYS and EXIT_DAYS must be at least 1")
        if not 0 < self.rsi_entry < 100:
            raise ValueError("RSI_ENTRY must be between 0 and 100")
        if not 0 < self.stop_pct < 1:
            raise ValueError("STOP_PCT must be between 0 and 1")
        if not 0 < self.risk_pct < 1:
            raise ValueError("RISK_PCT must be between 0 and 1")
        if not 0 < self.max_position_pct <= 1:
            raise ValueError("MAX_POSITION_PCT must be above 0 and at most 1")

    @classmethod
    def from_env(cls):
        values = {}
        for f in fields(cls):
            raw = os.getenv(f.name.upper())
            if raw:
                values[f.name] = type(f.default)(raw)
        return cls(**values)


@dataclass(frozen=True)
class AlpacaConfig:
    api_key: str
    secret_key: str
    paper: bool

    @classmethod
    def from_env(cls):
        key = os.getenv("ALPACA_API_KEY")
        secret = os.getenv("ALPACA_SECRET_KEY")
        if not key or not secret:
            raise ValueError("Set ALPACA_API_KEY and ALPACA_SECRET_KEY (see .env.example)")
        paper_raw = (os.getenv("ALPACA_PAPER") or "true").lower()
        if paper_raw not in ("true", "false"):
            raise ValueError("ALPACA_PAPER must be true or false")
        paper = paper_raw == "true"
        if not paper and os.getenv("CONFIRM_LIVE_TRADING") != "yes":
            raise ValueError("To trade real money, also set CONFIRM_LIVE_TRADING=yes")
        return cls(key, secret, paper)
