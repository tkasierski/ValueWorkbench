"""Documents library: SEC filings and exhibits for a company, plus files you drop in.

Everything is local: files live in <data folder>/library/<CIK>/, text is extracted once
(PDF, HTML, TXT, MD, DOCX-free) and kept in SQLite so the Documents tab can search it.

SEC side:
  * the filing index (10-K, 10-Q, 8-K with item codes, DEF 14A, ...) comes from submissions
  * an 8-K's exhibits (99.1 press release, 99.2 deck/supplement) are listed from the filing's
    index.json, on demand
"""
from __future__ import annotations

import html
import json
import re
import shutil
import time
from pathlib import Path

from .config import data_dir

CATEGORIES = {
    "All filings": None,
    "Annual & quarterly (10-K, 10-Q)": ("10-K", "10-Q", "10-K/A", "10-Q/A", "20-F", "40-F"),
    "Earnings & updates (8-K 2.02 / 7.01 / 8.01)": ("8-K",),
    "Proxy (DEF 14A)": ("DEF 14A", "DEFA14A"),
    "Insider (3, 4, 5)": ("3", "4", "5", "3/A", "4/A", "5/A"),
    "Ownership (13D / 13G)": ("SC 13D", "SC 13G", "SC 13D/A", "SC 13G/A", "SCHEDULE 13D", "SCHEDULE 13D/A",
                              "SCHEDULE 13G", "SCHEDULE 13G/A"),
}
EARNINGS_ITEMS = ("2.02", "7.01", "8.01")
ITEM_NAMES = {"1.01": "Material agreement", "1.02": "Agreement terminated", "2.01": "Acquisition / disposition",
              "2.02": "Results of operations", "2.03": "New debt obligation", "2.05": "Exit costs",
              "2.06": "Impairment", "3.02": "Unregistered equity sale", "4.01": "Auditor change",
              "4.02": "Non-reliance (restatement)", "5.02": "Officer / director change", "5.03": "Bylaws / charter",
              "5.07": "Shareholder vote", "7.01": "Reg FD disclosure", "8.01": "Other events",
              "9.01": "Exhibits"}
TEXT_LIMIT = 2_000_000


def folder(cik: str) -> Path:
    p = data_dir() / "library" / cik
    p.mkdir(parents=True, exist_ok=True)
    return p


def filter_filings(filings: list[dict] | None, category: str, query: str = "") -> list[dict]:
    forms = CATEGORIES.get(category)
    out = []
    for f in filings or []:
        if forms is not None and f["form"] not in forms:
            continue
        if category.startswith("Earnings") and not any(i in (f.get("items") or "") for i in EARNINGS_ITEMS):
            continue
        if query:
            hay = " ".join([f["form"], f.get("desc", ""), describe_items(f.get("items", "")), f["filed"]]).lower()
            if query.lower() not in hay:
                continue
        out.append(f)
    return out


def describe_items(items: str) -> str:
    return ", ".join(f"{i} {ITEM_NAMES.get(i, '')}".strip() for i in (items or "").split(",") if i.strip() and i.strip() != "9.01")


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", raw)
    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = html.unescape(raw)
    raw = re.sub(r"[ \t\xa0]+", " ", raw)
    return re.sub(r"\n\s*\n+", "\n\n", raw).strip()


def extract_text(path: Path) -> str:
    suf = path.suffix.lower()
    try:
        if suf == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            parts = []
            for page in reader.pages:
                parts.append(page.extract_text() or "")
                if sum(map(len, parts)) > TEXT_LIMIT:
                    break
            return "\n".join(parts)[:TEXT_LIMIT]
        if suf in (".htm", ".html", ".xml"):
            return html_to_text(path.read_text(encoding="utf-8", errors="ignore"))[:TEXT_LIMIT]
        if suf in (".txt", ".md", ".csv"):
            return path.read_text(encoding="utf-8", errors="ignore")[:TEXT_LIMIT]
    except Exception:
        return ""
    return ""


def import_file(store, cik: str, src: Path, kind: str = "file", doc_date: str = "") -> int:
    """Copy a file into the company's library folder and index its text."""
    dest = folder(cik) / src.name
    n = 1
    while dest.exists():
        dest = folder(cik) / f"{src.stem} ({n}){src.suffix}"
        n += 1
    shutil.copy2(src, dest)
    return store.add_document(cik, str(dest), src.stem, kind, str(src), doc_date, extract_text(dest))


def snippet(text: str, query: str, width: int = 90) -> str:
    if not text or not query:
        return ""
    i = text.lower().find(query.lower())
    if i < 0:
        return ""
    a, b = max(0, i - width), min(len(text), i + len(query) + width)
    return ("…" if a else "") + text[a:b].replace("\n", " ") + ("…" if b < len(text) else "")


def exhibit_kind(name: str) -> str | None:
    """'rol-ex991.htm' -> 'Ex 99.1'; 'ex-10_1' -> 'Ex 10.1'; 'ex311' -> 'Ex 31.1'."""
    m = re.search(r"ex(?:hibit)?[-_]?(\d{1,4})(?:[-_.](\d{1,2}))?", name)
    if not m:
        return None
    a, b = m.group(1), m.group(2)
    if b is None and len(a) >= 3:
        a, b = a[:2], a[2:]
    return f"Ex {int(a)}" + (f".{int(b)}" if b else "")


class SecDocs:
    """Downloads from sec.gov with the SEC user agent and the same pacing as the facts client."""

    def __init__(self, user_agent: str, session=None):
        import requests
        self.ua = user_agent
        self.session = session or requests.Session()
        self._last = 0.0

    def _get(self, url: str) -> bytes:
        wait = 0.2 - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        r = self.session.get(url, headers={"User-Agent": self.ua, "Accept-Encoding": "gzip, deflate"}, timeout=30)
        self._last = time.monotonic()
        r.raise_for_status()
        return r.content

    def exhibits(self, filing: dict) -> list[dict]:
        """Documents inside one filing (index.json): name, type guess, url."""
        base = filing["url"].rsplit("/", 1)[0]
        cache = data_dir() / "cache" / "edgar" / f"idx-{filing['accn']}.json"
        if cache.exists():
            items = json.loads(cache.read_text(encoding="utf-8"))
        else:
            raw = json.loads(self._get(base + "/index.json"))
            items = [x["name"] for x in raw.get("directory", {}).get("item", [])]
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(items), encoding="utf-8")
        out = []
        for name in items:
            low = name.lower()
            if (not low.endswith((".htm", ".html", ".pdf", ".txt")) or "index" in low
                    or re.fullmatch(r"r\d+\.htm", low) or low == f"{filing['accn']}.txt"):
                continue
            kind = exhibit_kind(low) or ("Main document" if name == filing.get("doc") else "Document")
            out.append({"name": name, "kind": kind, "url": f"{base}/{name}"})
        out.sort(key=lambda x: (x["kind"] != "Main document", not x["kind"].startswith("Ex 99"), x["kind"]))
        return out

    def save(self, store, cik: str, url: str, title: str, kind: str, doc_date: str) -> int:
        """Download one SEC document into the library (once) and index its text."""
        if store.has_document_source(cik, url):
            return -1
        name = re.sub(r"[^\w.\-]+", "_", f"{doc_date}_{kind}_{url.rsplit('/', 1)[-1]}")
        dest = folder(cik) / name
        dest.write_bytes(self._get(url))
        return store.add_document(cik, str(dest), title, kind, url, doc_date, extract_text(dest))
