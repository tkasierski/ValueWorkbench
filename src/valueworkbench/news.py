"""NEWS: headlines filtered by Where to Care. Rules and number extraction only (no AI).

Sources: Google News RSS (ticker + company name), Yahoo Finance news (via yfinance), an RSS/Atom
feed you save for the company's IR page, and the company's 8-Ks from SEC's filing index.

Pipeline per item:
  1. dedupe   same story from several outlets collapses to one, all sources listed
  2. tag      zone (P / V / OC / O-*) from keyword rules; link to your critical factors by their keywords
  3. size     only when the pattern is unambiguous (buyback $, restructuring charge $, cost savings $,
              price increase %, contract/order $). Anything else shows the figure found but stays unsized:
              a deal price is not acquired revenue, and a stock move is not an earnings impact.
  4. impact   the Critical Factors formula (factors.eps_impact), so the numbers match that tab

Bins: Material (>= threshold), Unsized on a critical factor (or an 8-K item that usually matters),
Below threshold / unlinked (collapsed). Your overrides win and are saved per item.
"""
from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus

from .analysis import factors as F
from .library import ITEM_NAMES

GOOGLE_RSS = "https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"

# 8-K items that usually matter: zone prior and what to size.
ITEM_PRIORS = {
    "1.01": ("V", "Material agreement: size the revenue (or cost) it adds per year."),
    "1.02": ("V", "Agreement terminated: size the revenue (or cost) it removes."),
    "2.01": ("V", "Acquisition / disposition: size acquired revenue x incremental margin, not the price."),
    "2.03": ("O-interest", "New debt: size the extra interest expense ($mm pre-tax, negative)."),
    "2.05": ("OC", "Exit / restructuring costs: size the charge (one-time) and the savings (recurring)."),
    "2.06": ("OC", "Impairment: usually non-cash and one-time. Mark not material unless it says something "
                   "about earning power."),
    "4.01": ("N", "Auditor change: not an EPS item, but read why."),
    "4.02": ("N", "Non-reliance on past financials (restatement): read it now."),
    "5.02": ("N", "Officer / director change: check whether it's the CEO or CFO."),
}

# Zone rules, checked in order; first hit wins. Patterns are matched on lowercased title + summary.
ZONE_RULES = [
    ("O-shares", r"\b(buy ?back|repurchase|share offering|secondary offering|stock offering|dilut)"),
    ("O-tax", r"\b(tax rate|tax law|tax reform|irs\b|tax credit)"),
    ("O-interest", r"\b(refinanc|notes due|senior notes|credit facility|interest expense|debt offering|bond)"),
    ("P", r"\b(price increase|price hike|raises? prices|pricing|price cut|cuts? prices|surcharge)"),
    ("OC", r"\b(layoff|job cuts|restructuring|cost[- ]cutting|cost savings|wage|labor cost|tariff|inflation|"
           r"plant closure|impairment|charge of|recall|lawsuit|settlement|fine[ds]?\b|penalt)"),
    ("V", r"\b(acquir|acquisition|merger|contract|order|award|customers?|demand|volume|launch|expan|"
          r"new market|market share|wins?\b|partnership|deal)"),
]
LINES = {"P": "Revenue (price)", "V": "Revenue (volume)", "OC": "Operating costs", "O-tax": "Tax rate",
         "O-shares": "Share count", "O-interest": "Interest / other income", "N": "None"}

NUM = r"\$\s?(\d[\d,]*(?:\.\d+)?)\s*(billion|million|bn|mm|m|b)\b"
STOCK_MOVE = re.compile(r"\b(shares?|stock|stocks)\b[^.]{0,40}\b(rose|fell|jump|slid|drop|surg|gain|los|climb|"
                        r"sink|plung|tumbl|rall|up|down)|\bprice target\b|\bmarket (cap|value)\b", re.I)


