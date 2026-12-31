"""INVERSION + PRE-MORTEM: "tell me where I'm going to die, so I'll never go there."

Pre-mortem: it's three years from now and the position lost 40%. You write the 3-5 stories of how it
happened, each with your own probability and severity, the critical factor or Where to Care line it runs
through, and the early warning sign you'd see first. A warning sign can become a kill criterion.

Inversion checklist: the usual ways a good-looking idea loses money. You mark each Clear / Watch / Problem.
The app shows its own numbers beside each item (read-only) and never answers it for you. Problems you
haven't ticked as addressed show as a warning next to the buy target: a warning, never a lock.

Outcome review: a dated snapshot of the pre-mortem, checklist and thesis, so later you can set it next to
what happened (price vs SPY since then, the status now) and write down which story, if any, came true.

Saved as its own analysis, "inversion":
  {"stories": [{"text", "category", "prob", "severity", "link", "sign"}],
   "checklist": {key: {"state": ""|"Clear"|"Watch"|"Problem", "note": str, "addressed": bool}},
   "snapshots": [{"at", "status", "price", "thesis", "variant", "stories", "checklist"}],   # appended only
   "reviews": {snapshot "at": {"happened": str, "came_true": str}}}
"""
from __future__ import annotations

PROMPT = "It's 3 years from now and this lost 40%. What happened?"
CATEGORIES = ["Business", "Management", "Balance sheet", "Overpaid", "Own error"]
SEVERITY_HINT = "e.g. -40% or Low / Med / High"
STATES = ["", "Clear", "Watch", "Problem"]
CHECKLIST = [
    ("moat", "Eroding moat", "Are returns, share or pricing power slipping? Would a well-funded rival hurt it?"),
    ("leverage", "Leverage", "Could debt, leases or refinancing force a bad decision in a bad year?"),
    ("perfection", "Price assumes perfection", "What does today's price already assume? Would 'good' be enough?"),
    ("concentration", "Customer / supplier concentration",
     "Could one customer, supplier, channel or contract take a big piece of earnings away?"),
    ("pay", "Pay for size over returns", "Is management paid to grow (revenue, EBITDA, adjusted EPS) rather "
                                          "than to earn returns on capital per share?"),
    ("accounting", "Accounting flags", "Anything off in accruals, revenue recognition, reserves, "
                                       "capitalised costs, auditor or restatements?"),
]
CHECK_KEYS = [k for k, _l, _p in CHECKLIST]
LABELS = {k: l for k, l, _p in CHECKLIST}
NONE_CAME_TRUE = "None of them"
UNLISTED = "Something I didn't list"


def blank_story() -> dict:
    return {"text": "", "category": "Business", "prob": None, "severity": "", "link": "", "sign": ""}


def blank_check() -> dict:
    return {"state": "", "note": "", "addressed": False}


def normalize(body: dict | None) -> dict:
    b = dict(body or {})
    stories = [dict(blank_story(), **s) for s in b.get("stories", []) if isinstance(s, dict)]
    chk = {k: dict(blank_check(), **((b.get("checklist") or {}).get(k) or {})) for k in CHECK_KEYS}
    return {"stories": stories, "checklist": chk,
            "snapshots": [dict(s) for s in b.get("snapshots", []) if isinstance(s, dict)],
            "reviews": {k: dict(v) for k, v in (b.get("reviews") or {}).items() if isinstance(v, dict)}}


def open_problems(body: dict | None) -> list[str]:
    """Checklist items you marked Problem and haven't ticked as addressed."""
    chk = (body or {}).get("checklist") or {}
    return [LABELS[k] for k in CHECK_KEYS
            if (chk.get(k) or {}).get("state") == "Problem" and not (chk.get(k) or {}).get("addressed")]


def prob_total(stories: list[dict]) -> float | None:
    ps = [s["prob"] for s in stories or [] if isinstance(s.get("prob"), (int, float))]
    return sum(ps) if ps else None


def snapshot(body: dict, thesis: str, variant: str, status: str, price: float | None, at: str) -> dict:
    b = normalize(body)
    return {"at": at, "status": status, "price": price, "thesis": thesis, "variant": variant,
            "stories": [dict(s) for s in b["stories"] if (s.get("text") or "").strip()],
            "checklist": {k: dict(v) for k, v in b["checklist"].items()}}


