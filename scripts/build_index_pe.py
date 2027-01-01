"""Rebuild the shipped index P/E history (S&P 500 and Russell 2000) from SEC filings. The app keeps itself current
after this (index_data.py); run it only to rebuild the past.

Holdings: iShares IWM and IVV. Form N-PORT each quarter from September 2019, and IWM's June and December Form N-Q
before that (holdings by name, no CUSIP). Quarters with no holdings list use the nearest one. Earnings: SEC's
companyfacts.zip, each figure as first reported, so later restatements and splits don't leak into the past.

Output: src/valueworkbench/data/index_pe.csv.gz      one row per fund and quarter
        src/valueworkbench/data/index_isins.csv.gz   ISIN -> SEC company number for recent holdings

Run:  python scripts/build_index_pe.py --user-agent "Your Name you@example.com" --companyfacts-zip companyfacts.zip
      (https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip, 1.4 GB)
"""
from __future__ import annotations

import argparse
import csv
import gzip
import html
import io
import json
import pickle
import re
import sys
import zipfile
from datetime import date
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from valueworkbench import index_data as D  # noqa: E402
from valueworkbench.analysis import index_pe as X  # noqa: E402
from valueworkbench.edgar.client import EdgarClient  # noqa: E402

DATA = ROOT / "src" / "valueworkbench" / "data"
FIRST = "2016-09-30"
TAGS = X.NI_TAGS + X.SHARE_TAGS
LOOKUP = "https://www.sec.gov/Archives/edgar/cik-lookup-data.txt"
NQ_URL = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={series}&type=N-Q&dateb=&owner=include"
          "&count=40&output=atom")


def _facts(job):
    path, names = job
    z, out = zipfile.ZipFile(path), {}
    for n in names:
        raw = z.read(n)
        if b"us-gaap" not in raw:
            continue
        d = json.loads(raw)
        gaap, keep = d.get("facts", {}).get("us-gaap", {}), {}
        for t in TAGS:
            first = {}
            for unit, rows in gaap.get(t, {}).get("units", {}).items():
                for r in rows if unit in ("USD", "shares") else ():
                    k = (r.get("start"), r["end"])
                    if k[0] and k[1] >= "2014-06" and (k not in first or r["filed"] < first[k][1]):
                        first[k] = (r["val"], r["filed"])
            if first:
                keep[t] = {k: v for k, (v, _f) in first.items()}
        if keep:
            out[int(n[3:13])] = (d.get("entityName") or "", keep)
    return out


