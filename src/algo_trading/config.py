"""Settings from config.toml. Alpaca keys come from environment variables."""
import math
import os
import tomllib
from dataclasses import dataclass, fields
from datetime import date, time
from pathlib import Path
from typing import NamedTuple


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
class TrendConfig:
    """Own the symbol while it closes above its long-term average."""
    trend_days: int = 200
    max_position_pct: float = 0.98  # the rest stays in cash to allow for price gaps

    def __post_init__(self):
        if self.trend_days < 2:
            raise ValueError("trend_days must be at least 2")
        if not 0 < self.max_position_pct <= 1:
            raise ValueError("max_position_pct must be above 0 and at most 1")


@dataclass(frozen=True)
class BreakoutConfig:
    """Buy a close above the last entry_days' high; sell a close below the last exit_days' low."""
    entry_days: int = 50
    exit_days: int = 20
    trend_days: int = 0             # only buy above this average; 0 = no filter
    max_position_pct: float = 0.98  # the rest stays in cash to allow for price gaps

    def __post_init__(self):
        if min(self.entry_days, self.exit_days) < 1:
            raise ValueError("entry_days and exit_days must be at least 1")
        if self.trend_days < 0:
            raise ValueError("trend_days must be at least 0")
        if not 0 < self.max_position_pct <= 1:
            raise ValueError("max_position_pct must be above 0 and at most 1")


