"""Settings from config.toml. Alpaca keys come from environment variables."""
import math
import os
import tomllib
from dataclasses import dataclass, fields
from datetime import date
from pathlib import Path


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
        if not self.symbol.strip():
            raise ValueError("symbol must not be empty")
        object.__setattr__(self, "symbol", self.symbol.strip().upper())
        if min(self.trend_days, self.rsi_days, self.exit_days) < 1:
            raise ValueError("trend_days, rsi_days and exit_days must be at least 1")
        if not 0 < self.rsi_entry < 100:
            raise ValueError("rsi_entry must be between 0 and 100")
        if not 0 < self.stop_pct < 1:
            raise ValueError("stop_pct must be between 0 and 1")
        if not 0 < self.risk_pct < 1:
            raise ValueError("risk_pct must be between 0 and 1")
        if not 0 < self.max_position_pct <= 1:
            raise ValueError("max_position_pct must be above 0 and at most 1")


@dataclass(frozen=True)
class BacktestConfig:
    start: str = "2017-01-01"
    end: str = ""              # "" = newest price available
    cash: float = 100_000.0
    slippage_bps: float = 2.0  # cost per fill: 2 = 0.02%
    csv: str = ""              # "" = download from Alpaca
    out: str = ""              # "" = don't save files

    def __post_init__(self):
        for name in ("start", "end"):
            value = getattr(self, name)
            if value or name == "start":
                try:
                    date.fromisoformat(value)
                except ValueError:
                    raise ValueError(f"{name} must be a date like 2017-01-31, not {value!r}") from None
        if self.end and date.fromisoformat(self.end) <= date.fromisoformat(self.start):
            raise ValueError("end must be after start")
        if not (math.isfinite(self.cash) and self.cash > 0):
            raise ValueError("cash must be above 0")
        if not 0 <= self.slippage_bps < 10_000:
            raise ValueError("slippage_bps must be at least 0 and below 10000")


def _section(cls, name, table):
    """Build one settings class, rejecting typos and wrong types."""
    if not isinstance(table, dict):
        raise ValueError(f"[{name}] must be a section")
    defaults = {f.name: f.default for f in fields(cls)}
    unknown = sorted(set(table) - set(defaults))
    if unknown:
        raise ValueError(f"Unknown setting in [{name}]: {', '.join(unknown)}")
    values = {}
    for key, value in table.items():
        want = type(defaults[key])
        if want is float and type(value) is int:
            value = float(value)
        if key in ("start", "end") and type(value) is date:  # TOML date without quotes
            value = value.isoformat()
        if type(value) is not want:
            raise ValueError(f"[{name}] {key} must be {want.__name__}, not {value!r}")
        values[key] = value
    return cls(**values)


def load_config(path="config.toml"):
    """Read the settings file. Settings left out keep their defaults."""
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"Settings file not found: {path} (use --config to choose one)")
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        unknown = sorted(set(raw) - {"strategy", "backtest"})
        if unknown:
            raise ValueError(f"Unknown section or setting: {', '.join(unknown)}")
        return (_section(StrategyConfig, "strategy", raw.get("strategy", {})),
                _section(BacktestConfig, "backtest", raw.get("backtest", {})))
    except ValueError as e:
        raise ValueError(f"{path}: {e}") from None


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