def parse_nq(text: str) -> tuple[str, list[dict]]:
    """IWM's common stocks from an iShares Trust N-Q (one document covers many funds)."""
    end = re.search(r"(June|December)(?:&nbsp;|\s)+(\d+),(?:&nbsp;|\s)+(\d{4})", text[text.find("Date of reporting period"):])
    when = f"{end.group(3)}-{'06' if end.group(1) == 'June' else '12'}-{end.group(2)}"
    plain = lambda s: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).replace("\xa0", " ").strip()
    marks = [(m.start(), plain(m.group(1))) for m in
             re.finditer(r"iShares(?:<[^>]+>|&reg;|&#0?174;|&nbsp;|\s)*([^<]{3,60}?ETF)", text, re.I)]
    out = []
    for i, (pos, title) in enumerate(marks):
        if title.upper() != "RUSSELL 2000 ETF":
            continue
        for tr in re.findall(r"<TR.*?</TR>", text[pos:marks[i + 1][0] if i + 1 < len(marks) else len(text)], re.S | re.I):
            tr = re.sub(r"<SUP.*?</SUP>", "", tr, flags=re.S | re.I)
            c = [x for x in (plain(td) for td in re.findall(r"<TD.*?</TD>", tr, re.S | re.I)) if x and x != "$"]
            if len(c) == 3 and all(re.fullmatch(r"[\d,]+", x) for x in c[1:]):
                sh, v = (float(x.replace(",", "")) for x in c[1:])
                if v and not re.match(r"[\d.,]+%?$", c[0]) and "BlackRock Cash Funds" not in c[0]:
                    out.append({"name": c[0], "title": "", "cusip": "", "shares": sh, "value": v})
    return when, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user-agent", required=True)
    ap.add_argument("--companyfacts-zip", required=True)
    ap.add_argument("--work", default="build_index_pe_cache")
    a = ap.parse_args()
    work = Path(a.work)
    client = EdgarClient(a.user_agent, cache_dir=work)

    def get(url, key):
        p = work / key
        if not p.exists():
            p.write_bytes(client._get(url))
        return p.read_bytes()

    cache = work / "facts.pkl"
    if cache.exists():
        facts = pickle.loads(cache.read_bytes())
    else:
        names = [n for n in zipfile.ZipFile(a.companyfacts_zip).namelist() if n.startswith("CIK")]
        facts = {}
        with Pool() as pool:
            for part in pool.imap_unordered(_facts, [(a.companyfacts_zip, names[i::64]) for i in range(64)]):
                facts.update(part)
        cache.write_bytes(pickle.dumps(facts))
    pairs = [(n, c) for c, (n, _f) in facts.items()] + [(v["name"], v["cik"]) for v in client.ticker_map().values()]
    for line in get(LOOKUP, "cik-lookup.txt").decode("latin-1").splitlines():
        p = line.rsplit(":", 2)
        if len(p) == 3 and p[1].isdigit() and int(p[1]) in facts:
            pairs.append((p[0], int(p[1])))
    names = X.NameIndex(pairs)
    earnings = {c: f for c, (_n, f) in facts.items()}

    rows, isins = [], set()
    for fund, meta in D.FUNDS.items():
        held = {}
        feed = client._get(D.FILINGS_URL.format(series=meta["series"]).replace("count=10", "count=100")).decode()
        for url in dict.fromkeys(re.findall(r"<filing-href>([^<]*)</filing-href>", feed)):
            base = url.rsplit("/", 1)[0]
            d, h = D.parse_nport(get(base + "/primary_doc.xml", base.rsplit("/", 1)[1] + ".xml"))
            held.setdefault(d, h)
        if fund == "r2k":
            feed = client._get(NQ_URL.format(series=meta["series"])).decode()
            for filed, url in re.findall(r"<filing-date>([\d-]+)</filing-date>\s*<filing-href>([^<]*)</filing-href>", feed):
                if filed < "2016-08":
                    continue
                base = url.rsplit("/", 1)[0]
                doc = re.search(r"d\d+dnq\.htm", client._get(base + "/").decode()).group(0)
                d, h = parse_nq(get(f"{base}/{doc}", base.rsplit("/", 1)[1] + ".htm").decode("latin-1"))
                print(f"  N-Q {d}: {len(h)} stocks, ${sum(x['value'] for x in h) / 1e9:.1f}bn", flush=True)
                held.setdefault(d, h)
        q, end = date.fromisoformat(FIRST if fund == "r2k" else min(held)), date.fromisoformat(max(held))
        while q <= end:
            quarter = q.isoformat()
            priced = min(held, key=lambda d: (abs((date.fromisoformat(d) - q).days), d))
            h = D.assign_ciks([dict(x) for x in held[priced]], {}, names, earnings, quarter)
            s = X.aggregate(h, earnings, quarter)
            rows.append(dict(s, fund=fund, priced=priced))
            if q.year >= end.year - 1:
                isins |= {(x["isin"], x["cik"]) for x in h if x["cik"] and len(x["isin"]) == 12}
            f = lambda v: f"{v:9.2f}"
            print(fund, quarter, priced, "all", f(s["pe_all"]), "profitable", f(s["pe_profit"]),
                  f"losers {s['loss_weight']:.1%} coverage {s['coverage']:.1%} n {s['companies']}", flush=True)
            q = X.add_months(q, 3)
    write(DATA / "index_pe.csv.gz", D.FIELDS, [[r[k] if not isinstance(r[k], float) else f"{r[k]:.6g}" for k in D.FIELDS] for r in rows])
    write(DATA / "index_isins.csv.gz", ("isin", "cik"), sorted(isins))


def write(path: Path, header, rows):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)
    path.write_bytes(gzip.compress(buf.getvalue().encode(), mtime=0))
    print(f"{path.name}: {len(rows)} rows, {path.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()
