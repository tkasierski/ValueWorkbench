"""LLM prompt for reading an earnings-call transcript against your Where to Care thresholds.

The app never calls an LLM. This builds plain text you copy into a chat window in your
browser, then paste the transcript under it. Every threshold comes from the Where to Care
tab (same numbers, same formulas), and Critical Factors come from your own list. The prompt
asks for evidence against those thresholds, quoted and with the arithmetic shown, and nothing
else: no verdicts, no views on the stock. You judge.

Pure function, no Qt, deterministic: same inputs give the same text.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import factors as F
from .where_to_care import EPS_MODES

PLACEHOLDER = "[Paste transcript below]"


@dataclass
class PromptOptions:
    period: str = "the latest quarter"      # e.g. "Q3 FY2026 earnings call"
    include_factors: bool = True            # Critical Factors (top 3 by T + pinned)
    include_other_factors: bool = False     # the rest of your factor list
    include_unthresholded: bool = True      # items with no numeric threshold (zone N, unsized lines)


def _m(x) -> str:
    """$ in millions, or $bn above 10bn."""
    if x is None:
        return "n/a"
    if abs(x) >= 1e10:
        return f"${x / 1e9:,.2f}bn"
    return f"${x / 1e6:,.1f}M"


def _pct(x, d: int = 1) -> str:
    return "n/a" if x is None else f"{x * 100:.{d}f}%"


def _threshold_text(row: dict, active: dict) -> str | None:
    """Plain-English breach rule for one Where to Care row, or None if it can't be sized."""
    thr, pct, line = row.get("threshold"), row.get("pct"), row["line"]
    if thr is None:
        return None
    of = f" ({_pct(pct)} {row.get('pct_of', '')})" if pct is not None else ""
    margin = active.get("margin")
    if line == "Revenue: pricing":
        return (f"price / mix change worth >= {_m(thr)} of annual revenue; "
                f"i.e. a sustained price change of >= {_pct(pct, 2)} falls straight to pre-tax profit")
    if line == "Revenue: volume":
        return (f"volume / organic growth change worth >= {_m(thr)} of annual revenue{of}, "
                f"at a {_pct(margin)} incremental margin; i.e. organic growth >= {_pct(pct, 2).replace('%', '')} "
                f"pts above or below what the base assumes")
    if line == "Operating costs":
        return f"annual cost change (up or down) of >= {_m(thr)} pre-tax{of}"
    if line == "Interest / other income":
        return f"annual change in interest expense or other income of >= {_m(thr)} pre-tax"
    if line == "Tax rate":
        return f"effective tax rate change of >= {thr * 100:.2f} percentage points"
    if line == "Share count":
        price = active.get("price")
        extra = f", about {_m(thr * price)} of buybacks at ${price:,.2f}" if price else ""
        return f"diluted share count change of >= {thr / 1e6:,.1f}M shares{of}{extra}"
    if line.startswith("Segment: "):
        name = line[len("Segment: "):]
        return f"{name} revenue change of >= {_m(thr)}{of} (volume, at the incremental margin)"
    return f">= {_m(thr) if row.get('unit') == '$' else thr}{of}"


def _baseline(company: str, ticker: str, result, inputs) -> list[str]:
    a, g = result.active, result.guides
    eps, m = a.get("eps"), a.get("materiality") or 0.05
    mode = EPS_MODES.get(getattr(inputs, "eps_mode", ""), "")
    out = [f"- EPS base: ${eps:,.2f} ({mode})" if eps else "- EPS base: n/a"]
    if eps:
        out.append(f"- Materiality: {m:.0%} of EPS = ${eps * m:,.3f} per share. A full-year EPS outlook outside "
                   f"${eps * (1 - m):,.2f} - ${eps * (1 + m):,.2f} is a breach in itself.")
    if a.get("post") and a.get("pre"):
        out.append(f"- That is {_m(a['post'])} of net income, {_m(a['pre'])} pre-tax at a {_pct(a.get('tax'))} "
                   f"tax rate.")
    if g.get("revenue"):
        out.append(f"- Revenue ({g.get('ltm') or 'LTM'}): {_m(g['revenue'])}; operating costs {_m(g.get('opex'))}"
                   f"; average EBIT margin {_pct(g.get('avg_margin'))}.")
    if a.get("shares"):
        out.append(f"- Diluted shares: {a['shares'] / 1e6:,.1f}M" +
                   (f"; share price ${a['price']:,.2f}" if a.get("price") else ""))
    if a.get("margin") is not None:
        how = "average EBIT margin" if getattr(inputs, "use_avg_margin", False) else "incremental margin"
        out.append(f"- Margin used for volume: {_pct(a['margin'])} ({how}).")
    note = (getattr(inputs, "note", "") or "").strip()
    if note:
        out.append(f"- My note on these inputs: {note}")
    return out


