"""Rebuild the base-rate dataset from SEC XBRL "frames" (free, no key).

Method follows Mauboussin, Callahan & Majd, "The Base Rate Book" (Credit Suisse,
Sept 2016): annual company figures, growth measured as CAGRs over 1/3/5/10 years,
grouped by starting size. Their data was HOLT (top 1,000 global companies,
1950-2015). Ours is every SEC filer that tags its annual figures in us-gaap XBRL,
calendar-aligned fiscal years CY2009 onward (SEC's frames API).

Output: src/valueworkbench/data/base_rates.csv.gz with one row per company-year:
  cik, name, sic, year, revenue, op_income, net_income
The app computes every distribution from these rows, so any number it shows can
be traced back to the companies behind it.

Run:  python scripts/build_base_rates.py --user-agent "Your Name you@example.com" [--submissions-zip FILE]
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src" / "valueworkbench" / "data" / "base_rates.csv.gz"

# Total-revenue tags. A company can file several (e.g. Revenues and the ASC 606
# contract-revenue tag); we take the largest in a year, which is the total in
# nearly every case (components are smaller than the whole).
REVENUE_TAGS = [
    "Revenues",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
    "SalesRevenueNet",
    "SalesRevenueGoodsNet",
    "RevenuesNetOfInterestExpense",
]
OPINC_TAGS = ["OperatingIncomeLoss"]
# Net income, not EPS: SEC frames keep each year's per-share figure as last filed, so a stock split
# after that makes older EPS look several times too high. Totals have no such problem.
NETINC_TAGS = ["NetIncomeLoss", "ProfitLoss"]


class Sec:
    def __init__(self, ua: str, cache: Path):
        self.ua = ua
        self.cache = cache
        cache.mkdir(parents=True, exist_ok=True)
        self.last = 0.0
        self.lock = threading.Lock()
        self.local = threading.local()

    def get(self, url: str, key: str, keep: tuple[str, ...] | None = None):
        """GET with a file cache and SEC's limit (under 10 requests a second, across threads).
        keep: store only these top-level keys (submissions files are large)."""
        p = self.cache / key
        if p.exists():
            return json.loads(p.read_text())
        if not hasattr(self.local, "s"):
            self.local.s = requests.Session()
            self.local.s.headers["User-Agent"] = self.ua
        r = None
        for attempt in range(5):
            with self.lock:
                wait = 0.11 - (time.time() - self.last)
                if wait > 0:
                    time.sleep(wait)
                self.last = time.time()
            try:
                r = self.local.s.get(url, timeout=60)
            except requests.RequestException:
                time.sleep(2 ** attempt)
                continue
            if r.status_code == 404:
                p.write_text("null")
                return None
            if r.status_code == 200:
                d = r.json()
                if keep:
                    d = {k: d.get(k) for k in keep}
                p.write_text(json.dumps(d))
                return d
            time.sleep(2 ** attempt)
        raise RuntimeError(f"{url}: HTTP {r.status_code if r is not None else 'no response'}")


def frame(sec: Sec, tag: str, unit: str, year: int):
    url = f"https://data.sec.gov/api/xbrl/frames/us-gaap/{tag}/{unit}/CY{year}.json"
    d = sec.get(url, f"frame_{tag}_{unit.replace('/', '-')}_{year}.json")
    return d["data"] if d else []


SPIKE = 10.0       # a year 10x above or below BOTH neighbours is a tagging error, not a business
EDGE_SPIKE = 50.0  # at either end of a company's record, one neighbour only, so a stricter bar


def clean(rows: dict) -> list[tuple[int, int, str]]:
    """Drop revenue values that are obviously mis-tagged: a lone year far off both neighbours (wrong
    scale, a sub-line picked up as total, foreign currency tagged as USD). Real growth doesn't spike
    and then reverse. Returns what was removed, so the build log shows every drop."""
    by: dict[int, list[int]] = {}
    for (cik, year), r in rows.items():
        if r.get("revenue", 0) > 0:
            by.setdefault(cik, []).append(year)
    out = []
    for cik, years in by.items():
        years.sort()
        rev = {y: rows[(cik, y)]["revenue"] for y in years}
        for i, y in enumerate(years):
            nb = [rev[years[j]] for j in (i - 1, i + 1) if 0 <= j < len(years) and abs(years[j] - y) == 1]
            v = rev[y]
            if len(nb) == 2:
                hit = all(v > SPIKE * n for n in nb) or all(v * SPIKE < n for n in nb)
            elif len(nb) == 1:
                hit = v > EDGE_SPIKE * nb[0] or v * EDGE_SPIKE < nb[0]
            else:
                hit = False
            if hit:
                out.append((cik, y, f"{v / 1e6:,.1f}M vs neighbours {', '.join(f'{n / 1e6:,.1f}M' for n in nb)}"))
    for cik, y, _w in out:
        rows[(cik, y)].pop("revenue", None)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user-agent", required=True)
    ap.add_argument("--first", type=int, default=2009)
    ap.add_argument("--last", type=int, default=2025)
    ap.add_argument("--cache", default=str(ROOT / ".cache" / "base_rates"))
    ap.add_argument("--submissions-zip", help="SEC bulk submissions.zip (www.sec.gov/Archives/edgar/daily-index/"
                    "bulkdata/submissions.zip, ~1.6 GB). Much faster than one request per company for SIC codes.")
    a = ap.parse_args()
    sec = Sec(a.user_agent, Path(a.cache))

    rows: dict[tuple[int, int], dict] = {}
    names: dict[int, str] = {}

    def put(cik, year, field, val, how="max"):
        r = rows.setdefault((cik, year), {})
        if field not in r or (how == "max" and val > r[field]):
            r[field] = val

    for year in range(a.first, a.last + 1):
        for tag in REVENUE_TAGS:
            for d in frame(sec, tag, "USD", year):
                names[d["cik"]] = d["entityName"]
                put(d["cik"], year, "revenue", float(d["val"]))
        for tag in OPINC_TAGS:
            for d in frame(sec, tag, "USD", year):
                names[d["cik"]] = d["entityName"]
                put(d["cik"], year, "op_income", float(d["val"]), how="first")
        for tag in NETINC_TAGS:                     # first tag found wins (net income to the parent)
            for d in frame(sec, tag, "USD", year):
                put(d["cik"], year, "net_income", float(d["val"]), how="first")
        print(year, "rows so far", len(rows), flush=True)

    ciks = sorted({c for (c, _y), r in rows.items() if "revenue" in r})
    sic: dict[int, str] = {}
    def one(cik):
        return cik, sec.get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", f"sub_{cik}.json",
                            keep=("cik", "name", "sic", "sicDescription"))

    if a.submissions_zip:
        import zipfile
        z = zipfile.ZipFile(a.submissions_zip)
        have = set(z.namelist())
        for cik in ciks:
            fn = f"CIK{cik:010d}.json"
            if fn in have:
                d = json.loads(z.read(fn))
                sic[cik] = d.get("sic") or ""
                if d.get("name"):
                    names[cik] = d["name"]
        print("industry codes from bulk file:", len(sic), "of", len(ciks), flush=True)
    todo = [c for c in ciks if c not in sic]
    with ThreadPoolExecutor(8) as ex:       # latency-bound; the shared limiter keeps it under 10/s
        for i, (cik, d) in enumerate(ex.map(one, todo)):
            if d:
                sic[cik] = d.get("sic") or ""
                if d.get("name"):
                    names[cik] = d["name"]
            if i % 1000 == 0:
                print("industry codes", i, "of", len(todo), flush=True)

    removed = clean(rows)
    print("removed", len(removed), "revenue spikes (likely tagging errors):", flush=True)
    for cik, year, why in removed[:40]:
        print("  ", cik, names.get(cik, ""), year, why)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with gzip.open(OUT, "wt", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["cik", "name", "sic", "year", "revenue", "op_income", "net_income"])
        for (cik, year), r in sorted(rows.items()):
            if "revenue" not in r:
                continue
            w.writerow([cik, names.get(cik, ""), sic.get(cik, ""), year,
                        f"{r['revenue']:.0f}",
                        "" if "op_income" not in r else f"{r['op_income']:.0f}",
                        "" if "net_income" not in r else f"{r['net_income']:.0f}"])
            n += 1
    print("wrote", OUT, n, "company-years")


if __name__ == "__main__":
    main()