@dataclass(frozen=True)
class RotationConfig:
    """Each month, hold the `hold` symbols that rose the most over lookback_days."""
    symbols: tuple = ("SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "GLD")
    lookback_days: int = 126        # about 6 months of trading days
    hold: int = 2
    absolute: bool = True           # only hold symbols that rose; else keep that share in cash
    benchmark: str = "SPY"          # compare with buying and holding this; must be in symbols
    max_position_pct: float = 0.98  # share of the account invested when every slot is full

    def __post_init__(self):
        symbols = tuple(str(s).strip().upper() for s in self.symbols)
        if not symbols or not all(symbols) or len(set(symbols)) != len(symbols):
            raise ValueError("symbols must be a list of different, non-empty symbols")
        object.__setattr__(self, "symbols", symbols)
        object.__setattr__(self, "benchmark", self.benchmark.strip().upper())
        if self.benchmark not in symbols:
            raise ValueError("benchmark must be one of the symbols")
        if self.lookback_days < 1:
            raise ValueError("lookback_days must be at least 1")
        if not 1 <= self.hold <= len(symbols):
            raise ValueError("hold must be at least 1 and at most the number of symbols")
        if not 0 < self.max_position_pct <= 1:
            raise ValueError("max_position_pct must be above 0 and at most 1")


@dataclass(frozen=True)
class HourlyBreakoutConfig:
    """Hourly crypto breakout. Every rule uses hourly closes."""
    entry_hours: int = 72           # buy above the highest close of this many hours
    exit_hours: int = 72            # sell below the lowest close of this many hours
    trend_hours: int = 1000         # only buy above this average
    vol_hours: int = 24             # hours used to measure volatility
    stop_vols: float = 5.0          # stop distance, in typical hourly moves
    risk_pct: float = 0.01          # share of the account to lose if stopped out
    max_position_pct: float = 0.95  # most of the account to put in one trade

    def __post_init__(self):
        if min(self.entry_hours, self.exit_hours, self.trend_hours) < 1:
            raise ValueError("entry_hours, exit_hours and trend_hours must be at least 1")
        if self.vol_hours < 2:
            raise ValueError("vol_hours must be at least 2")
        if not (math.isfinite(self.stop_vols) and self.stop_vols > 0):
            raise ValueError("stop_vols must be above 0")
        if not 0 < self.risk_pct < 1:
            raise ValueError("risk_pct must be between 0 and 1")
        if not 0 < self.max_position_pct <= 1:
            raise ValueError("max_position_pct must be above 0 and at most 1")


def _clock(value: str, name: str) -> time:
    try:
        return time.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{name} must be a time like 09:45, not {value!r}") from None


@dataclass(frozen=True)
class VwapConfig:
    """Intraday VWAP mean reversion. Times are New York time, by minute-bar start."""
    start_time: str = "10:00"       # first bar that can trigger an entry
    last_entry: str = "15:30"       # last bar that can trigger an entry
    flatten_time: str = "15:55"     # close any trade at this minute
    band_sigma: float = 2.0         # enter beyond VWAP +/- this many sigmas
    stop_sigma: float = 3.0         # stop-loss at VWAP +/- this many sigmas
    confirm: bool = True            # require a reversal bar to enter
    allow_short: bool = True        # also fade moves above the upper band
    max_trades_per_day: int = 4
    risk_pct: float = 0.005         # share of the account to lose if stopped out
    max_position_pct: float = 0.95  # most of the account in one trade
    max_short_pct: float = 0.25     # most of the account in one short
    daily_loss_limit_pct: float = 0.01  # stop for the day after this loss; 0 = off
    feed: str = "iex"               # live data: "iex" (free) or "sip" (paid plan)

    def __post_init__(self):
        start, last, flat = (_clock(getattr(self, n), n)
                             for n in ("start_time", "last_entry", "flatten_time"))
        if not time(9, 30) <= start <= last < flat <= time(16, 0):
            raise ValueError("need 09:30 <= start_time <= last_entry < flatten_time <= 16:00")
        if not 0 < self.band_sigma < self.stop_sigma:
            raise ValueError("need 0 < band_sigma < stop_sigma")
        if self.max_trades_per_day < 1:
            raise ValueError("max_trades_per_day must be at least 1")
        if not 0 < self.risk_pct < 1:
            raise ValueError("risk_pct must be between 0 and 1")
        if not 0 < self.max_position_pct <= 1:
            raise ValueError("max_position_pct must be above 0 and at most 1")
        if not 0 < self.max_short_pct <= 1:
            raise ValueError("max_short_pct must be above 0 and at most 1")
        if not 0 <= self.daily_loss_limit_pct < 1:
            raise ValueError("daily_loss_limit_pct must be at least 0 and below 1")
        if self.feed not in ("iex", "sip"):
            raise ValueError('feed must be "iex" or "sip"')

    @property
    def times(self):
        """(start_time, last_entry, flatten_time) as datetime.time values."""
        return tuple(time.fromisoformat(t) for t in (self.start_time, self.last_entry,
                                                     self.flatten_time))


@dataclass(frozen=True)
class BacktestConfig:
    start: str = "2017-01-01"
    end: str = ""              # "" = newest price available
    cash: float = 100_000.0
    slippage_bps: float = 2.0  # cost per fill: 2 = 0.02%
    csv: str = ""              # daily prices for rsi and trend; "" = download from Alpaca
    minute_csv: str = ""       # minute prices for vwap; "" = download from Alpaca
    hour_csv: str = ""         # hourly prices for hourly-breakout; "" = download from Alpaca
    out: str = ""              # "" = don't save files
    test_start: str = ""       # compare: first day of the held-back test years
    test_years: float = 3.0    # compare: if test_start is "", hold back this many years

    def __post_init__(self):
        for name in ("start", "end", "test_start"):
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
        if self.test_start and date.fromisoformat(self.test_start) <= date.fromisoformat(self.start):
            raise ValueError("test_start must be after start")
        if not (math.isfinite(self.test_years) and self.test_years > 0):
            raise ValueError("test_years must be above 0")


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
        if key in ("start", "end", "test_start") and type(value) is date:  # TOML date without quotes
            value = value.isoformat()
        if want is str and type(value) is time:  # TOML time without quotes
            value = value.strftime("%H:%M")
        if want is tuple and type(value) is list:
            if not all(type(v) is str for v in value):
                raise ValueError(f"[{name}] {key} must be a list of text, like [\"SPY\"]")
            value = tuple(value)
        if type(value) is not want:
            raise ValueError(f"[{name}] {key} must be {want.__name__}, not {value!r}")
        values[key] = value
    return cls(**values)


class Settings(NamedTuple):
    strategy: StrategyConfig  # symbol and the rsi rules
    backtest: BacktestConfig
    vwap: VwapConfig
    trend: TrendConfig
    breakout: BreakoutConfig = BreakoutConfig()
    rotation: RotationConfig = RotationConfig()
    hourly_breakout: HourlyBreakoutConfig = HourlyBreakoutConfig()


def load_settings(path="config.toml") -> Settings:
    """Read the settings file. Settings left out keep their defaults."""
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"Settings file not found: {path} (use --config to choose one)")
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        unknown = sorted(set(raw) - {"strategy", "backtest", "vwap", "trend", "breakout",
                                     "rotation", "hourly_breakout"})
        if unknown:
            raise ValueError(f"Unknown section or setting: {', '.join(unknown)}")
        return Settings(_section(StrategyConfig, "strategy", raw.get("strategy", {})),
                        _section(BacktestConfig, "backtest", raw.get("backtest", {})),
                        _section(VwapConfig, "vwap", raw.get("vwap", {})),
                        _section(TrendConfig, "trend", raw.get("trend", {})),
                        _section(BreakoutConfig, "breakout", raw.get("breakout", {})),
                        _section(RotationConfig, "rotation", raw.get("rotation", {})),
                        _section(HourlyBreakoutConfig, "hourly_breakout",
                                 raw.get("hourly_breakout", {})))
    except ValueError as e:
        raise ValueError(f"{path}: {e}") from None


def load_config(path="config.toml"):
    """The [strategy] and [backtest] sections, for code that predates [vwap]."""
    s = load_settings(path)
    return s.strategy, s.backtest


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