def link_options(factors_body: dict | None, wtc_lines: list[str] | None) -> list[str]:
    """Your saved critical factors and the Where to Care lines, for the 'runs through' dropdown."""
    out = []
    facs = [f for f in (factors_body or {}).get("factors", []) if (f.get("text") or "").strip()]
    # critical first (pinned or highest T), the rest after
    def t(f):
        v = [f.get(k) for k in ("E", "P", "I", "C")]
        return sum(x for x in v if isinstance(x, (int, float)))
    for f in sorted(facs, key=lambda f: (not f.get("pinned"), -t(f))):
        out.append("Factor: " + f["text"].strip()[:90])
    for line in wtc_lines or []:
        out.append("Where to Care: " + line)
    return out


def _num(v) -> float | None:
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", "").replace("$", "").strip())
    except ValueError:
        return None


def _f(v, kind):
    if v is None:
        return None
    return {"x": f"{v:.2f}x", "n": f"{v:.2f}", "%": f"{v * 100:.1f}%", "y": f"{v:.1f} yrs"}[kind]


def app_data(key: str, metrics: dict | None, ctx: dict | None) -> str:
    """What the app has on this item, as plain numbers. Data only: never a verdict."""
    m, c = metrics or {}, ctx or {}
    bits = []
    if key == "moat":
        mo = (c.get("moat") or {}).get("_result") or {}
        if mo.get("value_per_share") is not None:
            bits.append(f"Your moat score {mo['value_per_share']:.0f}/100" + (f" ({mo['band']})" if mo.get("band") else ""))
        if m.get("roic_ltm") is not None:
            bits.append(f"Owner-earnings ROIC LTM {_f(m['roic_ltm'], '%')}")
        if m.get("op_margin_ltm") is not None:
            bits.append(f"Op margin LTM {_f(m['op_margin_ltm'], '%')}")
    elif key == "leverage":
        if m.get("net_debt_ebitda") is not None:
            bits.append(f"Net debt / EBITDA LTM {_f(m['net_debt_ebitda'], 'x')}")
        if m.get("altman_z") is not None:
            bits.append(f"Altman Z {_f(m['altman_z'], 'n')}")
    elif key == "perfection":
        rd = (c.get("reverse_dcf") or {}).get("_result") or {}
        if rd.get("value") is not None:
            names = {"H": ("Price implies advantage period", "y"), "g2": ("Price implies stage-2 growth", "%"),
                     "m2": ("Price implies stage-2 NOPAT margin", "%"), "g_term": ("Price implies terminal growth", "%")}
            lab, kind = names.get(rd.get("target"), ("Reverse DCF implied value", "n"))
            bits.append(f"{lab} {_f(rd['value'], kind)}")
        if m.get("price_vs_buy") is not None:
            bits.append(f"Price / your buy target {_f(m['price_vs_buy'], 'x')}")
        if m.get("price_vs_target") is not None:
            bits.append(f"Price / your price target {_f(m['price_vs_target'], 'x')}")
    elif key == "concentration":
        bits.append("No app data: see the 10-K (Item 1A, revenue / major customer notes).")
    elif key == "pay":
        mg = c.get("management") or {}
        metric_note = ((mg.get("gov") or {}).get("metrics") or "").strip()
        if metric_note:
            bits.append(f"Your note on bonus / LTIP metrics: {metric_note[:140]}")
        neo = [(str(r.get("year") or ""), _num(r.get("total"))) for r in mg.get("neo") or []]
        neo = [(y, v) for y, v in neo if v is not None]
        if neo:
            yr = max(y for y, _v in neo)
            tot = sum(v for y, v in neo if y == yr)
            bits.append(f"Named execs' total pay {yr}: " + (f"${tot / 1e6:,.1f}M" if tot >= 1e5 else f"{tot:,.1f} (as typed)"))
        if not bits:
            bits.append("Nothing entered on the Management tab yet (proxy: pay metrics, NEO table).")
    elif key == "accounting":
        if m.get("beneish_m") is not None:
            bits.append(f"Beneish M {_f(m['beneish_m'], 'n')} (usual cutoff -1.78, strict -2.22)")
        if m.get("altman_z") is not None:
            bits.append(f"Altman Z {_f(m['altman_z'], 'n')}")
    return " · ".join(bits) if bits else "No app data yet."