# ---------- fetching ----------
def _key(title: str, url: str = "") -> str:
    return hashlib.sha1((norm_title(title) or url).encode()).hexdigest()[:16]


def norm_title(title: str) -> str:
    t = re.sub(r"\s+[-|–]\s+[^-|–]{2,40}$", "", title or "")     # " - Reuters" suffix from Google News
    t = re.sub(r"[^a-z0-9 ]", " ", t.lower())
    return re.sub(r"\s+", " ", t).strip()


def _date(s) -> str:
    if not s:
        return ""
    if isinstance(s, (int, float)):
        return datetime.fromtimestamp(s, tz=timezone.utc).date().isoformat()
    try:
        return parsedate_to_datetime(s).date().isoformat()
    except (TypeError, ValueError):
        pass
    m = re.match(r"\d{4}-\d{2}-\d{2}", str(s))
    return m.group(0) if m else ""


def parse_feed(xml_text: str, source: str = "") -> list[dict]:
    """RSS 2.0 or Atom -> [{title, url, date, summary, sources}]."""
    out = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return out
    atom = "{http://www.w3.org/2005/Atom}"
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        src = (it.findtext("source") or "").strip() or source
        summ = re.sub(r"<[^>]+>", " ", it.findtext("description") or "")
        out.append({"title": title, "url": (it.findtext("link") or "").strip(), "date": _date(it.findtext("pubDate")),
                    "summary": re.sub(r"\s+", " ", summ).strip()[:600], "sources": [src] if src else []})
    for it in root.iter(atom + "entry"):
        link = it.find(atom + "link")
        out.append({"title": (it.findtext(atom + "title") or "").strip(),
                    "url": link.get("href", "") if link is not None else "",
                    "date": _date(it.findtext(atom + "updated") or it.findtext(atom + "published")),
                    "summary": re.sub(r"<[^>]+>", " ", it.findtext(atom + "summary") or "").strip()[:600],
                    "sources": [source] if source else []})
    return out


