"""Replay the breakout rules over the paper-trading days and line them up with real fills.

`decisions` gives what the rules say for each finished day. `line_up` puts each buy or
sell the rules call for next to the paper account's fill on the same day, with the fill
cost against that day's open, which is the price the backtest assumes.
"""
from datetime import timedelta

import pandas as pd

from .breakout import channels
from .config import BreakoutConfig


def decisions(bars: pd.DataFrame, cfg: BreakoutConfig, start) -> pd.DataFrame:
    """One row per day from `start`: the levels and what the bot should have done.

    The bot starts with nothing held on `start`. An action decided on a day's close is
    traded at the next day's open, shown as `trade_date`.
    """
    levels = channels(bars, cfg)
    table = bars[["open", "close"]].join(levels)
    table = table[(table.index >= pd.Timestamp(start)) & table[["upper", "lower", "trend"]]
                  .notna().all(axis=1)]
    held, rows = False, []
    for day, r in table.iterrows():
        if held and r.close < r.lower:
            action, held = "sell", False
        elif not held and r.close > r.upper and r.close > r.trend:
            action, held = "buy", True
        else:
            action = "hold" if held else "wait"
        rows.append({"date": day, "close": r.close, "upper": r.upper, "lower": r.lower,
                     "trend": r.trend, "action": action, "trade_date": day + timedelta(days=1)})
    return pd.DataFrame(rows)


def line_up(days: pd.DataFrame, bars: pd.DataFrame, fills: pd.DataFrame) -> pd.DataFrame:
    """Match the rules' trades with fills (columns date, side, price, qty) by day and side.

    cost_bps is how much worse the fill was than that day's open: positive is worse.
    """
    wanted = days[days.action.isin(["buy", "sell"])]
    legs = pd.DataFrame({"date": wanted.trade_date.dt.normalize(), "side": wanted.action})
    legs["open"] = legs.date.map(bars["open"])
    got = fills.copy()
    if got.empty:
        got = pd.DataFrame(columns=["date", "side", "price", "qty"])
    got["date"] = pd.to_datetime(got.date).dt.normalize()
    table = legs.merge(got, on=["date", "side"], how="outer", indicator=True)
    table["result"] = table.pop("_merge").map(
        {"both": "matched", "left_only": "rules only", "right_only": "paper only"}).astype(str)
    # The newest trade may not have happened yet.
    pending = (table.result == "rules only") & table.open.isna()
    table.loc[pending, "result"] = "not yet due"
    sign = table.side.map({"buy": 1, "sell": -1})
    table["cost_bps"] = sign * (table.price / table.open - 1) * 10_000
    return table.sort_values("date").reset_index(drop=True)


def fills_from_orders(orders, prefix: str) -> pd.DataFrame:
    """The bot's own filled orders (not test orders), from Alpaca's order list."""
    rows = []
    for o in orders:
        oid = o.client_order_id or ""
        status = str(getattr(o.status, "value", o.status)).lower()
        if not oid.startswith(prefix) or "-test-" in oid or status not in (
                "filled", "partially_filled"):
            continue
        filled = pd.Timestamp(o.filled_at)
        filled = filled.tz_convert("UTC") if filled.tzinfo else filled
        rows.append({"date": filled.tz_localize(None) if filled.tzinfo else filled,
                     "side": str(getattr(o.side, "value", o.side)).lower(),
                     "price": float(o.filled_avg_price), "qty": float(o.filled_qty),
                     "order_id": oid})
    return pd.DataFrame(rows, columns=["date", "side", "price", "qty", "order_id"])


def format_replay(days: pd.DataFrame, table: pd.DataFrame) -> str:
    counts = days.action.value_counts()
    lines = [f"{len(days)} days replayed: " + ", ".join(
        f"{counts.get(a, 0)} {a}" for a in ("buy", "sell", "hold", "wait"))]
    lines.append("")
    if table.empty:
        lines.append("No trades called for and no fills.")
    else:
        show = table[["date", "side", "open", "price", "cost_bps", "result"]].copy()
        show["date"] = show.date.dt.date
        lines.append(show.to_string(index=False, float_format=lambda v: f"{v:,.2f}"))
        matched = table[table.result == "matched"]
        if len(matched):
            lines.append(f"\nAverage fill cost: {matched.cost_bps.mean():.1f} bps "
                         f"over {len(matched)} fills (the backtest assumes 25)")
        bad = table[table.result.isin(["rules only", "paper only"])]
        lines.append(f"Mismatches: {len(bad)}" + (" (check these days)" if len(bad) else ""))
    return "\n".join(lines)