def build_prompt(company: str, ticker: str, result, inputs=None, factors: list[dict] | None = None,
                 options: PromptOptions | None = None, segments: dict | None = None) -> str:
    """The prompt text. `result` is a where_to_care.WtcResult, `inputs` its WtcInputs,
    `factors` the Critical Factors tab's rows, `segments` {name: revenue} for factor sizing."""
    o = options or PromptOptions()
    a = result.active
    m = a.get("materiality") or 0.05
    name = f"{company} ({ticker})" if ticker and company else (company or ticker or "the company")
    L: list[str] = []
    add = L.append

    add(f"ROLE: You are a careful research assistant reading an earnings call transcript for {name}, "
        f"{o.period}. You report evidence. You do not give opinions on the stock, valuation or what I "
        f"should do.")
    add("")
    add(f"TASK: Check the transcript against my materiality framework. Something matters to me only if it "
        f"could move annual EPS by {m:.0%} or more. Below are the lines that could do that and the exact size "
        f"of change on each line that would. For each item, find what the transcript says, size it, and "
        f"compare it with the threshold. Then list anything material that is not on my list.")
    add("")
    add("BASELINE (my numbers, annual)")
    L.extend(_baseline(company, ticker, result, inputs))
    add("")

    add(f"ITEMS AND BREACH THRESHOLDS (each one alone moves annual EPS by {m:.0%})")
    n = 0
    no_thr = []
    for row in result.rows:
        txt = _threshold_text(row, a)
        if txt is None:
            no_thr.append(f"{row['line']} [{row['zone']}]")
            continue
        n += 1
        add(f"W{n}. {row['line']} [zone {row['zone']}]: breach = {txt}.")
        if row.get("formula"):
            add(f"     How it was computed: {row['formula']}")

    if o.include_factors or o.include_other_factors:
        facs = factors or []
        crit = set(F.critical(facs))
        chosen = [(i, f) for i, f in enumerate(facs) if (f.get("text") or "").strip()
                  and ((i in crit and o.include_factors) or (i not in crit and o.include_other_factors))]
        if chosen:
            add("")
            add("MY FACTORS (my own list; C = critical: top 3 by score, or pinned)")
            k = 0
            for i, f in chosen:
                zone = f.get("zone") or "N"
                sized = F.eps_impact(f, a, result.guides.get("revenue"), segments)
                if zone == "N" and not o.include_unthresholded:
                    continue
                k += 1
                tag = "C" if i in crit else "-"
                head = f"F{k} [{tag}]. {f['text'].strip()} [zone {zone}: {F.ZONES.get(zone, zone)}"
                head += f", segment {f['segment']}" if f.get("segment") else ""
                head += "]"
                add(head)
                if zone == "N":
                    add("     No numeric threshold: report what is said; use Watch if it is discussed.")
                else:
                    add(f"     Breach = the same threshold as the matching W line above (zone {zone}).")
                if sized.get("pct") is not None:
                    unit = f.get("size_unit") or ""
                    size = f"{f.get('size'):g}" + ("" if unit.startswith("%") or not unit else " ") + unit
                    add(f"     My own sizing: {size} -> {sized['pct']:+.1%} "
                        f"of EPS ({sized['formula']}). Say whether the transcript points bigger, smaller or "
                        f"the same.")
                if f.get("keywords"):
                    add(f"     Words to look for: {f['keywords']}")
                if f.get("note"):
                    add(f"     My note: {f['note']}")
    if no_thr and o.include_unthresholded:
        add("")
        add("ALSO WATCH (no numeric threshold could be computed): " + "; ".join(no_thr) + ".")

    add("")
    add("RULES")
    add("1. Use only the transcript. Do not use outside knowledge, prior quarters you remember, or "
        "consensus figures. If the transcript does not say it, it is No mention.")
    add("2. Quote verbatim. For every finding give the exact words in quotation marks, the speaker (name "
        "and role, e.g. CFO, or analyst and firm) and the approximate location (prepared remarks or Q&A, "
        "and roughly how far in, e.g. 'Q&A, about 60% through', or the nearest timestamp).")
    add("3. Label the source of each quote: GUIDANCE (a stated outlook number or range), COMMENTARY "
        "(management description without a number), ANALYST Q (the question itself; analysts' numbers are "
        "not company statements), or ANSWER (management's reply to a question).")
    add("4. Size it against the threshold and show the arithmetic, in the form 'size x base = annual "
        "impact vs threshold = ratio' (e.g. '1.5% price x revenue = $ impact vs $ threshold = 1.4x'). "
        "Thresholds are annual: convert a quarterly figure to an annual run rate only if it is described as "
        "ongoing (x4) and say you did; treat one-time items as one year only and label them one-time. "
        "Percent-of-revenue thresholds apply to a change sustained over a full year.")
    add("5. Status, one per item:")
    add("   BREACH = the transcript states or directly implies a change at or above the threshold "
        "(ratio >= 1.0x).")
    add("   WATCH = discussed, but below the threshold, or the size cannot be worked out from the words. "
        "Give the ratio when you can; write 'unsized' when you cannot.")
    add("   NO MENTION = not discussed. Do not infer.")
    add("6. Do not round toward a conclusion and do not speculate about causes or what it means for the "
        "stock. If something is ambiguous, say what is missing to size it.")
    add("7. Flag NEW items: anything said that could reasonably move annual EPS by "
        f"{m:.0%} or more but is not on my list (with the same quote, speaker, location and arithmetic).")
    add("")
    add("OUTPUT FORMAT (keep exactly this, so quarters compare)")
    add(f"Header line: {name} | {o.period} | EPS base ${a['eps']:,.2f} | materiality {m:.0%}"
        if a.get("eps") else f"Header line: {name} | {o.period} | materiality {m:.0%}")
    add("Table 1, one row per item in the order listed (W1..., then F1...), including No mention rows:")
    add("| ID | Item | Status | Quote (verbatim) | Speaker | Location | Source type | Implied annual change "
        "| Threshold | Ratio | Arithmetic |")
    add("Table 2, NEW items not on my list (write 'None' if there are none), same columns with ID N1, N2...")
    add("Then, at most 5 short bullets each:")
    add("- Guidance changes: every number guided this call vs the prior guidance, if the transcript states "
        "the prior figure.")
    add("- Open questions: what I would need to know to size the Watch items marked 'unsized'.")
    add("No summary verdict, no recommendation.")
    add("")
    add(PLACEHOLDER)
    add("")
    return "\n".join(L)