def parse_yahoo(raw: list) -> list[dict]:
    """yfinance Ticker.news, old ({title, link, publisher}) or new ({content: {...}}) shape."""
    out = []
    for n in raw or []:
        c = n.get("content", n)
        url = (c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get("url") or c.get("link", "")
        pub = (c.get("provider") or {}).get("displayName") or c.get("publisher", "") or "Yahoo Finance"
        out.append({"title": c.get("title", ""), "url": url or "", "summary": (c.get("summary") or "")[:600],
                    "date": _date(c.get("pubDate") or c.get("providerPublishTime")), "sources": [pub]})
    return out


def from_8ks(filings: list[dict] | None, since: str) -> list[dict]:
    out = []
    for f in filings or []:
        if f.get("form") not in ("8-K", "8-K/A") or f.get("filed", "") < since:
            continue
        items = [i.strip() for i in (f.get("items") or "").split(",") if i.strip() and i.strip() != "9.01"]
        what = ", ".join(f"{i} {ITEM_NAMES.get(i, '')}".strip() for i in items) or "8-K"
        out.append({"title": f"8-K: {what}", "url": f["url"], "date": f["filed"], "summary": "", "sources": ["SEC"],
                    "items": items, "kind": "8-K"})
    return out


class NewsClient:
    def __init__(self, session=None):
        import requests
        self.session = session or requests.Session()

    def google(self, query: str) -> list[dict]:
        r = self.session.get(GOOGLE_RSS.format(q=quote_plus(query)), timeout=20,
                             headers={"User-Agent": "Mozilla/5.0 ValueWorkbench"})
        r.raise_for_status()
        return parse_feed(r.text, "Google News")

    def feed(self, url: str) -> list[dict]:
        r = self.session.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0 ValueWorkbench"})
        r.raise_for_status()
        return parse_feed(r.text, "IR feed")

    @staticmethod
    def yahoo(ticker: str) -> list[dict]:
        import yfinance as yf
        return parse_yahoo(yf.Ticker(ticker).news)

    def fetch(self, ticker: str, name: str, feed_url: str = "", filings=None, days: int = 90) -> tuple[list[dict], list[str]]:
        """All sources; returns (items, errors). A failing source is reported, not fatal."""
        since = (date.today() - timedelta(days=days)).isoformat()
        items, errors = [], []
        short = re.sub(r"\b(inc|corp|corporation|co|ltd|plc|holdings|company|the)\b\.?", "", name or "", flags=re.I)
        short = re.sub(r"[^\w\s&-]", " ", short).strip()
        jobs = [("Google News", lambda: self.google(f'"{short}" OR {ticker} stock')),
                ("Yahoo Finance", lambda: self.yahoo(ticker))]
        if feed_url:
            jobs.append(("IR feed", lambda: self.feed(feed_url)))
        for label, job in jobs:
            try:
                items += job()
            except Exception as e:  # noqa: BLE001
                errors.append(f"{label} ({type(e).__name__})")
        items = [i for i in items if not i["date"] or i["date"] >= since]
        items += from_8ks(filings, (date.today() - timedelta(days=max(days, 365))).isoformat())
        return dedupe(items), errors


# ---------- pipeline ----------
def _tokens(t: str) -> set[str]:
    return {w for w in norm_title(t).split() if len(w) > 2 and w not in F.STOP}


def dedupe(items: list[dict], cutoff: float = 0.6) -> list[dict]:
    out: list[dict] = []
    for it in sorted(items, key=lambda x: x.get("date") or "", reverse=True):
        it = dict(it, sources=list(it.get("sources") or []), kind=it.get("kind", "news"))
        tok = _tokens(it["title"])
        hit = None
        for o in out if it["kind"] == "news" else []:     # 8-Ks are separate filings, never merged
            if o["kind"] != "news":
                continue
            ot = _tokens(o["title"])
            if tok and ot and len(tok & ot) / len(tok | ot) >= cutoff:
                hit = o
                break
        if hit:
            hit["sources"] += [s for s in it["sources"] if s not in hit["sources"]]
            hit.setdefault("urls", []).append(it["url"])
            if not hit.get("summary"):
                hit["summary"] = it.get("summary", "")
        else:
            it["key"] = _key(it["title"], it["url"]) if it["kind"] == "news" else _key(it["url"])
            out.append(it)
    return out


def zone_of(text: str) -> str:
    low = text.lower()
    for zone, pat in ZONE_RULES:
        if re.search(pat, low):
            return zone
    return "N"


def match_factor(text: str, factors: list[dict]) -> int | None:
    low = text.lower()
    best, best_n = None, 0
    for i, f in enumerate(factors):
        kws = [k.strip().lower() for k in (f.get("keywords") or "").split(",") if len(k.strip()) > 2]
        n = sum(1 for k in kws if re.search(r"\b" + re.escape(k), low))
        if n > best_n:
            best, best_n = i, n
    return best


def _mm(num: str, unit: str) -> float:
    v = float(num.replace(",", ""))
    return v * 1000 if unit.lower() in ("billion", "bn", "b") else v


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


def extract_size(title: str, summary: str = "") -> dict:
    """{'size', 'unit', 'zone', 'recurring', 'quote', 'candidate'}. Sized only for unambiguous patterns;
    otherwise 'candidate' holds the first figure found (shown, not used)."""
    res = {"size": None, "unit": "", "zone": None, "recurring": True, "quote": "", "candidate": ""}
    for s in _sentences(title) + _sentences(summary):
        low = s.lower()
        if STOCK_MOVE.search(s):
            continue
        m = re.search(NUM, s, re.I)
        pct = re.search(r"(\d+(?:\.\d+)?)\s?%", s)
        if m and re.search(r"buy ?back|repurchase", low):
            return dict(res, size=_mm(*m.groups()), unit="$mm buyback", zone="O-shares", quote=s)
        if m and re.search(r"cost savings|annual savings|run-rate savings|save \$", low):
            return dict(res, size=-_mm(*m.groups()), unit="$mm cost", zone="OC", quote=s)
        if m and re.search(r"restructuring|impairment|charge", low):
            return dict(res, size=_mm(*m.groups()), unit="$mm cost", zone="OC", recurring=False, quote=s)
        if pct and re.search(r"price increase|raise[sd]? prices|price hike|increase prices", low):
            return dict(res, size=float(pct.group(1)), unit="% price", zone="P", quote=s)
        if pct and re.search(r"price cut|cut prices|lower prices", low):
            return dict(res, size=-float(pct.group(1)), unit="% price", zone="P", quote=s)
        if m and re.search(r"\b(annual|per year|a year)\b", low) and re.search(r"contract|order|award|revenue", low):
            return dict(res, size=_mm(*m.groups()), unit="$mm revenue", zone="V", quote=s)
        if not res["candidate"] and (m or pct):
            res["candidate"] = (m.group(0) if m else pct.group(0))
            res["quote"] = s
    return res


def analyse(item: dict, factors: list[dict], crit: list[int], active: dict, revenue, segments=None) -> dict:
    """Auto tags + impact for one item, before his overrides."""
    text = f"{item['title']}. {item.get('summary', '')}"
    sz = extract_size(item["title"], item.get("summary", ""))
    prior = None
    for i in item.get("items") or []:
        if i in ITEM_PRIORS:
            prior = (i,) + ITEM_PRIORS[i]
            break
    zone = sz["zone"] or (prior[1] if prior else zone_of(text))
    fi = match_factor(text, factors)
    out = {"zone": zone, "line": LINES.get(zone, ""), "factor": fi, "critical": fi is not None and fi in crit,
           "size": sz["size"], "unit": sz["unit"], "recurring": sz["recurring"], "quote": sz["quote"],
           "candidate": sz["candidate"], "prior": prior[2] if prior else ""}
    return out


def impact(tags: dict, active: dict, revenue, segments=None) -> dict:
    f = {"zone": tags.get("zone", "N"), "size": tags.get("size"), "size_unit": tags.get("unit", ""),
         "recurring": tags.get("recurring", True), "segment": tags.get("segment", "")}
    return F.eps_impact(f, active, revenue, segments)


def merged(auto: dict, override: dict | None) -> dict:
    t = dict(auto)
    for k, v in (override or {}).items():
        if v is not None and v != "":
            t[k] = v
    if (override or {}).get("zone") and (override or {}).get("zone") != auto.get("zone"):
        t["line"] = LINES.get(t["zone"], "")
    return t


def bin_items(items: list[dict], factors, crit, active, revenue, segments=None, overrides=None) -> dict:
    """{'material': [...], 'unsized': [...], 'below': [...]}; each entry is item + tags + impact."""
    m = active.get("materiality", 0.05) or 0.05
    bins = {"material": [], "unsized": [], "below": []}
    for it in items:
        auto = analyse(it, factors, crit, active, revenue, segments)
        ov = (overrides or {}).get(it["key"], {})
        tags = merged(auto, ov)
        if "factor" in ov:
            tags["factor"] = ov["factor"]
            tags["critical"] = ov["factor"] is not None and ov["factor"] in crit
        imp = impact(tags, active, revenue, segments)
        row = dict(it, tags=tags, auto=auto, override=ov, impact=imp)
        verdict = ov.get("verdict")
        if verdict == "material":
            bins["material"].append(row)
        elif verdict == "not material":
            bins["below"].append(row)
        elif imp["pct"] is not None and abs(imp["pct"]) >= m:
            bins["material"].append(row)
        elif imp["pct"] is None and (tags["critical"] or auto["prior"]):
            bins["unsized"].append(row)
        else:
            bins["below"].append(row)
    bins["material"].sort(key=lambda r: -abs(r["impact"]["pct"] or 0))
    return bins
