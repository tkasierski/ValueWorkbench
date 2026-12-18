"""Flatten a companyfacts payload into one tidy table of observations."""
from __future__ import annotations

import pandas as pd

COLUMNS = ["taxonomy", "tag", "unit", "start", "end", "days", "val", "form", "fy", "fp", "filed", "accn", "frame"]


def flatten(payload: dict) -> pd.DataFrame:
    rows = []
    for taxonomy, tags in (payload.get("facts") or {}).items():
        for tag, body in tags.items():
            for unit, obs in (body.get("units") or {}).items():
                for o in obs:
                    rows.append((
                        taxonomy, tag, unit, o.get("start"), o.get("end"), None, o.get("val"),
                        o.get("form"), o.get("fy"), o.get("fp"), o.get("filed"), o.get("accn"), o.get("frame"),
                    ))
    df = pd.DataFrame(rows, columns=COLUMNS)
    if df.empty:
        return df
    for col in ("start", "end", "filed"):
        df[col] = pd.to_datetime(df[col], errors="coerce")
    df["days"] = (df["end"] - df["start"]).dt.days  # NaN for balance-sheet instants
    df["val"] = pd.to_numeric(df["val"], errors="coerce")
    return df


def tag_labels(payload: dict) -> dict[str, str]:
    """Human labels SEC attaches to each tag, for showing alongside our line names."""
    out = {}
    for tags in (payload.get("facts") or {}).values():
        for tag, body in tags.items():
            out[tag] = body.get("label") or tag
    return out
