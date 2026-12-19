"""Moat scorecard: 10 criteria graded 0-5, four pillars, 0-100. Spec: docs/specs/moat-scorecard-spec.md.

You grade; the app only adds up, caps Low-confidence grades at 3, and shows gate warnings.
Gates never change the score (Thomas's call). Proof is graded last, so the returns
evidence can't colour the mechanism grades (anti-halo).
"""
from __future__ import annotations

PILLARS = [("Mechanism", 35), ("Threats", 25), ("Trajectory", 15), ("Proof", 25)]

# key, pillar, weight, name, question, anchors (0 / 3 / 5)
CRITERIA = [
    ("M1", "Mechanism", 22, "Primary moat source",
     "Pick one source. Name the benefit (higher price or lower cost) and the barrier (why rivals can't copy it).",
     ("No source can be named.", "Barrier is clear and backed by at least one observable (retention, price premium, "
      "unit-cost gap).", "Barrier feeds on itself (network or shared scale) and nobody has dented it.")),
    ("M2", "Mechanism", 8, "Second independent source",
     "Would it survive if M1 disappeared? If not, grade 1 at most.",
     ("None, or M1 restated.", "A real second barrier with its own evidence.", "Two barriers that would each stand alone.")),
    ("M3", "Mechanism", 5, "Replication test",
     "Could a rational, well-funded rival win meaningful share at similar returns within 5-10 years?",
     ("A funded entrant would succeed within 3 years.", "Would take 10+ years and burn a lot of capital.",
      "Big players have tried and failed.")),
    ("T1", "Threats", 10, "Industry structure",
     "Rivalry, entry and exit history, buyer and supplier power, capacity discipline.",
     ("Price wars, excess capacity, powerful customers or suppliers.", "Rational pricing, stable leaders, limited buyer power.",
      "Few disciplined players; fragmented customers and suppliers.")),
    ("T2", "Threats", 10, "Disruption and substitution",
     "Technology, AI, new business models the incumbent can't copy without hurting itself.",
     ("A substitute or new model is already taking share.", "Plausible threats exist but none is winning.",
      "No visible substitute; the incumbent leads any shift.")),
    ("T3", "Threats", 5, "Fragility",
     "Regulation, litigation, key person, customer concentration.",
     ("One license, customer or person carries the business.", "Normal regulatory exposure; top customer under ~10%.",
      "Diversified; nothing political about its profits.")),
    ("J1", "Trajectory", 8, "Moat stewardship",
     "Reinvests in the barrier, shares scale gains with customers, no over-harvesting of price, sensible M&A, "
     "incentives tied to returns.",
     ("Harvesting the moat: cutting brand/R&D to hit EPS, price hikes without value, empire-building M&A.",
      "Reinvests at a steady rate; M&A inside the circle.", "Visibly widens the moat each year.")),
    ("J2", "Trajectory", 7, "Moat trend (3-5 years)",
     "Is the named mechanism getting stronger or weaker?",
     ("Clearly eroding.", "Stable.", "Clearly strengthening.")),
    ("P1", "Proof", 15, "Excess returns",
     "Full-cycle ROIC minus WACC: level, persistence, incremental ROIC. Use the returns panel.",
     ("ROIC below WACC on average.", "Spread of 3+ points in 8 of 10 years, including a downturn.",
      "Spread of 15+ points for 10+ years, incremental ROIC holding, cash conversion 80%+.")),
    ("P2", "Proof", 10, "Position stability",
     "Market share, gross and operating margin stability, demonstrated pricing power.",
     ("Share and margins swing with the cycle; price cuts to hold volume.",
      "Share moved 2 points or less over 5 years; margins held through a cost shock.",
      "Prices above inflation for years without losing volume.")),
]
KEYS = [c[0] for c in CRITERIA]
WEIGHT = {c[0]: c[2] for c in CRITERIA}
PILLAR_OF = {c[0]: c[1] for c in CRITERIA}
QUALITATIVE = [k for k in KEYS if PILLAR_OF[k] != "Proof"]

GRADE_SCALE = [
    (0, "Absent, or the evidence points the other way"),
    (1, "Weak or transient; copyable within ~3 years"),
    (2, "Real but modest or contestable; ~5-10 years"),
    (3, "Clear and evidenced; more likely than not to last 10+ years (narrow)"),
    (4, "Strong and hard to copy; very likely 10 years, plausibly 20 (wide)"),
    (5, "Exceptional and self-reinforcing; no credible attack path visible"),
]
SOURCES = ["Switching costs", "Network effects", "Intangibles (brand, patents, licenses)", "Cost advantage",
           "Efficient scale", "Cornered resource", "Process power"]
TRAPS = ("Is this just a great product, size, market share, good management or brand awareness? None of those "
         "is a moat on its own. Scale counts only if it's relative and usually paired with customer captivity.")
# Verified quotes (sources checked 2026-12-18); everything else in the app is paraphrase.
QUOTES = [
    ("The single most important decision in evaluating a business is pricing power.",
     "Warren Buffett, Financial Crisis Inquiry Commission interview, May 26, 2010"),
    ("determining the competitive advantage of any given company and, above all, the durability of that advantage",
     "Warren Buffett, Fortune, Nov 22, 1999"),
]
BANDS = [(85, "Wide, very high confidence"), (70, "Wide"), (50, "Narrow"), (30, "Marginal advantage, no reliable moat"),
         (10, "No moat"), (0, "Commoditized")]
CONF = ["High", "Medium", "Low"]


