"""Full Excel export: the whole terminal as one workbook, with live formulas where it calculates.

Sheets
  Cover            what's inside and the colour code
  Financials       every statement line by period, $mm (the data every formula points at)
  Buffett Style    owner earnings and value, all formulas off Financials + your blue inputs
  Model (DCF)      10-year FCFF forecast, terminal value, value per share, three-stage fade, per-share rows
                   (EPS / CFPS / BVPS by model year) and your fiscal years vs consensus, all formulas
  Ratios           core ratios as formulas, with 3 / 5 / 10-year averages
  Theoretical Loss tangible-book floor and haircut liquidation as formulas
  Segments         the app's current tables (values)
  Comps            peer table (values), then the implied value: your statistic over the peers you include
                   (MEDIAN / AVERAGE / PERCENTILE), x the figures you apply it to, and the blend, as formulas
  Reverse DCF      the multi-stage forward model as formulas, your solved value in its blue cell (Goal Seek
                   to re-solve)
  Where to Care    each line's threshold as formulas off your EPS base, materiality, tax, shares and margin
  Valuation Summary  your weighted blend, linked to the Buffett / Model / Comps value cells
  Moat, Critical Factors, Management, Journal, Notes   your own work (values)
  EDGAR_Raw, Sources                raw facts in the template's layout, and the filing behind each number

Colour code: blue = an input you can change; black = formula; green = taken from Financials.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter as L

from .edgar.statements import to_edgar_raw
from .edgar.taxonomy import STATEMENTS
from .export import scale, sources_frame

BLUE = Font(color="1F4FD8")
GREEN = Font(color="0A7A3E")
BOLD = Font(bold=True)
HEAD = Font(bold=True, color="FFFFFF")
HEAD_FILL = PatternFill("solid", fgColor="1F252B")
INPUT_FILL = PatternFill("solid", fgColor="EAF1FF")
NOTE = Font(italic=True, color="6B7280")
MM = '#,##0.0;(#,##0.0)'
PCT = '0.0%'
X = '0.00"x"'
USD = '$#,##0.00'


ADDL = "Additional premium"


def _head(ws, row, values, col=1):
    for j, v in enumerate(values):
        c = ws.cell(row=row, column=col + j, value=v)
        c.font, c.fill = HEAD, HEAD_FILL
        c.alignment = Alignment(horizontal="center" if j else "left")


def _title(ws, text, sub=""):
    ws["A1"] = text
    ws["A1"].font = Font(bold=True, size=14)
    if sub:
        ws["A2"] = sub
        ws["A2"].font = NOTE
    ws.sheet_view.showGridLines = False


def _input(cell, value, fmt=None):
    cell.value = value
    cell.font, cell.fill = BLUE, INPUT_FILL
    if fmt:
        cell.number_format = fmt
    return cell


def _f(cell, formula, fmt=None, font=None):
    cell.value = formula
    if fmt:
        cell.number_format = fmt
    if font:
        cell.font = font
    return cell


class Fin:
    """The Financials sheet and a lookup from (line key, period) to its cell address."""

    def __init__(self, wb, st):
        self.st = st
        ws = self.ws = wb.create_sheet("Financials")
        _title(ws, "Financials ($mm; shares in mm, per-share in $)",
               "From SEC filings (your overrides and mappings applied). Every formula in this book points here.")
        self.periods = [p.label for p in st.periods]
        self.col = {p: 3 + i for i, p in enumerate(self.periods)}
        _head(ws, 4, ["Line", "Key"] + self.periods)
        self.row: dict[str, int] = {}
        r = 5
        for section, roots in STATEMENTS.items():
            ws.cell(row=r, column=1, value=section.upper()).font = BOLD
            r += 1
            stack = [(x, 0) for x in reversed(roots)]
            while stack:
                item, depth = stack.pop()
                ws.cell(row=r, column=1, value="   " * depth + item.label)
                ws.cell(row=r, column=2, value=item.key).font = NOTE
                for p in self.periods:
                    cell = st.cells.get((item.key, p))
                    v = cell.shown if cell else None
                    c = ws.cell(row=r, column=self.col[p], value=None if v is None else v / scale(item.unit))
                    c.number_format = "0.00" if item.unit == "USD/shares" else MM
                self.row[item.key] = r
                r += 1
                stack.extend((c, depth + 1) for c in reversed(item.children))
        ws.column_dimensions["A"].width = 46
        ws.column_dimensions["B"].width = 18
        for p in self.periods:
            ws.column_dimensions[L(self.col[p])].width = 12
        ws.freeze_panes = "C5"

    def ref(self, key: str, period: str, absolute: bool = True) -> str | None:
        if key not in self.row or period not in self.col:
            return None
        c, r = L(self.col[period]), self.row[key]
        return f"Financials!${c}${r}" if absolute else f"Financials!{c}{r}"

    def n(self, key, period, default="0"):
        """Reference wrapped so a blank cell counts as 0 (or `default`)."""
        a = self.ref(key, period)
        return f'N({a})' if a else default


# ---------------------------------------------------------------- Buffett Style

def _buffett(wb, fin: Fin, a, res):
    ws = wb.create_sheet("Buffett Style")
    _title(ws, "Buffett Style: owner earnings and what they're worth",
           "Blue cells are yours. Maintenance capex method: asset_intensity, da or reported_ppe.")
    st = fin.st
    periods = fin.periods
    # assumptions
    rows = [("Discount rate (risk-free rate)", a.discount_rate, PCT), ("Growth (inflationary)", a.growth, PCT),
            ("Required margin of safety", a.required_mos, PCT), ("Downside haircut to earnings", a.downside_haircut, PCT),
            ("Periods averaged for normalized OE", a.window, "0"),
            ("Periods averaged for asset intensity", a.intensity_window, "0"),
            ("Maintenance capex method", a.maint_method, None),
            ("Include lease ROU assets in asset base (1 = yes)", 1 if a.include_rou_in_assets else 0, "0"),
            ("Price per share", res.price if res else a.price, USD),
            ("Perpetuity owner earnings basis: average / min10 / yours", getattr(a, "oe_basis", "average"), None),
            ("Your own owner earnings for the value ($mm)", (a.oe_yours or 0) / 1e6 if getattr(a, "oe_yours", None) else None, MM)]
    A = {}
    for i, (lab, v, fmt) in enumerate(rows):
        ws.cell(row=4 + i, column=1, value=lab)
        _input(ws.cell(row=4 + i, column=2), v, fmt)
        A[lab.split(" (")[0].split(" per")[0]] = f"$B${4 + i}"
    rate, gro, mos, hc = A["Discount rate"], A["Growth"], A["Required margin of safety"], A["Downside haircut to earnings"]
    win, iwin, meth, rou, px = (A["Periods averaged for normalized OE"], A["Periods averaged for asset intensity"],
                                A["Maintenance capex method"], A["Include lease ROU assets in asset base"], A["Price"])
    basis_c, yours_c = A["Perpetuity owner earnings basis: average / min10 / yours"], A["Your own owner earnings for the value"]

    top = 15
    _head(ws, top, ["Per period ($mm)"] + periods)
    lines = ["Sales", "Prior fiscal-year sales", "Net income", "Nonrecurring gains (yours)",
             "Cash effect of working-capital changes", "D&A", "Additional WC requirement (yours)",
             "Buffett's operating cash flow", "PP&E capex", "Cash acquisitions", "Total capex",
             "Asset base (net PP&E + ROU)", "Asset intensity", "Growth capex", "Growth capex override (yours)",
             "Maintenance capex override (yours)", "Maintenance capex", "Owner earnings override (yours)", "Owner earnings", "Owner earnings growth"]
    R = {name: top + 1 + i for i, name in enumerate(lines)}
    for name, r in R.items():
        ws.cell(row=r, column=1, value=name).font = BOLD if name == "Owner earnings" else Font()
    first_c, last_c = 2, 1 + len(periods)
    prev_fy_col = None
    prior = st.prior_fy(periods[0]) if periods else None
    rows_by_p = {x.period: x for x in (res.rows if res else [])}
    for j, p in enumerate(periods):
        c = 2 + j
        col = L(c)
        cell = lambda name: ws.cell(row=R[name], column=c)
        _f(cell("Sales"), f"={fin.ref('Revenue', p)}", MM, GREEN)
        if prev_fy_col is not None:
            _f(cell("Prior fiscal-year sales"), f"={prev_fy_col}{R['Sales']}", MM)
        elif prior:
            v = st.value("Revenue", prior)
            _input(cell("Prior fiscal-year sales"), v / 1e6 if v else None, MM)
        _f(cell("Net income"), f"={fin.ref('NetIncome', p)}", MM, GREEN)
        _input(cell("Nonrecurring gains (yours)"), (a.nonrecurring.get(p, 0.0) or 0) / 1e6, MM)
        _f(cell("Cash effect of working-capital changes"), f"={fin.n('WCCashEffect', p)}", MM, GREEN)
        _f(cell("D&A"), f"={fin.ref('DA', p)}", MM, GREEN)
        _input(cell("Additional WC requirement (yours)"), (a.extra_wc.get(p, 0.0) or 0) / 1e6, MM)
        _f(cell("Buffett's operating cash flow"),
           f"={col}{R['Net income']}-{col}{R['Nonrecurring gains (yours)']}+{col}{R['Cash effect of working-capital changes']}"
           f"+{col}{R['D&A']}-{col}{R['Additional WC requirement (yours)']}", MM)
        _f(cell("PP&E capex"), f"={fin.ref('Capex', p)}", MM, GREEN)
        _f(cell("Cash acquisitions"), f"={fin.n('Acquisitions', p)}", MM, GREEN)
        _f(cell("Total capex"), f"={col}{R['PP&E capex']}+{col}{R['Cash acquisitions']}", MM)
        _f(cell("Asset base (net PP&E + ROU)"), f"={fin.n('NetPPE', p)}+{rou}*{fin.n('OperatingLeaseROU', p)}", MM)
        _f(cell("Asset intensity"), f"=IFERROR({col}{R['Asset base (net PP&E + ROU)']}/{col}{R['Sales']},\"\")", PCT)
        ov = a.growth_capex_override.get(p)
        _input(cell("Growth capex override (yours)"), ov / 1e6 if ov is not None else None, MM)
        # average intensity over the last N periods (as of the latest period): fixed cell below
        _f(cell("Growth capex"),
           f"=IF({col}{R['Growth capex override (yours)']}<>\"\",{col}{R['Growth capex override (yours)']},"
           f"IFERROR($B${top + len(lines) + 3}*({col}{R['Sales']}-{col}{R['Prior fiscal-year sales']}),\"\"))", MM)
        mov = (getattr(a, "maint_override", {}) or {}).get(p)
        _input(cell("Maintenance capex override (yours)"), mov / 1e6 if mov is not None else None, MM)
        mo_c = f"{col}{R['Maintenance capex override (yours)']}"
        _f(cell("Maintenance capex"),
           f"=IF({mo_c}<>\"\",{mo_c},IF({meth}=\"da\",{col}{R['D&A']},IF({meth}=\"reported_ppe\",{col}{R['PP&E capex']},"
           f"IFERROR(MAX({col}{R['Total capex']}-MAX({col}{R['Growth capex']},0),0),\"\"))))", MM)
        ocf_r = R["Buffett's operating cash flow"]
        oov = a.oe_override.get(p) if hasattr(a, "oe_override") else None
        _input(cell("Owner earnings override (yours)"), oov / 1e6 if oov is not None else None, MM)
        ovr = f"{col}{R['Owner earnings override (yours)']}"
        _f(cell("Owner earnings"), f"=IF({ovr}<>\"\",{ovr},IFERROR({col}{ocf_r}-{col}{R['Maintenance capex']},\"\"))",
           MM).font = BOLD
        if prev_fy_col is not None:
            oe_r = R["Owner earnings"]
            _f(cell("Owner earnings growth"),
               f"=IFERROR(IF({prev_fy_col}{oe_r}>0,{col}{oe_r}/{prev_fy_col}{oe_r}-1,\"\"),\"\")", PCT)
        if st.periods[j].kind == "FY":
            prev_fy_col = col
    lc = L(last_c)
    fy_c = [L(2 + j) for j, per in enumerate(st.periods) if per.kind == "FY"][-10:]
    fy_rng = f"{fy_c[0]}{R['Owner earnings']}:{fy_c[-1]}{R['Owner earnings']}" if fy_c else f"{lc}{R['Owner earnings']}"
    s = top + len(lines) + 2
    oe_row = R["Owner earnings"]
    int_row = R["Asset intensity"]
    out = [
        ("Average asset intensity (last N periods)",
         f"=AVERAGE(OFFSET({lc}{int_row},0,1-{iwin},1,{iwin}))", PCT),
        ("Owner earnings in the perpetuity ($mm)",
         f"=IF({basis_c}=\"yours\",{yours_c},IF({basis_c}=\"min10\",MIN({fy_rng}),"
         f"AVERAGE(OFFSET({lc}{oe_row},0,1-{win},1,{win}))))", MM),
        ("Diluted shares (mm)", f"={fin.ref('DilutedShares', periods[-1])}", MM),
        ("Value per share", f"=IF({rate}>{gro},B{s + 2}*(1+{gro})/({rate}-{gro})/B{s + 3},\"\")", USD),
        ("Buy price (after your margin of safety)", f"=IFERROR(B{s + 4}*(1-{mos}),\"\")", USD),
        ("Margin of safety at price", f"=IFERROR(1-{px}/B{s + 4},\"\")", PCT),
        ("Upside to value", f"=IFERROR(B{s + 4}/{px}-1,\"\")", PCT),
        ("No-growth value per share", f"=IFERROR(B{s + 2}/{rate}/B{s + 3},\"\")", USD),
        ("PVGO as % of price", f"=IFERROR(1-B{s + 8}/{px},\"\")", PCT),
        ("Owner-earnings yield at price", f"=IFERROR(B{s + 2}*(1+{gro})/({px}*B{s + 3}),\"\")", PCT),
        ("Expected return (yield + growth)", f"=IFERROR(B{s + 10}+{gro},\"\")", PCT),
        ('Downside: "Pretty bad"', f"=IFERROR(B{s + 2}*(1-{hc})/({rate}-{gro})/B{s + 3},\"\")", USD),
        ('Downside: "Something breaks"', f"=IFERROR(B{s + 2}*(1-{hc})/{rate}/B{s + 3},\"\")", USD),
        ('Downside: "Nightmare"', f"=IFERROR(B{s + 2}*(1-{hc})/({rate}+{gro})/B{s + 3},\"\")", USD),
    ]
    ws.cell(row=s, column=1, value="VALUE").font = BOLD
    for i, (lab, formula, fmt) in enumerate(out):
        ws.cell(row=s + 1 + i, column=1, value=lab)
        _f(ws.cell(row=s + 1 + i, column=2), formula, fmt)
    # growth capex formula points at the average-intensity cell
    assert top + len(lines) + 3 == s + 1
    fy_cols = [L(2 + j) for j, per in enumerate(st.periods) if per.kind == "FY"]
    rr = s + 1 + len(out) + 1
    ws.cell(row=rr, column=1, value="OWNER EARNINGS OVER TIME (fiscal years)").font = BOLD
    _head(ws, rr + 1, ["", "Average $mm", "CAGR"])
    for k, n in enumerate((3, 5, 7, 10)):
        if len(fy_cols) < n:
            continue
        a0, a1 = f"{fy_cols[-n]}{oe_row}", f"{fy_cols[-1]}{oe_row}"
        row_ = rr + 2 + k
        ws.cell(row=row_, column=1, value=f"Last {n} fiscal years")
        _f(ws.cell(row=row_, column=2), f"=IFERROR(AVERAGE({a0}:{a1}),\"\")", MM)
        _f(ws.cell(row=row_, column=3), f"=IFERROR(IF(AND({a0}>0,{a1}>0),({a1}/{a0})^(1/{n - 1})-1,\"\"),\"\")", PCT)
    if res and res.value_per_share:
        ws.cell(row=rr + 7, column=1,
                value=f"App showed value per share ${res.value_per_share:,.2f} at export.").font = NOTE
    ws.column_dimensions["A"].width = 48
    for j in range(len(periods) + 1):
        ws.column_dimensions[L(2 + j)].width = 12
    ws.freeze_panes = ws.cell(row=top + 1, column=2)
    return f"'Buffett Style'!$B${s + 4}"


# ---------------------------------------------------------------- Model (DCF)

def _model(wb, fin: Fin, a, res, marginal_tax, ctx=None):
    ws = wb.create_sheet("Model (DCF)")
    _title(ws, "Model: 10-year FCFF forecast and DCF value",
           "Blue cells are yours (drivers as active in the app: your value, else the suggestion).")
    if res is None:
        ws["A4"] = "The model couldn't be built for this company in the app, so there's nothing to export."
        return None
    c = res.capital
    ltm = next((h for h in res.history if h["kind"] == "LTM"), res.history[-1])
    lab = ltm["label"]
    inputs = [("Risk-free rate", a.rfr, PCT), ("Equity risk premium", a.erp, PCT), ("Levered beta", c["beta"], "0.00"),
              (ADDL, a.extra_premium, PCT), ("Pre-tax cost of debt", c["cost_of_debt"], PCT),
              ("Marginal tax rate", a.marginal_tax, PCT), ("Price per share", res.valuation["price"], USD)]
    act = {d.key: d.active for d in res.drivers}
    drv = [("Yr 1 revenue growth", act.get("growth_y1"), PCT), ("Yrs 2-5 revenue growth", act.get("growth_y2_5"), PCT),
           ("Yr 1 operating margin", act.get("margin_y1"), PCT), ("Target operating margin", act.get("margin_target"), PCT),
           ("Year target margin is reached", int(act.get("margin_year") or 5), "0"),
           ("Effective tax rate (yrs 1-5)", act.get("tax_y1_5"), PCT), ("Sales-to-capital (yrs 1-5)", act.get("sc_y1_5"), X),
           ("Sales-to-capital (yrs 6-10)", act.get("sc_y6_10"), X), ("Terminal growth", act.get("terminal_growth"), PCT),
           ("Terminal ROIC", act.get("terminal_roic"), PCT),
           ("Diluted shares, change per year (per-share rows only)", act.get("share_change") or 0.0, PCT),
           ("Other income after tax ($mm/yr, EPS only)", act.get("other_income") or 0.0, MM)]
    N = {}
    r = 4
    ws.cell(row=r, column=1, value="COST OF CAPITAL").font = BOLD
    for lab_, v, fmt in inputs:
        r += 1
        ws.cell(row=r, column=1, value=lab_)
        _input(ws.cell(row=r, column=2), v, fmt)
        N[lab_] = f"$B${r}"
    base = [("LTM revenue ($mm)", f"={fin.ref('Revenue', lab)}", MM),
            ("LTM debt ($mm)", f"={fin.n('TotalDebt', lab)}", MM),
            ("LTM cash & ST investments ($mm)", f"={fin.n('Cash', lab)}+{fin.n('STInvestments', lab)}", MM),
            ("LTM equity ($mm)", f"={fin.ref('Equity', lab)}", MM),
            ("Diluted shares (mm)", f"={fin.ref('DilutedShares', lab)}", MM)]
    for lab_, formula, fmt in base:
        r += 1
        ws.cell(row=r, column=1, value=lab_)
        _f(ws.cell(row=r, column=2), formula, fmt, GREEN)
        N[lab_] = f"$B${r}"
    calc = [("Invested capital, LTM ($mm)", f"={N['LTM debt ($mm)']}+{N['LTM equity ($mm)']}-{N['LTM cash & ST investments ($mm)']}", MM),
            ("Cost of equity", f"={N['Risk-free rate']}+{N['Levered beta']}*{N['Equity risk premium']}+{N[ADDL]}", PCT),
            ("After-tax cost of debt", f"={N['Pre-tax cost of debt']}*(1-{N['Marginal tax rate']})", PCT),
            ("Debt / capital", f"=IFERROR({N['LTM debt ($mm)']}/({N['LTM debt ($mm)']}+{N['Price per share']}*{N['Diluted shares (mm)']}),0)", PCT)]
    for lab_, formula, fmt in calc:
        r += 1
        ws.cell(row=r, column=1, value=lab_)
        _f(ws.cell(row=r, column=2), formula, fmt)
        N[lab_] = f"$B${r}"
    r += 1
    ws.cell(row=r, column=1, value="WACC").font = BOLD
    _f(ws.cell(row=r, column=2), f"={N['Cost of equity']}*(1-{N['Debt / capital']})+{N['After-tax cost of debt']}*{N['Debt / capital']}", PCT).font = BOLD
    N["WACC"] = f"$B${r}"
    r += 2
    ws.cell(row=r, column=1, value="DRIVERS").font = BOLD
    for lab_, v, fmt in drv:
        r += 1
        ws.cell(row=r, column=1, value=lab_)
        _input(ws.cell(row=r, column=2), v, fmt)
        N[lab_] = f"$B${r}"
    method = str(act.get("method") or "growth").lower()
    if method == "tam":
        r += 1
        ws.cell(row=r, column=1, value="Note: the app uses your TAM method; revenue below follows the growth drivers. "
                                       "Type revenue in directly to match.").font = NOTE

    # forecast block
    top = r + 3
    years = [f"Yr {t}" for t in range(1, 11)] + ["Terminal"]
    _head(ws, top, ["$mm", "LTM"] + years)
    rows = ["Revenue", "Growth", "Operating margin, your year (blank = ramp)", "Operating margin", "Operating income (EBIT)", "Tax rate", "NOPAT",
            "Sales-to-capital", "Reinvestment", "FCFF", "Invested capital", "ROIC (on beginning IC)",
            "Discount factor", "PV of FCFF"]
    R = {name: top + 1 + i for i, name in enumerate(rows)}
    for name, rr in R.items():
        ws.cell(row=rr, column=1, value=name)
    _f(ws.cell(row=R["Revenue"], column=2), f"={N['LTM revenue ($mm)']}", MM, GREEN)
    _f(ws.cell(row=R["Invested capital"], column=2), f"={N['Invested capital, LTM ($mm)']}", MM)
    g1, g25, gT = N["Yr 1 revenue growth"], N["Yrs 2-5 revenue growth"], N["Terminal growth"]
    m1, mt, my = N["Yr 1 operating margin"], N["Target operating margin"], N["Year target margin is reached"]
    t15, sc15, sc610, mtax = N["Effective tax rate (yrs 1-5)"], N["Sales-to-capital (yrs 1-5)"], \
        N["Sales-to-capital (yrs 6-10)"], N["Marginal tax rate"]
    for t in range(1, 11):
        c_, p_ = L(2 + t), L(1 + t)
        g = g1 if t == 1 else g25 if t <= 5 else f"{g25}-({g25}-{gT})*{t - 5}/5"
        _f(ws[f"{c_}{R['Growth']}"], f"={g}", PCT)
        _f(ws[f"{c_}{R['Revenue']}"], f"={p_}{R['Revenue']}*(1+{c_}{R['Growth']})", MM)
        yours = f"{c_}{R['Operating margin, your year (blank = ramp)']}"
        _input(ws[yours], (a.margin_by_year or {}).get(str(t)), PCT)
        _f(ws[f"{c_}{R['Operating margin']}"],
           f"=IF({yours}<>\"\",{yours},IF({t}>={my},{mt},{m1}+({mt}-{m1})*({t}-1)/MAX({my}-1,1)))", PCT)
        _f(ws[f"{c_}{R['Operating income (EBIT)']}"], f"={c_}{R['Revenue']}*{c_}{R['Operating margin']}", MM)
        _f(ws[f"{c_}{R['Tax rate']}"], f"={t15}" if t <= 5 else f"={t15}+({mtax}-{t15})*{t - 5}/5", PCT)
        _f(ws[f"{c_}{R['NOPAT']}"], f"={c_}{R['Operating income (EBIT)']}*(1-{c_}{R['Tax rate']})", MM)
        _f(ws[f"{c_}{R['Sales-to-capital']}"], f"={sc15 if t <= 5 else sc610}", X)
        _f(ws[f"{c_}{R['Reinvestment']}"], f"=IFERROR(({c_}{R['Revenue']}-{p_}{R['Revenue']})/{c_}{R['Sales-to-capital']},0)", MM)
        _f(ws[f"{c_}{R['FCFF']}"], f"={c_}{R['NOPAT']}-{c_}{R['Reinvestment']}", MM)
        _f(ws[f"{c_}{R['Invested capital']}"], f"={p_}{R['Invested capital']}+{c_}{R['Reinvestment']}", MM)
        _f(ws[f"{c_}{R['ROIC (on beginning IC)']}"], f"=IFERROR({c_}{R['NOPAT']}/{p_}{R['Invested capital']},\"\")", PCT)
        _f(ws[f"{c_}{R['Discount factor']}"], f"=1/(1+{N['WACC']})^{t}", "0.0000")
        _f(ws[f"{c_}{R['PV of FCFF']}"], f"={c_}{R['FCFF']}*{c_}{R['Discount factor']}", MM)
    T, Y10 = L(13), L(12)
    _f(ws[f"{T}{R['Growth']}"], f"={gT}", PCT)
    _f(ws[f"{T}{R['Revenue']}"], f"={Y10}{R['Revenue']}*(1+{gT})", MM)
    _f(ws[f"{T}{R['Operating margin']}"], f"={mt}", PCT)
    _f(ws[f"{T}{R['Operating income (EBIT)']}"], f"={T}{R['Revenue']}*{T}{R['Operating margin']}", MM)
    _f(ws[f"{T}{R['Tax rate']}"], f"={mtax}", PCT)
    _f(ws[f"{T}{R['NOPAT']}"], f"={T}{R['Operating income (EBIT)']}*(1-{T}{R['Tax rate']})", MM)
    _f(ws[f"{T}{R['Reinvestment']}"], f"=IFERROR({T}{R['NOPAT']}*{gT}/{N['Terminal ROIC']},0)", MM)
    _f(ws[f"{T}{R['FCFF']}"], f"={T}{R['NOPAT']}-{T}{R['Reinvestment']}", MM)
    _f(ws[f"{T}{R['ROIC (on beginning IC)']}"], f"={N['Terminal ROIC']}", PCT)

    v = R["PV of FCFF"] + 2
    val = [("PV of FCFF, yrs 1-10", f"=SUM(C{R['PV of FCFF']}:{Y10}{R['PV of FCFF']})", MM),
           ("Terminal value", f"=IF({N['WACC']}>{gT},{T}{R['FCFF']}/({N['WACC']}-{gT}),\"WACC must exceed g\")", MM),
           ("PV of terminal value", f"=IFERROR(B{v + 2}*{Y10}{R['Discount factor']},\"\")", MM),
           ("Enterprise value", f"=IFERROR(B{v + 1}+B{v + 3},\"\")", MM),
           ("Less debt", f"={N['LTM debt ($mm)']}", MM),
           ("Plus cash & ST investments", f"={N['LTM cash & ST investments ($mm)']}", MM),
           ("Equity value", f"=IFERROR(B{v + 4}-B{v + 5}+B{v + 6},\"\")", MM),
           ("DCF value per share", f"=IFERROR(B{v + 7}/{N['Diluted shares (mm)']},\"\")", USD),
           ("Upside / (downside) vs price", f"=IFERROR(B{v + 8}/{N['Price per share']}-1,\"\")", PCT),
           ("Terminal value % of EV", f"=IFERROR(B{v + 3}/B{v + 4},\"\")", PCT)]
    ws.cell(row=v, column=1, value="VALUATION").font = BOLD
    for i, (lab_, formula, fmt) in enumerate(val):
        ws.cell(row=v + 1 + i, column=1, value=lab_)
        _f(ws.cell(row=v + 1 + i, column=2), formula, fmt)
    ws.cell(row=v + 8, column=1).font = BOLD
    ws.cell(row=v + 8, column=2).font = BOLD
    vps = res.valuation.get("value_per_share")
    if vps:
        stg = res.valuation.get("stages", 2)
        ws.cell(row=v + len(val) + 2, column=1,
                value=f"App showed ${vps:,.2f} per share at export ({'three' if stg == 3 else 'two'}-stage).").font = NOTE
    b3 = _three_stage_block(ws, v + len(val) + 4, N, R, act, mt, mtax, gT, v)
    S = "'Model (DCF)'!"
    refs = {"vps2": f"{S}$B${v + 8}", "vps3": f"{S}$B${b3 + 8}",
            "stages": 3 if getattr(a, "stages", 2) == 3 else 2,
            **{k: S + N[k] for k in N}, "rev1": f"{S}$C${R['Revenue']}", "rev2": f"{S}$D${R['Revenue']}",
            "nopat1": f"{S}$C${R['NOPAT']}", "nopat2": f"{S}$D${R['NOPAT']}"}
    _per_share_block(ws, b3 + 14, fin, N, R, res, lab, ctx or {})
    ws.column_dimensions["A"].width = 40
    for j in range(2, 33):
        ws.column_dimensions[L(j)].width = 11
    return refs


def _three_stage_block(ws, r, N, R, act, mt, mtax, gT, v):
    """Stage 2 fade (up to 30 columns, live: years past your fade length switch off) + stage 3."""
    from .analysis.dcf import MAX_FADE
    Y10 = L(12)
    ws.cell(row=r, column=1, value="THREE-STAGE (FADE)").font = BOLD
    ws.cell(row=r, column=3, value="Stage 3: new capital earns WACC, so its value is next year's NOPAT / WACC.").font = NOTE
    ins = [("Fade length (years, 0-30)", int(act.get("fade_years") or 0), "0"),
           ("Stage 2 NOPAT growth", act.get("fade_growth"), PCT),
           ("Return on new capital, start", act.get("ronic_start"), PCT),
           ("Return on new capital, end", act.get("ronic_end"), PCT)]
    K = {}
    for lab_, val_, fmt in ins:
        r += 1
        ws.cell(row=r, column=1, value=lab_)
        _input(ws.cell(row=r, column=2), val_, fmt)
        K[lab_] = f"$B${r}"
    n, g2 = K["Fade length (years, 0-30)"], K["Stage 2 NOPAT growth"]
    rs, re_ = K["Return on new capital, start"], K["Return on new capital, end"]
    top = r + 2
    _head(ws, top, ["Fade year", ""] + list(range(1, MAX_FADE + 1)))
    names = ["In the fade (1 = yes)", "Revenue", "NOPAT", "Return on new capital", "Reinvestment", "FCFF",
             "Discount factor", "PV of FCFF"]
    S = {nm: top + 1 + i for i, nm in enumerate(names)}
    for nm, rr in S.items():
        ws.cell(row=rr, column=1, value=nm)
    for k in range(1, MAX_FADE + 1):
        c_ = L(2 + k)
        prev = f"{Y10}{R['Revenue']}" if k == 1 else f"{L(1 + k)}{S['Revenue']}"
        on = f"{c_}{S['In the fade (1 = yes)']}"
        _f(ws[on], f"=IF({k}<={n},1,0)", "0")
        _f(ws[f"{c_}{S['Revenue']}"], f"={prev}*(1+{g2}*{on})", MM)
        _f(ws[f"{c_}{S['NOPAT']}"], f"={c_}{S['Revenue']}*{mt}*(1-{mtax})", MM)
        _f(ws[f"{c_}{S['Return on new capital']}"], f"=MAX({rs}+({re_}-{rs})*{k}/MAX({n},1),0.01)", PCT)
        _f(ws[f"{c_}{S['Reinvestment']}"], f"={c_}{S['NOPAT']}*{g2}/{c_}{S['Return on new capital']}*{on}", MM)
        _f(ws[f"{c_}{S['FCFF']}"], f"=({c_}{S['NOPAT']}-{c_}{S['Reinvestment']})*{on}", MM)
        _f(ws[f"{c_}{S['Discount factor']}"], f"={Y10}{R['Discount factor']}/(1+{N['WACC']})^{k}", "0.0000")
        _f(ws[f"{c_}{S['PV of FCFF']}"], f"={c_}{S['FCFF']}*{c_}{S['Discount factor']}", MM)
    last = L(2 + MAX_FADE)
    b = S["PV of FCFF"] + 2
    rows = [("PV stage 1 (yrs 1-10)", f"=B{v + 1}", MM),
            ("PV stage 2 (fade)", f"=SUM(C{S['PV of FCFF']}:{last}{S['PV of FCFF']})", MM),
            ("NOPAT, first year of stage 3", f"={last}{S['NOPAT']}*(1+{gT})", MM),
            ("Stage 3 value (NOPAT / WACC)", f"=B{b + 3}/{N['WACC']}", MM),
            ("PV stage 3", f"=B{b + 4}*{Y10}{R['Discount factor']}/(1+{N['WACC']})^{n}", MM),
            ("Enterprise value (three-stage)", f"=B{b + 1}+B{b + 2}+B{b + 5}", MM),
            ("Equity value", f"=B{b + 6}-{N['LTM debt ($mm)']}+{N['LTM cash & ST investments ($mm)']}", MM),
            ("Three-stage value per share", f"=IFERROR(B{b + 7}/{N['Diluted shares (mm)']},\"\")", USD),
            ("Stage 1 % of EV", f"=IFERROR(B{b + 1}/B{b + 6},\"\")", PCT),
            ("Stage 2 % of EV", f"=IFERROR(B{b + 2}/B{b + 6},\"\")", PCT),
            ("Stage 3 % of EV", f"=IFERROR(B{b + 5}/B{b + 6},\"\")", PCT)]
    for i, (lab_, formula, fmt) in enumerate(rows):
        ws.cell(row=b + 1 + i, column=1, value=lab_)
        _f(ws.cell(row=b + 1 + i, column=2), formula, fmt)
    ws.cell(row=b + 8, column=1).font = BOLD
    ws.cell(row=b + 8, column=2).font = BOLD
    return b


SHARE_CH = "Diluted shares, change per year (per-share rows only)"
OTHER_INC = "Other income after tax ($mm/yr, EPS only)"
AMBER = Font(color="B45309", bold=True)


def _consensus_for(ctx: dict) -> dict:
    """{FY label: {revenue ($ raw), eps, cfps, bvps}} from the context: the Model page's comparison rows
    (Yahoo + yours, as shown), else a saved {"fy": {...}} body. Missing: empty (cells left for you)."""
    rows = ctx.get("consensus_rows")
    if rows:
        return {r["label"]: {k: (r.get(k) or {}).get("consensus") for k in ("revenue", "eps", "cfps", "bvps")}
                for r in rows}
    body = ctx.get("consensus") or {}
    return dict(body.get("fy") or body) if isinstance(body, dict) else {}


def _per_share_block(ws, r, fin: Fin, N, R, res, lab, ctx):
    """EPS / CFPS / BVPS by model year (formulas off the NOPAT rows) and your FY figures vs consensus."""
    from .analysis import dcf
    ws.cell(row=r, column=1, value="PER SHARE (to compare with consensus)").font = BOLD
    ws.cell(row=r, column=3, value="Net income = NOPAT - after-tax interest on today's debt (held flat) + other "
                                   "income; shares move by your share-change driver. Not in the DCF.").font = NOTE
    top = r + 1
    _head(ws, top, ["$mm (per share in $)", "LTM"] + [f"Yr {t}" for t in range(1, 11)])
    names = ["After-tax interest (debt held flat)", "Other income after tax", "Net income", "Diluted shares (mm)",
             "EPS", "FCFE (FCFF - after-tax interest)", "Cash flow / share", "Book equity", "Book value / share"]
    P = {nm: top + 1 + i for i, nm in enumerate(names)}
    for nm, rr in P.items():
        ws.cell(row=rr, column=1, value=nm).font = BOLD if nm == "EPS" else Font()
    ati = f"{N['LTM debt ($mm)']}*{N['After-tax cost of debt']}"
    _f(ws[f"B{P['Net income']}"], f"={fin.n('NetIncome', lab)}", MM, GREEN)
    _f(ws[f"B{P['Diluted shares (mm)']}"], f"={N['Diluted shares (mm)']}", MM)
    _f(ws[f"B{P['EPS']}"], f"=IFERROR(B{P['Net income']}/B{P['Diluted shares (mm)']},\"\")", USD)
    _f(ws[f"B{P['Book equity']}"], f"={N['LTM equity ($mm)']}", MM)
    _f(ws[f"B{P['Book value / share']}"], f"=IFERROR(B{P['Book equity']}/B{P['Diluted shares (mm)']},\"\")", USD)
    for t in range(1, 11):
        c, p = L(2 + t), L(1 + t)
        cell = lambda nm: ws[f"{c}{P[nm]}"]
        _f(cell("After-tax interest (debt held flat)"), f"={ati}", MM)
        _f(cell("Other income after tax"), f"={N[OTHER_INC]}", MM)
        _f(cell("Net income"), f"={c}{R['NOPAT']}-{c}{P['After-tax interest (debt held flat)']}"
                               f"+{c}{P['Other income after tax']}", MM)
        _f(cell("Diluted shares (mm)"), f"={p}{P['Diluted shares (mm)']}*(1+{N[SHARE_CH]})", MM)
        _f(cell("EPS"), f"=IFERROR({c}{P['Net income']}/{c}{P['Diluted shares (mm)']},\"\")", USD).font = BOLD
        _f(cell("FCFE (FCFF - after-tax interest)"), f"={c}{R['FCFF']}-{c}{P['After-tax interest (debt held flat)']}", MM)
        _f(cell("Cash flow / share"), f"=IFERROR({c}{P['FCFE (FCFF - after-tax interest)']}/{c}{P['Diluted shares (mm)']},\"\")", USD)
        _f(cell("Book equity"), f"={p}{P['Book equity']}+{c}{R['Reinvestment']}", MM)
        _f(cell("Book value / share"), f"=IFERROR({c}{P['Book equity']}/{c}{P['Diluted shares (mm)']},\"\")", USD)

    # ---- fiscal years vs consensus
    st = fin.st
    fys = [p for p in st.periods if p.kind == "FY"]
    if not fys:
        return
    try:
        mine = dcf.fiscal_years(res, fys[-1].label, fys[-1].end.date())
    except Exception:  # noqa: BLE001
        return
    if not mine:
        return
    cons = _consensus_for(ctx)
    r = P["Book value / share"] + 3
    ws.cell(row=r, column=1, value="YOUR MODEL BY FISCAL YEAR vs CONSENSUS").font = BOLD
    ws.cell(row=r, column=3, value="Each fiscal year blends the two model years it straddles by days. Blue = consensus "
                                   "(type your own; revenue in $mm). Amber % = at or past your materiality.").font = NOTE
    r += 1
    ws.cell(row=r, column=1, value="Materiality (Where to Care)")
    _input(ws.cell(row=r, column=2), ctx.get("materiality") or 0.05, PCT)
    mat_ref = f"$B${r}"
    r += 1
    _head(ws, r, ["", ""] + [m["label"] for m in mine])
    r += 1
    ws.cell(row=r, column=1, value="Share of the FY in the later model year (from dates)")
    d_row = r
    for i, m in enumerate(mine):
        ws.cell(row=r, column=3 + i, value=m["weight_in_year"]).number_format = "0.000"
    spec = [("revenue", "Revenue ($mm)", "Revenue", MM, 1e6, R), ("eps", "EPS", "EPS", USD, 1, P),
            ("cfps", "Cash flow / share", "Cash flow / share", USD, 1, P),
            ("bvps", "Book value / share", "Book value / share", USD, 1, P)]
    rules = []
    for key, name, src, fmt, scale_, rows_ in spec:
        y_r, c_r, d_r = r + 1, r + 2, r + 3
        ws.cell(row=y_r, column=1, value=f"{name}, yours").font = BOLD
        ws.cell(row=c_r, column=1, value="   consensus")
        ws.cell(row=d_r, column=1, value="   you vs consensus")
        for i, m in enumerate(mine):
            col = L(3 + i)
            prev, cur = f"{L(2 + i)}{rows_[src]}", f"{L(3 + i)}{rows_[src]}"
            d = f"{col}${d_row}"
            if key == "bvps":
                yf = f"=IF(ISNUMBER({prev}),{prev}+({cur}-{prev})*{d},{cur})"
            else:
                yf = f"=IF({d}>=0.999,{cur},IF(ISNUMBER({prev}),(1-{d})*{prev}+{d}*{cur},\"\"))"
            _f(ws[f"{col}{y_r}"], yf, fmt)
            cv = (cons.get(m["label"]) or {}).get(key)
            _input(ws[f"{col}{c_r}"], cv / scale_ if isinstance(cv, (int, float)) else None, fmt)
            _f(ws[f"{col}{d_r}"], f"=IF(AND(ISNUMBER({col}{c_r}),ISNUMBER({col}{y_r})),"
                                  f"IF({col}{c_r}>0,{col}{y_r}/{col}{c_r}-1,\"\"),\"\")", '+0.0%;-0.0%')
        rng = f"C{d_r}:{L(2 + len(mine))}{d_r}"
        rules.append((rng, f"AND(ISNUMBER(C{d_r}),ABS(C{d_r})>={mat_ref})"))
        r = d_r
    from openpyxl.formatting.rule import FormulaRule
    for rng, formula in rules:
        ws.conditional_formatting.add(rng, FormulaRule(formula=[formula], font=AMBER))


# ---------------------------------------------------------------- Ratios

RATIO_FORMULAS = [
    ("PROFITABILITY", None, None),
    ("Gross margin", "=IFERROR({GrossProfit}/{Revenue},\"\")", PCT),
    ("Operating (EBIT) margin", "=IFERROR({EBIT}/{Revenue},\"\")", PCT),
    ("Net margin", "=IFERROR({NetIncome}/{Revenue},\"\")", PCT),
    ("FCF margin", "=IFERROR(({CFO}-{Capex})/{Revenue},\"\")", PCT),
    ("RETURNS", None, None),
    ("Return on equity (ending)", "=IFERROR({NetIncome}/{Equity},\"\")", PCT),
    ("Return on assets (ending)", "=IFERROR({NetIncome}/{Assets},\"\")", PCT),
    ("Pre-tax ROIC (EBIT / debt + equity - cash)", "=IFERROR({EBIT}/({TotalDebt}+{Equity}-{Cash}),\"\")", PCT),
    ("EARNINGS QUALITY", None, None),
    ("CFO / net income", "=IFERROR({CFO}/{NetIncome},\"\")", X),
    ("Capex / D&A", "=IFERROR({Capex}/{DA},\"\")", X),
    ("SBC % of revenue", "=IFERROR({SBC}/{Revenue},\"\")", PCT),
    ("LEVERAGE", None, None),
    ("Debt / equity", "=IFERROR({TotalDebt}/{Equity},\"\")", X),
    ("Net debt / EBITDA", "=IFERROR(({TotalDebt}-{Cash})/({EBIT}+{DA}),\"\")", X),
    ("Interest cover (EBIT / interest)", "=IFERROR({EBIT}/{InterestExpense},\"\")", X),
    ("EFFICIENCY", None, None),
    ("Asset turnover (ending)", "=IFERROR({Revenue}/{Assets},\"\")", X),
    ("Receivable days (ending)", "=IFERROR({Receivables}/{Revenue}*365,\"\")", "0"),
    ("Effective tax rate", "=IFERROR({IncomeTax}/{PretaxIncome},\"\")", PCT),
]


def _ratios(wb, fin: Fin):
    ws = wb.create_sheet("Ratios")
    _title(ws, "Ratios (formulas off Financials)",
           "Ending balances for simplicity; the app's Ratios tab uses averages where noted there.")
    fys = [p.label for p in fin.st.periods if p.kind == "FY"]
    cols = fin.periods
    _head(ws, 4, ["Ratio"] + cols + ["3Y avg", "5Y avg", "10Y avg"])
    r = 4
    for name, tmpl, fmt in RATIO_FORMULAS:
        r += 1
        ws.cell(row=r, column=1, value=name).font = BOLD if tmpl is None else Font()
        if tmpl is None:
            continue
        lead = re.search(r"\{(\w+)\}", tmpl).group(1)
        for j, p in enumerate(cols):
            if (lead, p) not in fin.st.cells or fin.st.cells[(lead, p)].shown is None:
                continue  # the line this ratio is about isn't reported that period: leave it blank, not 0
            def sub(m, p=p):
                a = fin.ref(m.group(1), p)
                return f"N({a})" if a else "0"
            _f(ws.cell(row=r, column=2 + j), re.sub(r"\{(\w+)\}", sub, tmpl), fmt)
        fy_cols = [L(2 + cols.index(p)) for p in fys]
        for k, n in enumerate((3, 5, 10)):
            if len(fy_cols) >= n:
                rng = f"{fy_cols[-n]}{r}:{fy_cols[-1]}{r}"
                _f(ws.cell(row=r, column=2 + len(cols) + k), f"=IFERROR(AVERAGE({rng}),\"\")", fmt)
    ws.column_dimensions["A"].width = 42
    ws.freeze_panes = "B5"


# ---------------------------------------------------------------- Theoretical Loss

def _tloss(wb, sugg, inp, res):
    from .analysis import theoretical_loss as TL
    ws = wb.create_sheet("Theoretical Loss")
    _title(ws, "Theoretical loss: how much could I lose?", "Blue cells are yours ($mm, shares mm).")
    if not sugg:
        ws["A4"] = "Not available for this company."
        return
    o = inp.overrides or {}
    act = {k: (o[k] if o.get(k) is not None else sugg.get(k)) for k in set(sugg) | set(o)}
    mm = lambda k: (act.get(k) / 1e6) if isinstance(act.get(k), (int, float)) and k not in ("price",) else act.get(k)
    r = 3
    N = {}
    ws.cell(row=r, column=1, value="BALANCE SHEET (latest)").font = BOLD
    for k, lab in TL.BS_LINES:
        r += 1
        ws.cell(row=r, column=1, value=lab)
        _input(ws.cell(row=r, column=2), mm(k) if k != "price" else act.get("price"), USD if k == "price" else MM)
        N[k] = f"$B${r}"
    r += 1
    ws.cell(row=r, column=1, value="Tangible book value ($mm)")
    _f(ws.cell(row=r, column=2), f"={N['assets']}-{N['liabilities']}-{N['off_bs']}-{N['preferred']}-{N['gw_intang']}", MM)
    tbv = f"$B${r}"
    r += 1
    ws.cell(row=r, column=1, value="TBV per share (floored at 0)")
    _f(ws.cell(row=r, column=2), f"=MAX(0,{tbv}/{N['shares']})", USD)
    tbvps = f"$B${r}"
    r += 1
    ws.cell(row=r, column=1, value="Max loss at the tangible-book floor").font = BOLD
    _f(ws.cell(row=r, column=2), f"=IFERROR({tbvps}/{N['price']}-1,\"\")", PCT).font = BOLD
    r += 2
    _head(ws, r, ["Current assets ($mm)", "Value", "Haircut", "Fire-sale value"])
    first = r + 1
    for k, lab in TL.CA_LINES:
        r += 1
        ws.cell(row=r, column=1, value=lab)
        _input(ws.cell(row=r, column=2), mm(k), MM)
        _input(ws.cell(row=r, column=3), act.get(f"hc_{k}", TL.HAIRCUTS[k]), PCT)
        _f(ws.cell(row=r, column=4), f"=N(B{r})*(1-C{r})", MM)
    r += 1
    ws.cell(row=r, column=1, value="Recoverable")
    _f(ws.cell(row=r, column=4), f"=SUM(D{first}:D{r - 1})", MM)
    rec = f"$D${r}"
    r += 1
    ws.cell(row=r, column=1, value="Less all claims (liabilities + off-BS + preferred)")
    _f(ws.cell(row=r, column=4), f"={N['liabilities']}+{N['off_bs']}+{N['preferred']}", MM)
    claims = f"$D${r}"
    r += 1
    ws.cell(row=r, column=1, value="Residual per share (floored at 0)")
    _f(ws.cell(row=r, column=4), f"=MAX({rec}-{claims},0)/{N['shares']}", USD)
    rps = f"$D${r}"
    r += 1
    ws.cell(row=r, column=1, value="Loss in a haircut liquidation").font = BOLD
    _f(ws.cell(row=r, column=4), f"=IFERROR({rps}/{N['price']}-1,\"\")", PCT).font = BOLD
    r += 2
    ws.cell(row=r, column=1, value="MARKET HISTORY (12-month, from prices)").font = BOLD
    mk_first = r + 1
    for k, lab in TL.MKT_LINES:
        r += 1
        ws.cell(row=r, column=1, value=lab)
        _input(ws.cell(row=r, column=2), act.get(k), PCT)
    r += 1
    ws.cell(row=r, column=1, value="Expected loss (average of the three)").font = BOLD
    _f(ws.cell(row=r, column=2), f"=IFERROR(AVERAGE(B{mk_first}:B{r - 1}),\"\")", PCT).font = BOLD
    exp = f"$B${r}"
    r += 2
    ws.cell(row=r, column=1, value="Position ($)")
    _input(ws.cell(row=r, column=2), inp.position, '$#,##0')
    r += 1
    ws.cell(row=r, column=1, value="Shares bought")
    _f(ws.cell(row=r, column=2), f"=IFERROR(B{r - 1}/{N['price']},\"\")", "#,##0")
    r += 1
    ws.cell(row=r, column=1, value="Expected $ loss")
    _f(ws.cell(row=r, column=2), f"=IFERROR(B{r - 2}*{exp},\"\")", '$#,##0;($#,##0)')
    ws.column_dimensions["A"].width = 48
    for c in "BCD":
        ws.column_dimensions[c].width = 14


# ---------------------------------------------------------------- Where to Care

def _wtc(wb, fin: Fin, res, inputs, body):
    """Thresholds as formulas: how big a move on each line takes EPS by your materiality."""
    ws = wb.create_sheet("Where to Care")
    _title(ws, "Where to Care: how big a change on each line moves EPS by your materiality",
           "Blue cells are yours (as active in the app). $mm; shares in mm.")
    act = res.active if res is not None else {}
    g = res.guides if res is not None else {}
    ltm = g.get("ltm") or next((p.label for p in fin.st.periods if p.kind == "LTM"),
                               fin.periods[-1] if fin.periods else None)
    mode = getattr(inputs, "eps_mode", "ntm") if inputs is not None else "ntm"
    mm = lambda x: x / 1e6 if isinstance(x, (int, float)) else None
    eps_g = g.get("eps") or {}
    rows = [("EPS base", act.get("eps"), USD,
             f"{dict(EPS_MODES_NAMES).get(mode, mode)}; NTM consensus {_fmt(eps_g.get('ntm'), '$')}, "
             f"LTM GAAP {_fmt(eps_g.get('ltm'), '$')}"),
            ("Materiality (EPS move that matters)", act.get("materiality", 0.05), PCT, ""),
            ("Tax rate", act.get("tax"), PCT, f"suggested: 3-year average {_fmt(g.get('tax3'), '%')}"),
            ("Diluted shares (mm)", mm(act.get("shares")), MM, f"suggested: LTM {_fmt(mm(g.get('shares')), 'mm')}"),
            ("Incremental margin (volume line)", act.get("margin"), PCT,
             f"suggested: 3-year incremental {_fmt(g.get('incr3'), '%')}; average EBIT margin "
             f"{_fmt(g.get('avg_margin'), '%')}"),
            ("Price per share", act.get("price"), USD, "")]
    A = {}
    r = 3
    ws.cell(row=r, column=1, value="INPUTS").font = BOLD
    for lab, v, fmt, why in rows:
        r += 1
        ws.cell(row=r, column=1, value=lab)
        _input(ws.cell(row=r, column=2), v, fmt)
        if why:
            ws.cell(row=r, column=3, value=why).font = NOTE
        A[lab] = f"$B${r}"
    eps, m, tax, sh, mg, px = (A["EPS base"], A["Materiality (EPS move that matters)"], A["Tax rate"],
                               A["Diluted shares (mm)"], A["Incremental margin (volume line)"], A["Price per share"])
    r += 1
    ws.cell(row=r, column=1, value=f"LTM revenue ({ltm})")
    _f(ws.cell(row=r, column=2), f"={fin.ref('Revenue', ltm) or 0}", MM, GREEN)
    rev = f"$B${r}"
    r += 1
    ws.cell(row=r, column=1, value="LTM operating costs (revenue - EBIT)")
    _f(ws.cell(row=r, column=2), f"={fin.n('Revenue', ltm)}-{fin.n('EBIT', ltm)}", MM, GREEN)
    opex = f"$B${r}"
    r += 2
    ws.cell(row=r, column=1, value="Post-tax threshold = EPS x materiality x shares ($mm)")
    _f(ws.cell(row=r, column=2), f"=IF(AND(ISNUMBER({eps}),{eps}>0),{eps}*{m}*{sh},\"\")", MM)
    post = f"$B${r}"
    r += 1
    ws.cell(row=r, column=1, value="Pre-tax threshold = post-tax / (1 - tax) ($mm)").font = BOLD
    _f(ws.cell(row=r, column=2), f"=IFERROR({post}/(1-{tax}),\"\")", MM).font = BOLD
    pre = f"$B${r}"
    r += 2
    _head(ws, r, ["Line", "Zone", "Threshold", "Unit", "% of base", "Of", "Formula"])
    lines = [
        ("Revenue: pricing", "P", f"={pre}", MM, "$mm", f"=IFERROR(C{{r}}/{rev},\"\")", "of revenue (= price change)",
         "pre-tax threshold: price falls straight to profit"),
        ("Revenue: volume", "V", f"=IFERROR({pre}/{mg},\"\")", MM, "$mm", f"=IFERROR(C{{r}}/{rev},\"\")", "of revenue",
         "pre-tax threshold / incremental margin"),
        ("Operating costs", "OC", f"={pre}", MM, "$mm", f"=IFERROR(C{{r}}/{opex},\"\")", "of operating costs",
         "pre-tax threshold"),
        ("Interest / other income", "O", f"={pre}", MM, "$mm", None, "", "pre-tax threshold"),
        ("Tax rate", "O", f"=IF(ISNUMBER({post}),{m}*(1-{tax}),\"\")", "0.00%", "rate pts", None, "",
         "materiality x (1 - tax)"),
        ("Share count", "O", f"=IF(ISNUMBER({post}),{sh}*(1-1/(1+{m})),\"\")", MM, "mm shares",
         f"=IFERROR(C{{r}}/{sh},\"\")", "of shares", "shares x (1 - 1 / (1 + materiality))"),
    ]
    out = {}
    for line, zone, thr, fmt, unit, pct, of, how in lines:
        r += 1
        ws.cell(row=r, column=1, value=line)
        ws.cell(row=r, column=2, value=zone)
        _f(ws.cell(row=r, column=3), thr, fmt)
        ws.cell(row=r, column=4, value=unit)
        if pct:
            _f(ws.cell(row=r, column=5), pct.format(r=r), PCT)
        ws.cell(row=r, column=6, value=of)
        ws.cell(row=r, column=7, value=how).font = NOTE
        out[line] = f"C{r}"
    vol = out["Revenue: volume"]
    r += 1
    ws.cell(row=r, column=1, value="   buybacks to move the share count that far ($mm)")
    _f(ws.cell(row=r, column=3), f"=IFERROR({out['Share count']}*{px},\"\")", MM)
    seg = [x for x in (res.rows if res is not None else []) if x["line"].startswith("Segment: ")]
    for x in seg:
        r += 1
        ws.cell(row=r, column=1, value=x["line"])
        ws.cell(row=r, column=2, value=x["zone"])
        _f(ws.cell(row=r, column=3), f"={vol}", MM)
        ws.cell(row=r, column=4, value="$mm")
        seg_rev = x["threshold"] / x["pct"] / 1e6 if x.get("pct") and x.get("threshold") else None
        c = ws.cell(row=r, column=8, value=seg_rev)
        c.number_format = MM
        _f(ws.cell(row=r, column=5), f"=IFERROR(C{r}/H{r},\"\")", PCT)
        ws.cell(row=r, column=6, value=x["pct_of"])
        ws.cell(row=r, column=7, value="volume threshold / segment revenue (column H, latest 10-K)").font = NOTE
    for note in (res.notes if res is not None else []):
        r += 1
        ws.cell(row=r, column=1, value=note).font = NOTE
    ws.column_dimensions["A"].width = 52
    ws.column_dimensions["B"].width = 12
    ws.column_dimensions["C"].width = 14
    for c in "DEF":
        ws.column_dimensions[c].width = 14
    ws.column_dimensions["G"].width = 44
    if body:
        _body_sheet(wb, "Where to Care", "", body, ws=ws, start=r + 2, heading="YOUR SAVED WORK")
    return {"pre": f"'Where to Care'!{pre}", **{k: f"'Where to Care'!{v}" for k, v in out.items()}}


EPS_MODES_NAMES = [("ntm", "NTM consensus"), ("ltm", "LTM GAAP"), ("own", "your own number")]


def _fmt(v, kind):
    if not isinstance(v, (int, float)):
        return "n/a"
    return f"${v:,.2f}" if kind == "$" else f"{v:.1%}" if kind == "%" else f"{v:,.1f}mm"


# ---------------------------------------------------------------- Reverse DCF

RD_ROWS = 2 + 61 + 5        # 2 consensus years + up to 61 advantage years (60 + the next whole year) + 5 fade


def _rdcf(wb, a, inputs, sol, mref, body=None):
    """The reverse-DCF forward model as formulas. Your solved value sits in its blue cell; change any input
    and the implied value moves (Excel won't re-solve: use Goal Seek)."""
    from .analysis import reverse_dcf as RD
    ws = wb.create_sheet("Reverse DCF")
    _title(ws, "Reverse DCF: what the price implies",
           "Blue cells are yours; the one you solved for holds the app's solved value. $mm; shares in mm.")
    p = (sol or {}).get("params") or RD._resolved(a, inputs)
    tgt = inputs.target
    mm = lambda x: x / 1e6 if isinstance(x, (int, float)) else None
    r = 3
    I = {}

    def put(label, value, fmt, kind="input", note=""):
        nonlocal r
        r += 1
        ws.cell(row=r, column=1, value=label)
        c = ws.cell(row=r, column=2)
        if kind == "input":
            _input(c, value, fmt)
        else:
            _f(c, value, fmt, GREEN if kind == "link" else None)
        if note:
            ws.cell(row=r, column=3, value=note).font = NOTE
        I[label] = f"$B${r}"
        return f"$B${r}"

    ws.cell(row=r, column=1, value="WHAT YOU SOLVED FOR").font = BOLD
    t_c = put("Solve for (H / g2 / m2 / g_term)", tgt, None, note=RD.TARGETS.get(tgt, ""))
    solved = (sol or {}).get("value")
    ws.cell(row=r + 1, column=1, value="Status in the app")
    ws.cell(row=r + 1, column=2, value=(sol or {}).get("status") or "not solved").font = NOTE
    r += 2
    ws.cell(row=r, column=1, value="ASSUMPTIONS").font = BOLD
    lab = {"H": "Advantage period, years (H)", "g2": "Stage 2 revenue growth (g2)", "m2": "Stage 2 NOPAT margin (m2)",
           "g_term": "Terminal growth (g)"}
    for k, fmt in (("H", "0.00"), ("g2", PCT), ("m2", PCT), ("g_term", PCT)):
        put(lab[k], p.get(k), fmt, note="solved by the app: the price implies this" if k == tgt and solved is not None
            else "")
        if k == tgt and solved is not None:
            ws.cell(row=r, column=1).font = BOLD
    put("Terminal ROIC", p.get("roic_term"), PCT, note="WACC = growth after the advantage period adds no value")
    put("Sales-to-capital (stages 1-3)", p.get("sc"), X)
    H, g2, m2, gT, roic, sc = (I[lab["H"]], I[lab["g2"]], I[lab["m2"]], I[lab["g_term"]], I["Terminal ROIC"],
                               I["Sales-to-capital (stages 1-3)"])
    r += 1
    ws.cell(row=r, column=1, value="FROM YOUR MODEL").font = BOLD
    link = (lambda k: f"={mref[k]}") if mref else None
    wacc = put("WACC", link("WACC") if mref else a["wacc"], PCT, "formula" if mref else "input")
    rev0 = put("LTM revenue ($mm)", link("LTM revenue ($mm)") if mref else mm(a["revenue0"]), MM, "link" if mref else "input")
    debt = put("Debt ($mm)", link("LTM debt ($mm)") if mref else mm(a["debt"]), MM, "link" if mref else "input")
    cash = put("Cash & ST investments ($mm)", link("LTM cash & ST investments ($mm)") if mref else mm(a["cash"]), MM,
               "link" if mref else "input")
    shares = put("Diluted shares (mm)", link("Diluted shares (mm)") if mref else mm(a["shares"]), MM,
                 "link" if mref else "input")
    kd = put("After-tax cost of debt", link("After-tax cost of debt") if mref else a.get("kd_after"), PCT,
             "formula" if mref else "input")
    price = put("Price per share", link("Price per share") if mref else a.get("price"), USD,
                "formula" if mref else "input")
    r += 1
    ws.cell(row=r, column=1, value="STAGE 1: YEARS 1-2").font = BOLD
    if a.get("source") == "consensus":
        ws.cell(row=r, column=3, value=f"Consensus ({a.get('analysts') or '?'} analysts), NTM-blended. "
                                       "NOPAT = EPS x shares + after-tax interest on today's debt.").font = NOTE
        rev1 = put("Yr 1 revenue ($mm)", mm(a["rev1"]), MM)
        rev2 = put("Yr 2 revenue ($mm)", mm(a["rev2"]), MM)
        e1 = put("Yr 1 EPS", a.get("eps1"), USD)
        e2 = put("Yr 2 EPS", a.get("eps2"), USD)
        n1 = put("Yr 1 NOPAT ($mm)", f"={e1}*{shares}+{debt}*{kd}", MM, "formula")
        n2 = put("Yr 2 NOPAT ($mm)", f"={e2}*{shares}+{debt}*{kd}", MM, "formula")
    else:
        ws.cell(row=r, column=3, value="No consensus: years 1-2 come from your Model.").font = NOTE
        rev1 = put("Yr 1 revenue ($mm)", f"={mref['rev1']}" if mref else mm(a["rev1"]), MM,
                   "formula" if mref else "input")
        rev2 = put("Yr 2 revenue ($mm)", f"={mref['rev2']}" if mref else mm(a["rev2"]), MM,
                   "formula" if mref else "input")
        n1 = put("Yr 1 NOPAT ($mm)", f"={mref['nopat1']}" if mref else mm(a["nopat1"]), MM,
                 "formula" if mref else "input")
        n2 = put("Yr 2 NOPAT ($mm)", f"={mref['nopat2']}" if mref else mm(a["nopat2"]), MM,
                 "formula" if mref else "input")
    r += 1
    ws.cell(row=r, column=1, value="HOW MANY YEARS").font = BOLD
    hlo = put("Advantage years, lower whole year", f"=MIN(60,MAX(0,IF({t_c}=\"H\",INT({H}),ROUND({H},0))))", "0", "formula",
              "solving for H, the value is interpolated between two whole years (as in the app)")
    frac = put("Weight on the next whole year", f"=IF({t_c}=\"H\",{H}-{hlo},0)", "0.000", "formula")

    # ---- results (above the year table)
    r += 2
    ws.cell(row=r, column=1, value="RESULT").font = BOLD
    res_top = r
    # the two scenario tables, side by side
    tt = res_top + 18
    cols = ["Stage", "Revenue", "NOPAT", "Reinvestment", "FCFF", "Discount factor", "PV of FCFF"]
    _head(ws, tt, ["Year"] + [f"{c} (lower)" for c in cols] + [f"{c} (next)" for c in cols])
    fmts = ["0", MM, MM, MM, MM, "0.0000", MM]
    ends = {}
    for side, (off, hs) in enumerate(((2, hlo), (2 + len(cols), f"({hlo}+1)"))):
        C = {nm: L(off + i) for i, nm in enumerate(cols)}
        for t in range(1, RD_ROWS + 1):
            rr = tt + t
            ws.cell(row=rr, column=1, value=t)
            stg = f"{C['Stage']}{rr}"
            _f(ws[stg], f"=IF({t}<=2,1,IF({t}<=2+{hs},2,IF({t}<=7+{hs},3,0)))", "0")
            prev = rev0 if t == 1 else f"{C['Revenue']}{rr - 1}"
            if t == 1:
                rv, np_ = f"={rev1}", f"={n1}"
            elif t == 2:
                rv, np_ = f"={rev2}", f"={n2}"
            else:
                rv = (f"=IF({stg}=2,{prev}*(1+{g2}),IF({stg}=3,{prev}*(1+{g2}-({g2}-{gT})*({t}-2-{hs})/5),\"\"))")
                np_ = f"=IF({stg}=0,\"\",{C['Revenue']}{rr}*{m2})"
            _f(ws[f"{C['Revenue']}{rr}"], rv, MM)
            _f(ws[f"{C['NOPAT']}{rr}"], np_, MM)
            _f(ws[f"{C['Reinvestment']}{rr}"], f"=IF({stg}=0,\"\",IFERROR(({C['Revenue']}{rr}-{prev})/{sc},0))", MM)
            _f(ws[f"{C['FCFF']}{rr}"], f"=IF({stg}=0,\"\",{C['NOPAT']}{rr}-{C['Reinvestment']}{rr})", MM)
            _f(ws[f"{C['Discount factor']}{rr}"], f"=1/(1+{wacc})^{t}", "0.0000")
            _f(ws[f"{C['PV of FCFF']}{rr}"], f"=IF({stg}=0,0,{C['FCFF']}{rr}*{C['Discount factor']}{rr})", MM)
        first, last = tt + 1, tt + RD_ROWS
        ends[side] = (C, hs, first, last)
    labels = ["", "Last forecast revenue ($mm)", "Terminal NOPAT ($mm)", "Terminal value ($mm)", "PV of terminal value",
              "PV of years 1 to the end of the fade", "Enterprise value"]
    for i, lab_ in enumerate(labels):
        ws.cell(row=res_top + 1 + i, column=1, value=lab_)
    _head(ws, res_top + 1, ["", "Lower whole year", "Next whole year"])
    ev_cells = []
    for side, (C, hs, first, last) in ends.items():
        col = L(2 + side)
        n_years = f"(7+{hs})"
        rr = res_top + 2
        _f(ws[f"{col}{rr}"], f"=INDEX({C['Revenue']}{first}:{C['Revenue']}{last},{n_years})", MM)
        _f(ws[f"{col}{rr + 1}"], f"={col}{rr}*(1+{gT})*{m2}", MM)
        _f(ws[f"{col}{rr + 2}"], f"=IF(AND({wacc}>{gT},{roic}>0),{col}{rr + 1}*(1-{gT}/{roic})/({wacc}-{gT}),NA())", MM)
        _f(ws[f"{col}{rr + 3}"], f"={col}{rr + 2}/(1+{wacc})^{n_years}", MM)
        _f(ws[f"{col}{rr + 4}"], f"=SUM({C['PV of FCFF']}{first}:{C['PV of FCFF']}{last})", MM)
        _f(ws[f"{col}{rr + 5}"], f"={col}{rr + 3}+{col}{rr + 4}", MM)
        ev_cells.append(f"{col}{rr + 5}")
    r = res_top + 8
    out = [("Enterprise value at your inputs ($mm)", f"=IFERROR({ev_cells[0]}+({ev_cells[1]}-{ev_cells[0]})*{frac},"
                                                     f"{ev_cells[0]})", MM),
           ("Equity value ($mm)", f"=B{r + 1}-{debt}+{cash}", MM),
           ("Implied value per share", f"=IFERROR(B{r + 2}/{shares},\"\")", USD),
           ("vs price", f"=IFERROR(B{r + 3}/{price}-1,\"\")", '+0.0%;-0.0%'),
           ("EV the price implies ($mm)", f"={price}*{shares}+{debt}-{cash}", MM),
           ("Gap: your EV - the price's EV ($mm)", f"=IFERROR(B{r + 1}-B{r + 5},\"\")", MM),
           ("Terminal value % of EV", f"=IFERROR({L(2)}{res_top + 5}/{L(2)}{res_top + 7},\"\")", PCT)]
    for i, (lab_, formula, fmt) in enumerate(out):
        ws.cell(row=r + 1 + i, column=1, value=lab_)
        _f(ws.cell(row=r + 1 + i, column=2), formula, fmt)
    ws.cell(row=r + 3, column=1).font = BOLD
    ws.cell(row=r + 3, column=2).font = BOLD
    tcell = {"H": H, "g2": g2, "m2": m2, "g_term": gT}.get(tgt, H)
    ws.cell(row=r + 1 + len(out), column=1,
            value=f"Excel won't re-solve when you change an input. To find what the price implies again: Data > "
                  f"What-If Analysis > Goal Seek, set cell B{r + 6} to 0 by changing cell {tcell.replace('$', '')}.").font = NOTE
    assert r + 1 + len(out) < tt
    ws.column_dimensions["A"].width = 44
    for j in range(2, 2 + 2 * len(cols)):
        ws.column_dimensions[L(j)].width = 13
    if body:
        _body_sheet(wb, "Reverse DCF", "", body, ws=ws, start=tt + RD_ROWS + 2, heading="YOUR SAVED INPUTS")
    return {"vps": f"'Reverse DCF'!$B${r + 3}", "ev": f"'Reverse DCF'!$B${r + 1}", "gap": f"'Reverse DCF'!$B${r + 6}"}


# ---------------------------------------------------------------- Comps implied value

def _comps_implied(wb, fin: Fin, peers, implied_rows, sset, price):
    """Peer multiples (values, from market data) -> your statistic (formulas over the peers you include)
    -> implied per-share value for each multiple -> blend. Appended to the Comps sheet."""
    from .analysis import comps as C
    ws = wb["Comps"] if "Comps" in wb.sheetnames else wb.create_sheet("Comps")
    if ws.max_row <= 1:
        _title(ws, "Comparable companies", "")
    names = {m[1]: m[0] for m in C.PEER_METRICS}
    keys = [k for k in C.IMPLIED]
    r = ws.max_row + 3
    ws.cell(row=r, column=1, value="IMPLIED VALUE (live formulas)").font = Font(bold=True, size=12)
    ws.cell(row=r, column=3, value="Peer multiples are values (market data). Blue = yours: the statistic, which peers "
                                   "count (1/0), the figures each multiple is applied to, and which multiples blend.").font = NOTE
    r += 1
    ws.cell(row=r, column=1, value="Peer statistic (median / mean / p25 / p75)")
    _input(ws.cell(row=r, column=2), getattr(sset, "stat", "median"))
    stat = f"$B${r}"
    r += 1
    ws.cell(row=r, column=1, value="Price per share")
    _input(ws.cell(row=r, column=2), price, USD)
    px = f"$B${r}"
    r += 2
    head = r
    nk = len(keys)
    _head(ws, head, ["Peer", "Include (1/0)", "Accounting"] + [names[k] for k in keys]
          + [f"counted: {names[k]}" for k in keys])
    first = head + 1
    for i, (t, row) in enumerate(peers):
        rr = first + i
        ws.cell(row=rr, column=1, value=t)
        _input(ws.cell(row=rr, column=2), 0 if row.get("_out") else 1, "0")
        ws.cell(row=rr, column=3, value=row.get("accounting") or "US GAAP")
        for j, k in enumerate(keys):
            v = row.get(k)
            c = ws.cell(row=rr, column=4 + j, value=v if isinstance(v, (int, float)) else None)
            c.number_format = X
            mc, hc = L(4 + j), L(4 + nk + j)
            _f(ws[f"{hc}{rr}"], f"=IF(AND($B{rr}=1,ISNUMBER({mc}{rr})),{mc}{rr},\"\")", X, NOTE)
    last = first + max(len(peers), 1) - 1
    srow = last + 1
    ws.cell(row=srow, column=1, value="Your statistic").font = BOLD
    ws.cell(row=srow + 1, column=1, value="Peers counted")
    stat_cell = {}
    for j, k in enumerate(keys):
        hc = L(4 + nk + j)
        rng = f"{hc}{first}:{hc}{last}"
        _f(ws.cell(row=srow, column=4 + j),
           f"=IF(COUNT({rng})=0,\"\",IF({stat}=\"mean\",AVERAGE({rng}),IF({stat}=\"p25\",PERCENTILE({rng},0.25),"
           f"IF({stat}=\"p75\",PERCENTILE({rng},0.75),MEDIAN({rng})))))", X).font = BOLD
        _f(ws.cell(row=srow + 1, column=4 + j), f"=COUNT({rng})", "0")
        stat_cell[k] = f"{L(4 + j)}{srow}"

    lab = next((p.label for p in fin.st.periods if p.kind == "LTM"), fin.periods[-1] if fin.periods else None)
    r = srow + 3
    ws.cell(row=r, column=1, value="Net debt, LTM ($mm)")
    _f(ws.cell(row=r, column=2), f"={fin.n('TotalDebt', lab)}-{fin.n('Cash', lab)}-{fin.n('STInvestments', lab)}", MM,
       GREEN)
    nd = f"$B${r}"
    r += 1
    ws.cell(row=r, column=1, value="Diluted shares, LTM (mm)")
    by_key = {x["key"]: x for x in implied_rows or []}
    sh_raw = next((x.get("shares") for x in implied_rows or [] if x.get("shares")), None)
    if fin.st.value("DilutedShares", lab):
        _f(ws.cell(row=r, column=2), f"={fin.ref('DilutedShares', lab)}", MM, GREEN)
    else:
        _input(ws.cell(row=r, column=2), sh_raw / 1e6 if sh_raw else None, MM)
    shc = f"$B${r}"
    r += 2
    _head(ws, r, ["Multiple", "Peer statistic", "Applied to", "Figure ($mm)", "EV multiple (1/0)", "Value ($mm)",
                  "Equity ($mm)", "Per share", "vs price", "In the blend (1/0)", "counted"])
    excluded = set(getattr(sset, "excluded", []) or [])
    ps_cells = {}
    i0 = r + 1
    for i, k in enumerate(keys):
        rr = i0 + i
        x = by_key.get(k, {})
        ws.cell(row=rr, column=1, value=names[k])
        _f(ws.cell(row=rr, column=2), f"={stat_cell[k]}", X)
        ws.cell(row=rr, column=3, value=f"{C.IMPLIED[k][0]}, {C.BASIS_SHORT.get(x.get('basis') or getattr(sset, 'basis', 'ltm'), '')}")
        fig = x.get("metric")
        _input(ws.cell(row=rr, column=4), fig / 1e6 if isinstance(fig, (int, float)) else None, MM)
        ws.cell(row=rr, column=5, value=1 if C.IMPLIED[k][1] else 0)
        ok = f"AND(ISNUMBER(B{rr}),ISNUMBER(D{rr}),D{rr}>0,N({shc})>0)"
        _f(ws.cell(row=rr, column=6), f"=IF({ok},B{rr}*D{rr},\"\")", MM)
        _f(ws.cell(row=rr, column=7), f"=IF(ISNUMBER(F{rr}),F{rr}-E{rr}*{nd},\"\")", MM)
        _f(ws.cell(row=rr, column=8), f"=IF(ISNUMBER(G{rr}),G{rr}/{shc},\"\")", USD).font = BOLD
        _f(ws.cell(row=rr, column=9), f"=IFERROR(H{rr}/{px}-1,\"\")", '+0.0%;-0.0%')
        _input(ws.cell(row=rr, column=10), 0 if k in excluded else 1, "0")
        _f(ws.cell(row=rr, column=11), f"=IF(AND(J{rr}=1,ISNUMBER(H{rr})),IF(H{rr}>0,H{rr},\"\"),\"\")", USD, NOTE)
        ps_cells[k] = f"Comps!$H${rr}"
        if x.get("note"):
            ws.cell(row=rr, column=12, value=x["note"]).font = NOTE
    il = i0 + len(keys) - 1
    r = il + 2
    rng = f"K{i0}:K{il}"
    out = [("Blend: median of the multiples you include", f"=IFERROR(MEDIAN({rng}),\"\")", USD),
           ("Blend: average", f"=IFERROR(AVERAGE({rng}),\"\")", USD),
           ("Multiples in the blend", f"=COUNT({rng})", "0"),
           ("Median vs price", f"=IFERROR(B{r}/{px}-1,\"\")", '+0.0%;-0.0%')]
    for i, (lab_, formula, fmt) in enumerate(out):
        ws.cell(row=r + i, column=1, value=lab_).font = BOLD if i == 0 else Font()
        _f(ws.cell(row=r + i, column=2), formula, fmt).font = BOLD if i == 0 else Font()
    ws.cell(row=r + len(out), column=1,
            value="Per share = (multiple x figure, less net debt for EV multiples) / diluted shares. Net debt and "
                  "shares are the latest balance sheet whatever the basis.").font = NOTE
    return {"median": f"Comps!$B${r}", "mean": f"Comps!$B${r + 1}", "per_share": ps_cells}


# ---------------------------------------------------------------- Valuation summary

def _summary(wb, refs: dict, state: dict, values: dict, price):
    """Your blend: each method's value per share (linked to its sheet where it's a formula), your weights."""
    from .analysis import valuation_summary as V
    ws = wb.create_sheet("Valuation Summary")
    _title(ws, "Valuation summary: your blend of the methods",
           "Blue = yours. Values link to the Buffett, Model and Comps sheets, so they move with those inputs.")
    state = state or V.from_body(None)
    w = state.get("weights") or V.DEFAULT_WEIGHTS
    r = 4
    _head(ws, r, ["Method", "Value per share", "Your weight", "Weight used", "Share of the blend", "Weighted",
                  "vs price", "Source"])
    basis = state.get("comps_basis") or V.COMPS_ALL
    comps = refs.get("comps") or {}
    comps_ref = comps.get("median") if basis == V.COMPS_ALL else (comps.get("per_share") or {}).get(basis)
    model = refs.get("model") or {}
    model_ref = model.get("vps3" if model.get("stages") == 3 else "vps2")
    src = {"buffett": (refs.get("buffett"), "Buffett Style: value per share"),
           "model": (model_ref, f"Model (DCF): {'three' if model.get('stages') == 3 else 'two'}-stage value per share"),
           "comps": (comps_ref, "Comps: " + ("median of the multiples you include" if basis == V.COMPS_ALL
                                             else f"{basis} implied value")),
           "own": (None, "your own number")}
    first = r + 1
    for i, (k, label) in enumerate(V.METHODS):
        rr = first + i
        ref, why = src[k]
        ws.cell(row=rr, column=1, value=label)
        if ref:
            _f(ws.cell(row=rr, column=2), f"={ref}", USD)
        else:
            v = state.get("own_value") if k == "own" else values.get(k)
            _input(ws.cell(row=rr, column=2), v if isinstance(v, (int, float)) else None, USD)
            if k != "own":
                why += " (no live sheet: the app's value, typed in)"
        _input(ws.cell(row=rr, column=3), w.get(k, 0.0), "0.0")
        _f(ws.cell(row=rr, column=4), f"=IF(AND(ISNUMBER(B{rr}),N(C{rr})>0),C{rr},0)", "0.0")
        ws.cell(row=rr, column=8, value=why).font = NOTE
    last = first + len(V.METHODS) - 1
    tot = f"SUM($D${first}:$D${last})"
    for rr in range(first, last + 1):
        _f(ws.cell(row=rr, column=5), f"=IF({tot}>0,D{rr}/{tot},\"\")", PCT)
        _f(ws.cell(row=rr, column=6), f"=IF(D{rr}>0,D{rr}*B{rr},0)", USD)
    r = last + 2
    rows = [("Price per share", None, USD), ("Required margin of safety", None, PCT),
            ("Blended value per share", f"=IF({tot}>0,SUM(F{first}:F{last})/{tot},\"\")", USD),
            ("Buy price (after your margin of safety)", f"=IFERROR(B{r + 2}*(1-B{r + 1}),\"\")", USD),
            ("Upside to blended value", f"=IFERROR(B{r + 2}/B{r}-1,\"\")", '+0.0%;-0.0%'),
            ("Margin of safety at price", f"=IFERROR(1-B{r}/B{r + 2},\"\")", PCT)]
    for i, (lab_, formula, fmt) in enumerate(rows):
        ws.cell(row=r + i, column=1, value=lab_)
        if i == 0:
            _input(ws.cell(row=r, column=2), price, USD)
        elif i == 1:
            _input(ws.cell(row=r + 1, column=2), state.get("mos", V.DEFAULT_MOS), PCT)
        else:
            _f(ws.cell(row=r + i, column=2), formula, fmt)
    ws.cell(row=r + 2, column=1).font = BOLD
    ws.cell(row=r + 2, column=2).font = BOLD
    for rr in range(first, last + 1):
        _f(ws.cell(row=rr, column=7), f"=IF(ISNUMBER(B{rr}),IFERROR(B{rr}/$B${r}-1,\"\"),\"\")", '+0.0%;-0.0%')
    ws.cell(row=r + len(rows) + 1, column=1,
            value="Blended = sum(weight x value) / sum(weights), over methods with a value and a weight above 0. "
                  "Reverse DCF and Theoretical Loss are context, never weighted.").font = NOTE
    ws.column_dimensions["A"].width = 44
    for c in "BCDEFG":
        ws.column_dimensions[c].width = 15
    ws.column_dimensions["H"].width = 60
    return {"blended": f"'Valuation Summary'!$B${r + 2}", "buy": f"'Valuation Summary'!$B${r + 3}"}


# ---------------------------------------------------------------- values-only sheets

def _table(ws, r, header, rows, fmts=None):
    _head(ws, r, header)
    for row in rows:
        r += 1
        for j, v in enumerate(row):
            c = ws.cell(row=r, column=1 + j, value=v)
            if fmts and j < len(fmts) and fmts[j] and isinstance(v, (int, float)):
                c.number_format = fmts[j]
    return r


def _frame_sheet(wb, name, title, frames: list[tuple[str, object, str]]):
    """frames: [(heading, DataFrame, kind '$'|'%'|'x'|'')]"""
    ws = wb.create_sheet(name)
    _title(ws, title, "Values as shown in the app at export.")
    r = 3
    for heading, df, kind in frames:
        if df is None or getattr(df, "empty", True):
            continue
        r += 1
        ws.cell(row=r, column=1, value=heading).font = BOLD
        r += 1
        _head(ws, r, [""] + [str(c) for c in df.columns])
        for idx, row in df.iterrows():
            r += 1
            ws.cell(row=r, column=1, value=str(idx))
            for j, v in enumerate(row):
                try:
                    fv = float(v)
                    if fv != fv:
                        continue
                except (TypeError, ValueError):
                    ws.cell(row=r, column=2 + j, value=str(v))
                    continue
                c = ws.cell(row=r, column=2 + j, value=fv / 1e6 if kind == "$" else fv)
                c.number_format = MM if kind == "$" else PCT if kind == "%" else X if kind == "x" else "General"
        r += 1
    ws.column_dimensions["A"].width = 48
    return ws


def _plain(v):
    if isinstance(v, float) and v != v:
        return None
    if isinstance(v, str):
        return re.sub(r"<[^>]+>", "", v) if "<" in v and ">" in v else v
    return v


def _body_sheet(wb, name, title, body, ws=None, start=3, heading=""):
    """Your own work (dicts and lists from the app's saved analyses), laid out readably.
    ws / start: append below the formula block of an existing sheet instead of making a new one."""
    fresh = ws is None
    if fresh:
        ws = wb.create_sheet(name[:31])
        _title(ws, title, "Your inputs as saved in the app.")
    elif heading:
        ws.cell(row=start, column=1, value=heading).font = BOLD
    r = [start]

    def put(key, val, depth):
        if isinstance(val, dict):
            r[0] += 1
            ws.cell(row=r[0], column=1 + depth, value=str(key)).font = BOLD
            for k, v in val.items():
                if str(k).startswith("_"):
                    continue
                put(k, v, depth + 1)
        elif isinstance(val, list) and val and all(isinstance(x, dict) for x in val):
            r[0] += 1
            ws.cell(row=r[0], column=1 + depth, value=str(key)).font = BOLD
            keys = []
            for x in val:
                keys += [k for k in x if k not in keys and not str(k).startswith("_")]
            r[0] += 1
            _head(ws, r[0], keys, col=1 + depth)
            for x in val:
                r[0] += 1
                for j, k in enumerate(keys):
                    v = x.get(k)
                    ws.cell(row=r[0], column=1 + depth + j, value=_plain(v) if not isinstance(v, (dict, list)) else str(v))
        else:
            r[0] += 1
            ws.cell(row=r[0], column=1 + depth, value=str(key))
            ws.cell(row=r[0], column=2 + depth,
                    value=_plain(val) if not isinstance(val, (dict, list)) else ", ".join(map(str, val)))
    if not body:
        ws.cell(row=start + 1, column=1, value="Nothing saved yet for this company.")
    else:
        for k, v in body.items():
            if not str(k).startswith("_"):
                put(k, v, 0)
    if not fresh:
        return ws
    ws.column_dimensions["A"].width = 32
    ws.column_dimensions["B"].width = 60
    for row in ws.iter_rows(min_col=2, max_col=4):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    return ws


# ---------------------------------------------------------------- the book

def window_context(w) -> dict:
    """The live pages' state the formula sheets need, read off the MainWindow. MainWindow.export_context()
    merges this in (ctx.update(window_context(self))); every key is optional and has a fallback."""
    out = {}

    def grab(key, fn):
        try:
            v = fn()
        except Exception:  # noqa: BLE001 - one page's state never stops the export
            return
        if v is not None:
            out[key] = v
    grab("market", lambda: getattr(w, "market", None))
    grab("wtc_inputs", lambda: w.wtc.inputs)
    grab("wtc_res", lambda: getattr(w.wtc, "result", None))
    grab("rdcf_a", lambda: w.rdcf.a)
    grab("rdcf_inputs", lambda: w.rdcf.inputs)
    grab("rdcf_sol", lambda: w.rdcf.sol)
    grab("comps_rows", lambda: w.comps._rows())
    grab("comps_set", lambda: w.comps.set)
    grab("comps_implied", lambda: w.comps._implied_rows()[0])
    grab("summary_state", lambda: w.summary.state)
    grab("summary_values", lambda: w.summary.method_values())
    grab("summary_price", lambda: w.summary._price())
    grab("consensus_rows", lambda: getattr(w.model, "cons_rows", None))
    grab("materiality", lambda: getattr(w.model, "materiality", None))
    return out


def _peers_from_ctx(ctx):
    """[(ticker, peer row)] for the implied-value block: the Comps page's rows, else the exported table."""
    from .analysis import comps as C
    rows = ctx.get("comps_rows")
    if rows:
        return [(t, r) for t, kind, r in rows if kind == "peer"]
    frames = ctx.get("comps") or []
    if not frames:
        return []
    df = frames[0][1]
    lab2key = {m[0]: m[1] for m in C.PEER_METRICS}
    out = []
    for idx, row in df.iterrows():
        if str(idx).endswith("(subject)"):
            continue
        r = {}
        for col, v in row.items():
            if col in lab2key:
                try:
                    fv = float(v)
                    r[lab2key[col]] = fv if fv == fv else None
                except (TypeError, ValueError):
                    pass
        out.append((str(idx), r))
    return out


def _price_of(ctx, md):
    for v in (ctx.get("summary_price"), getattr(md, "price", None),
              getattr(ctx.get("model_res"), "valuation", {}).get("price") if ctx.get("model_res") else None):
        if isinstance(v, (int, float)) and v > 0:
            return v
    return None


def export_full(path: str | Path, data, ctx: dict) -> Path:
    """ctx keys (all optional): buffett_a, buffett_res, model_a, model_res, tl_sugg, tl_inp, tl_res,
    segments [(heading, df, kind)], comps [(heading, df, kind)], rdcf (dict), bodies {sheet: (title, body)},
    and the live-page keys window_context() reads (market, wtc_*, rdcf_*, comps_*, summary_*, consensus_rows,
    materiality). Missing live keys are rebuilt from the saved bodies where they can be."""
    from .analysis import comps as C
    from .analysis import reverse_dcf as RD
    from .analysis import valuation_summary as V
    from .analysis import where_to_care as W
    path = Path(path)
    md = ctx.get("market")
    bodies = dict(ctx.get("bodies") or {})
    if ctx.get("materiality") is None:
        wb_ = (bodies.get("Where to Care") or (None, None))[1] or {}
        m_ = getattr(ctx.get("wtc_inputs"), "materiality", None) or wb_.get("materiality")
        ctx = dict(ctx, materiality=m_ if isinstance(m_, (int, float)) and m_ > 0 else 0.05)
    wb = Workbook()
    cover = wb.active
    cover.title = "Cover"
    _title(cover, f"{data.name} ({data.ticker or data.cik})",
           f"ValueWorkbench export {datetime.now():%Y-%m-%d %H:%M}. SEC data fetched {data.fetched_at[:16]} UTC.")
    cover["A4"] = "Colour code"
    cover["A4"].font = BOLD
    _input(cover["A5"], "Blue = an input you can change")
    cover["A6"] = "Black = formula"
    cover["A7"] = "Green = taken from the Financials sheet"
    cover["A7"].font = GREEN
    cover["A9"] = "Sheets"
    cover["A9"].font = BOLD
    cover.column_dimensions["A"].width = 60

    fin = Fin(wb, data.statements)
    refs = {}
    if ctx.get("buffett_a") is not None:
        refs["buffett"] = _buffett(wb, fin, ctx["buffett_a"], ctx.get("buffett_res"))
    mres = ctx.get("model_res")
    if ctx.get("model_a") is not None:
        refs["model"] = _model(wb, fin, ctx["model_a"], mres, None, ctx)
    _ratios(wb, fin)
    if ctx.get("tl_inp") is not None:
        _tloss(wb, ctx.get("tl_sugg"), ctx["tl_inp"], ctx.get("tl_res"))
    if ctx.get("segments"):
        _frame_sheet(wb, "Segments", "Segments", ctx["segments"])
    if ctx.get("comps"):
        _frame_sheet(wb, "Comps", "Comparable companies", ctx["comps"])
    price = _price_of(ctx, md)
    peers = _peers_from_ctx(ctx)
    if peers:
        sset = ctx.get("comps_set") or C.CompsSet()
        imp = ctx.get("comps_implied")
        if imp is None:
            try:
                keep = [r for _t, r in peers if not r.get("_out")]
                stats = C.peer_stats(keep, C.IMPLIED)
                norm = {C.IMPLIED[k][0]: v for k, v in sset.normalized_raw().items()}
                figs = C.basis_figures(data.statements, md, norm)
                imp = C.implied(data.statements, {k: stats[k][sset.stat] for k in C.IMPLIED}, price,
                                basis=sset.basis, overrides=sset.overrides, figures=figs)
            except Exception:  # noqa: BLE001
                imp = []
        refs["comps"] = _comps_implied(wb, fin, peers, imp, sset, price)

    # reverse DCF: the forward model as formulas when the anchors exist, else your saved inputs
    a = ctx.get("rdcf_a")
    if a is None and mres is not None:
        try:
            from .market import ntm_weight
            a = RD.anchors(mres, md, ntm_weight(md.current_fy_end) if md is not None else None)
        except Exception:  # noqa: BLE001
            a = None
    if a is not None:
        rin = ctx.get("rdcf_inputs") or RD.RdcfInputs.from_body(ctx.get("rdcf"))
        sol = ctx.get("rdcf_sol")
        if sol is None:
            try:
                sol = RD.solve(a, rin)
            except Exception:  # noqa: BLE001
                sol = None
        try:
            refs["rdcf"] = _rdcf(wb, a, rin, sol, refs.get("model"), ctx.get("rdcf"))
        except Exception:  # noqa: BLE001
            if "Reverse DCF" in wb.sheetnames:
                del wb["Reverse DCF"]
            if ctx.get("rdcf"):
                _body_sheet(wb, "Reverse DCF", "Reverse DCF: what the price implies", ctx["rdcf"])
    elif ctx.get("rdcf"):
        _body_sheet(wb, "Reverse DCF", "Reverse DCF: what the price implies", ctx["rdcf"])

    # where to care: thresholds as formulas, then your saved work
    wtc_title, wtc_body = bodies.pop("Where to Care", (None, None))
    wres, win = ctx.get("wtc_res"), ctx.get("wtc_inputs")
    if win is None:
        win = W.WtcInputs.from_body(wtc_body)
    if wres is None:
        try:
            ke = mres.capital.get("ke") if mres is not None else None
            wres = W.compute(data.statements, win, md, data.segments, ke)
        except Exception:  # noqa: BLE001
            wres = None
    if wres is not None:
        refs["wtc"] = _wtc(wb, fin, wres, win, wtc_body)
    elif wtc_body:
        _body_sheet(wb, "Where to Care", wtc_title or "Where to Care", wtc_body)

    state = ctx.get("summary_state")
    if state is None:
        mos = (getattr(ctx.get("buffett_a"), "required_mos", None))
        state = V.from_body(None, mos)
    _summary(wb, refs, state, ctx.get("summary_values") or {}, price)
    for sheet, (title, body) in bodies.items():
        _body_sheet(wb, sheet, title, body)

    raw = to_edgar_raw(data.facts, data.statements, None)
    ws = wb.create_sheet("EDGAR_Raw")
    ws.append(list(raw.columns))
    for row in raw.itertuples(index=False):
        ws.append([None if (isinstance(v, float) and v != v) else v for v in row])
    src = sources_frame(data)
    ws = wb.create_sheet("Sources")
    ws.append(list(src.columns))
    for row in src.itertuples(index=False):
        ws.append([None if (isinstance(v, float) and v != v) else (str(v) if v is not None and not isinstance(v, (int, float, str)) else v) for v in row])

    for i, name in enumerate(wb.sheetnames[1:]):
        cover.cell(row=10 + i, column=1, value=name)
    wb.save(path)
    return path
