"""Companies whose SEC record starts over.

A holding-company reorganisation or a merger can move a listed company to a new CIK. The ticker follows at once,
but the 10-Ks and 10-Qs stay under the old CIK, so the new one looks empty (SYY: Sysco Corp became Sysco Holdings
Corp in December 2026) or starts a few years ago. The new registrant files an 8-K12B naming the company it takes
over from (Rule 12g-3); this module reads that and finds the old CIK.

Nothing is guessed: the old company has to be named in the 8-K12B, by CIK or by name, and has to have annual
reports of its own. Otherwise the answer is None.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import time
from datetime import date, timedelta

from .client import EdgarClient, EdgarError, RawFacts, normalize_cik

FORMS = ("8-K12B", "8-K12B/A", "8-K12G3", "8-K12G3/A")
ANNUAL = ("10-K", "20-F", "40-F")
JOINT = ("8-K", "8-A12B", "POSASR", "POS AM", "S-3ASR", "S-4", "S-4/A", "424B", "FWP", "10-Q", "10-K")
RETRY_DAYS = 7


def annual_ends(payload: dict) -> set[str]:
    """Period ends covered by annual reports in a companyfacts download."""
    out = set()
    for taxonomy in ("us-gaap", "ifrs-full"):
        for tag in ((payload.get("facts") or {}).get(taxonomy) or {}).values():
            for obs in (tag.get("units") or {}).values():
                out.update(o["end"] for o in obs if str(o.get("form") or "").split("/")[0] in ANNUAL and o.get("end"))
    return out


def is_short(payload: dict, years: int, today: date | None = None) -> bool:
    """True when the company's own annual reports don't reach back over the years shown."""
    ends = annual_ends(payload)
    return not ends or min(ends) > ((today or date.today()) - timedelta(days=365 * years)).isoformat()


def plain_name(name: str) -> str:
    """'SYSCO CORP' and 'Sysco Corporation' -> 'sysco'."""
    words = re.sub(r"[^a-z0-9 ]", " ", re.sub(r"[.'’]", "", re.sub(r"/.*", "", name.lower()))).split()
    drop = {"corp", "corporation", "inc", "incorporated", "co", "company", "ltd", "limited", "plc", "llc", "lp", "the",
            "sa", "nv", "ag"}
    return " ".join(w for w in words if w not in drop)


def read_notice(page: str) -> tuple[list[str], list[str]]:
    """(CIKs, names) the 8-K12B gives for the company that came before."""
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page)))
    ciks = [normalize_cik(m) for m in re.findall(r"\bCIK\)?\s*(?:No\.?|Number|#|code)?\s*[:.]?\s*(\d{5,10})\b", text, re.I)]
    names = []
    for m in re.finditer(r"successor\s+(?:issuer|registrant)\s+(?:to|of)\s+(.{3,90})", text, re.I):
        n = re.split(r"\s+(?:pursuant|under|for|and|as|within|by|in)\s|[(“\"”;]|,\s+(?!Inc|Ltd|L\.?P|LLC|Corp|N\.?V|S\.?A)",
                     m.group(1), maxsplit=1)[0]
        if plain_name(n) and n.strip() not in names:
            names.append(n.strip())
    for n in list(names):                          # a short name defined earlier: BlackRock Finance, Inc. ... (“Old BlackRock”)
        for m in re.finditer(r"((?:[A-Z][\w&.'’-]*,? )*[A-Z][\w&.'’-]*)(?: \(formerly (?:known as )?([^()]{3,80})\))?"
                             r",? an? [\w ]{3,40}\(\s*(?:the\s+)?[“\"]\s*" + re.escape(n) + r"\s*[”\"]", text):
            names += [x.strip() for x in m.groups() if x and plain_name(x) and x.strip() not in names]
    return list(dict.fromkeys(ciks)), names


def co_filers(client: EdgarClient, filing: dict) -> dict[str, str]:
    """{CIK: name} of everyone who signed one filing (from its SEC header)."""
    base = filing["index"].rsplit("/", 1)[0]
    page = client._get(f"{base}/{filing['accn']}-index-headers.html").decode("utf-8", "ignore")
    text = html.unescape(re.sub(r"<[^>]+>", "", page))
    return {normalize_cik(c): n.strip() for n, c in
            re.findall(r"COMPANY CONFORMED NAME:\s*(.+?)\s*\n\s*CENTRAL INDEX KEY:\s*(\d+)", text)}


def find(client: EdgarClient, cik: str) -> dict | None:
    """{"cik", "name", "filed", "url"} of the company this one took over from, or None. Cached."""
    cik = normalize_cik(cik)
    path = client.cache_dir / f"CIK{cik}.predecessor.json"
    if path.exists():
        hit = json.loads(path.read_text(encoding="utf-8"))
        if hit or time.time() - path.stat().st_mtime < RETRY_DAYS * 86400:
            return hit or None
    filings = client.filings(cik)
    notices = [f for f in filings if f["form"] in FORMS and f.get("doc")]
    if not notices:                                # busy filers (BLK) push it off SEC's first page
        filings = filings + client.older_filings(cik)
        notices = [f for f in filings if f["form"] in FORMS and f.get("doc")]
    out = _match(client, cik, filings, notices)
    path.write_text(json.dumps(out or {}), encoding="utf-8")
    return out


def _match(client, cik, filings, notices) -> dict | None:
    for notice in notices[:3]:                     # newest first
        ciks, names = read_notice(client._get(notice["url"]).decode("utf-8", "ignore"))
        since = (date.fromisoformat(notice["filed"]) - timedelta(days=730)).isoformat()

        def check(other):
            try:
                raw = client.company_facts(other)
            except EdgarError:
                return None
            ends = annual_ends(raw.payload)
            if not ends or max(ends) < since:
                return None
            return {"cik": other, "name": raw.payload.get("entityName", ""), "filed": notice["filed"],
                    "url": notice["url"]}
        for other in ciks:
            if other != cik and (hit := check(other)):
                return hit
        wanted = {plain_name(n) for n in names}
        if not wanted:
            continue
        seen = {cik}
        joint = [f for f in filings if f["form"].startswith(JOINT) and not f["form"].startswith("8-K12")]
        joint.sort(key=lambda f: abs((date.fromisoformat(f["filed"]) - date.fromisoformat(notice["filed"])).days))
        for f in [notice] + joint[:8]:
            for other, name in co_filers(client, f).items():
                if other not in seen and plain_name(name) in wanted and (hit := check(other)):
                    return hit
                seen.add(other)
    return None


def merged(new: RawFacts, old: RawFacts) -> RawFacts:
    """Both companies' facts as one download, under the new CIK. Where both report a period, the later filing
    wins, by the same rule as for any restatement."""
    facts: dict = {}
    for raw in (old, new):
        for taxonomy, tags in (raw.payload.get("facts") or {}).items():
            for tag, body in tags.items():
                t = facts.setdefault(taxonomy, {}).setdefault(tag, {k: v for k, v in body.items() if k != "units"}
                                                              | {"units": {}})
                for unit, obs in (body.get("units") or {}).items():
                    t["units"].setdefault(unit, []).extend(obs)
    sha = hashlib.sha256((new.sha256 + old.sha256).encode()).hexdigest()
    return RawFacts(new.cik, dict(new.payload, facts=facts), min(new.fetched_at, old.fetched_at), new.url, sha,
                    new.from_cache and old.from_cache)


def note(prev: dict, name: str, ltm_end) -> str:
    """What to tell you about the switch."""
    text = (f"{name} took over from {prev['name']} (CIK {prev['cik']}) on {prev['filed']} and got a new SEC record. "
            f"History before that comes from {prev['name']}'s filings.")
    if ltm_end is not None and ltm_end.date().isoformat() < prev["filed"]:
        text += (" No results since the switch have been filed yet. If a merger came with it, today's shares, debt and "
                 f"earnings are NOT in these numbers, so market cap, EV and multiples are off. Read the 8-K: {prev['url']}")
    return text
