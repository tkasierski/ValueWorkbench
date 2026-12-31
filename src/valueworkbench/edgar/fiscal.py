"""Fiscal-year ends: which year a date belongs to, and spotting one year filed under two dates.

Companies on a 52/53-week calendar end the year on, say, the Saturday nearest a date, so:
  * a "December" year can end on Jan 1-7 (JNJ's fiscal 2021 ended 2022-01-02). Labelled by calendar
    year it would share a label with the year ending 2022-12-31 and overwrite it.
  * a later 10-K sometimes dates an old year a day or so differently (Blue Bird's fiscal 2022 is
    2022-10-01 in two 10-Ks and 2022-09-30 in the next). That is one year, not two.
"""
from __future__ import annotations

import pandas as pd

SAME_YEAR_DAYS = 7      # two year ends this close are the same fiscal year


def fiscal_year(end) -> int:
    """The calendar year the fiscal year ended in; an end on Jan 1-7 belongs to the year before."""
    end = pd.Timestamp(end)
    return end.year - 1 if end.month == 1 and end.day <= 7 else end.year


def fiscal_years(ends) -> dict:
    """{end: fiscal year}, never the same year twice. When a company changes its year end two annual
    periods can finish in one calendar year (Jan-2022, then Dec-2022); the older ones move back one."""
    out: dict = {}
    after = None
    for e in sorted(set(ends), reverse=True):
        y = fiscal_year(e)
        out[e] = y if after is None else min(y, after - 1)
        after = out[e]
    return out


def same_year(weights: dict, fixed=()) -> dict:
    """{stray end: the end to use instead} for ends within a week of a better-supported one.

    weights: {end: how much is filed under it}; `fixed` ends always stand. Ties go to the later date."""
    keep = list(fixed)
    out = {}
    for e in sorted((e for e in weights if e not in keep), key=lambda e: (weights[e], e), reverse=True):
        near = [k for k in keep if abs((pd.Timestamp(k) - pd.Timestamp(e)).days) <= SAME_YEAR_DAYS]
        if near:
            out[e] = min(near, key=lambda k: abs((pd.Timestamp(k) - pd.Timestamp(e)).days))
        else:
            keep.append(e)
    return out
