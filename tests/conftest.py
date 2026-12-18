"""Builds a synthetic SEC companyfacts payload from the template's ROL EDGAR_Raw rows.

The template's Power Query produced those rows from real SEC data, so if our
engine rebuilds the same numbers from an equivalent payload, the Python logic
matches the Excel logic. Extra "noise" facts check the selection rules
(restatements, tag priority, non-annual durations).
"""
from __future__ import annotations

import csv
from datetime import date, timedelta
from pathlib import Path

import pytest

from valueworkbench.edgar.taxonomy import by_key

FIXTURES = Path(__file__).parent / "fixtures"
ROL_CIK = "0000084839"


def _d(s: str) -> date:
    return date.fromisoformat(s)


def build_rol_payload() -> dict:
    keyed = by_key()
    gaap: dict[str, dict] = {}

    def add(tag, unit, val, end, form, filed, start=None, accn="0000084839-00-000000"):
        obs = {"end": end.isoformat(), "val": val, "form": form, "filed": filed.isoformat(), "accn": accn}
        if start is not None:
            obs["start"] = start.isoformat()
        gaap.setdefault(tag, {"label": tag, "units": {}})["units"].setdefault(unit, []).append(obs)

    rows = list(csv.DictReader(open(FIXTURES / "rol_edgar_raw.csv", encoding="utf-8")))
    q_end, q_filed = _d("2026-09-30"), _d("2026-10-29")
    for r in rows:
        item = keyed[r["LineItem"]]
        tag, unit, val, end = item.tags[0], item.unit, float(r["Value"]), _d(r["end"])
        instant = item.kind == "instant"
        if r["Period"] == "FY":
            start = None if instant else end - timedelta(days=364)
            add(tag, unit, val, end, "10-K", end + timedelta(days=55), start, accn=f"0000084839-{end.year % 100 + 1:02d}-000001")
        elif r["Period"] in ("YTD", "YTD_PY"):
            if r["LineItem"] == "DilutedShares":
                start = date(end.year, 7, 1)  # the template used the latest quarter for shares
            else:
                start = date(end.year, 1, 1)
            add(tag, unit, val, end, "10-Q", q_filed, start, accn="0000084839-26-000030")
        else:  # BAL / BAL_PY
            add(tag, unit, val, end, "10-Q", q_filed, None, accn="0000084839-26-000030")

    # Noise 1: an earlier, superseded revenue figure for FY2024 (older filing must lose).
    add("Revenues", "USD", 1.0, _d("2024-12-31"), "10-K", _d("2025-01-15"), _d("2024-01-01"))
    # Noise 2: a quarterly duration inside a 10-K must not count as annual.
    add("Revenues", "USD", 999.0, _d("2025-12-31"), "10-K", _d("2026-02-25"), _d("2025-10-01"))
    # Noise 3: nine-month diluted shares must lose to the quarter for LTM shares.
    add("WeightedAverageNumberOfDilutedSharesOutstanding", "shares", 1.0, q_end, "10-Q", q_filed, date(2026, 1, 1))
    # Noise 4: a lower-priority tag for a year the first tag lacks fills the gap; for a year
    # the first tag has, it must be ignored.
    add("SalesRevenueNet", "USD", 1_234_000_000.0, _d("2014-12-31"), "10-K", _d("2015-02-20"), _d("2014-01-01"))
    add("SalesRevenueNet", "USD", 5.0, _d("2025-12-31"), "10-K", _d("2026-02-25"), _d("2025-01-01"))

    return {"cik": 84839, "entityName": "ROLLINS, INC.", "facts": {"us-gaap": gaap}}


@pytest.fixture
def rol_payload() -> dict:
    return build_rol_payload()
