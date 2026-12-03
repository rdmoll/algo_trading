import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
import download_data as dl


def ts(day, hour="09:30"):
    return int(pd.Timestamp(f"{day} {hour}", tz="America/New_York").timestamp())


def payload(days, closes, adj):
    return {"chart": {"error": None, "result": [{
        "meta": {"exchangeTimezoneName": "America/New_York", "dataGranularity": "1d",
                 "currentTradingPeriod": {"regular": {"start": ts("2024-01-04"),
                                                      "end": ts("2024-01-04", "16:00")}}},
        "timestamp": [ts(d) for d in days],
        "indicators": {"quote": [{k: closes for k in dl.COLUMNS}], "adjclose": [{"adjclose": adj}]}}]}}


DAYS = ["2024-01-02", "2024-01-03", "2024-01-04"]


def test_adjusts_prices_and_drops_unfinished_day():
    p = payload(DAYS, [100., 102., 104.], [50., 102., 104.])
    df = dl.parse(p, ts("2024-01-04", "12:00"))
    assert list(df.open) == [50, 102] and list(df.volume) == [100, 102]
    assert len(dl.parse(p, ts("2024-01-04", "17:00"))) == 3


def test_skips_blank_and_repeated_days():
    p = payload(DAYS + ["2024-01-04"], [100., None, 104., 105.], [100., None, 104., 105.])
    df = dl.parse(p, ts("2024-01-04", "17:00"))
    assert list(df.close) == [100, 104]


def test_yahoo_error():
    with pytest.raises(ValueError, match="bad"):
        dl.parse({"chart": {"error": {"description": "bad"}, "result": None}}, 0)


def test_file_name():
    assert dl.output_path("BRK.B") == dl.ROOT / "data" / "brk.b.csv"
    with pytest.raises(ValueError):
        dl.output_path("../X")