def blank() -> dict:
    return {"grades": {k: {"grade": None, "conf": "Medium", "evidence": "", "against": ""} for k in KEYS},
            "primary_source": "", "benefit": "", "barrier": "", "profile": {s: None for s in SOURCES},
            "runway": "", "emerging": False, "emerging_why": "", "proof_open": False, "verdict": ""}


def normalize(body: dict | None) -> dict:
    out = blank()
    body = body or {}
    for k, v in body.items():
        if k == "grades":
            for c, g in (v or {}).items():
                if c in out["grades"]:
                    out["grades"][c].update(g or {})
        elif k == "profile":
            out["profile"].update(v or {})
        elif k in out:
            out[k] = v
    return out


def effective(g: dict):
    """Grade used in the score: Low confidence caps at 3."""
    x = g.get("grade")
    if x is None:
        return None
    return min(x, 3) if g.get("conf") == "Low" else x


def qualitative_done(card: dict) -> bool:
    return all(card["grades"][k]["grade"] is not None for k in QUALITATIVE)


def score(card: dict) -> dict:
    gr = card["grades"]
    eff = {k: effective(gr[k]) for k in KEYS}
    graded = [k for k in KEYS if eff[k] is not None]
    total = sum(WEIGHT[k] * eff[k] / 5 for k in graded)
    pillars = {}
    for name, w in PILLARS:
        ks = [k for k in KEYS if PILLAR_OF[k] == name]
        got = sum(WEIGHT[k] * eff[k] / 5 for k in ks if eff[k] is not None)
        pillars[name] = (got, w, all(eff[k] is not None for k in ks))
    complete = len(graded) == len(KEYS)
    capped = [k for k in KEYS if gr[k].get("grade") is not None and eff[k] != gr[k]["grade"]]
    s = round(total, 1)
    out = {"score": s, "complete": complete, "pillars": pillars, "capped": capped,
           "band": band(s) if complete else "", "warnings": gates(card, s, eff) if complete else [],
           "contradictions": contradictions(eff)}
    return out


def band(s: float) -> str:
    return next(label for lo, label in BANDS if s >= lo)


def gates(card: dict, s: float, eff: dict) -> list[str]:
    """Warnings only (your score is never capped). Each says which of your grades triggered it, why
    it matters, and the most the research suggests a score should be with that grade."""
    w = []
    gr = card["grades"]
    name = {c[0]: c[3] for c in CRITERIA}

    def g(k):
        return f"{name[k]} ({k}) graded {eff[k]} of 5"

    def warn(level, text):
        if s > level:
            w.append(f"{text} With that, the research suggests a moat score of {level} or less; yours is "
                     f"{s:.0f}. A warning only: your score isn't capped.")
    if eff["P1"] is not None and eff["P1"] <= 1:
        lvl = 55 if card.get("emerging") and card.get("emerging_why", "").strip() else 40
        warn(lvl, f"No proof yet: {g('P1')}" + (" (you noted an emerging moat)." if lvl == 55 else
                                                 ", so the numbers don't show excess returns."))
    if eff["M1"] is not None and eff["M1"] <= 1:
        warn(35, f"No clear mechanism: {g('M1')}, so you couldn't name what keeps rivals out.")
    if eff["T2"] is not None and eff["T2"] <= 1:
        warn(35 if eff["T2"] == 0 else 50,
             f"Disruption risk: {g('T2')}, meaning a substitute or new business model "
             + ("is already taking share." if eff["T2"] == 0 else "is a real threat."))
    if eff["J2"] is not None and eff["J2"] <= 1:
        warn(75, f"Eroding moat: {g('J2')}, so the advantage is shrinking.")
    low = [k for k in ("P1", "M1", "T2") if gr[k].get("conf") == "Low"]
    if s >= 80 and not (eff["P1"] >= 4 and eff["M1"] >= 4 and eff["T2"] >= 3 and not low):
        w.append(f"Wide-moat check: 80+ usually needs {name['P1']} 4+ (10+ years of data), {name['M1']} 4+, "
                 f"{name['T2']} 3+, none at Low confidence. The research suggests 79 or less; a warning only.")
    if s >= 90 and not (eff["M2"] >= 3 and eff["M3"] >= 4):
        w.append(f"Exceptional check: 90+ also needs {name['M2']} 3+ and {name['M3']} 4+. "
                 "The research suggests 89 or less; a warning only.")
    return w


def contradictions(eff: dict) -> list[str]:
    out = []
    if eff["M1"] is not None and eff["P1"] is not None:
        if eff["M1"] >= 4 and eff["P1"] <= 1:
            out.append(f"M1 = {eff['M1']} but P1 = {eff['P1']}: returns don't confirm the barrier yet.")
        if eff["M1"] <= 1 and eff["P1"] >= 4:
            out.append(f"P1 = {eff['P1']} but M1 = {eff['M1']}: high returns with no named barrier. Cyclical peak, "
                       "or a mechanism you haven't named?")
    if eff["J2"] is not None and eff["P2"] is not None and eff["J2"] >= 4 and eff["P2"] <= 1:
        out.append(f"J2 = {eff['J2']} (strengthening) but P2 = {eff['P2']}: share and margins don't show it yet.")
    return out


def base_rate(scores: list[float]) -> str:
    """Across the watchlist: far more than ~15-20% at 70+ suggests grading is too generous."""
    if len(scores) < 5:
        return ""
    share = sum(s >= 70 for s in scores) / len(scores)
    if share > 0.3:
        return (f"{share:.0%} of your scored names are 70+ (wide). Roughly 15-20% of companies earn wide-moat "
                f"ratings, and about 28% earn above their cost of capital at all. Worth a second look at the grades.")
    return f"{share:.0%} of your {len(scores)} scored names are 70+ (wide)."
