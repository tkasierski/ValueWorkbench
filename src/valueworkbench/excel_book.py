"""Full Excel export: the whole terminal as one workbook, with live formulas where it calculates.

Sheets
  Cover            what's inside and the colour code
  Financials       every statement line by period, $mm (the data every formula points at)
  Buffett Style    owner earnings and value, all formulas off Financials + your blue inputs
  Model (DCF)      10-year FCFF forecast, terminal value, value per share, all formulas
  Ratios           core ratios as formulas, with 3 / 5 / 10-year averages
  Theoretical Loss tangible-book floor and haircut liquidation as formulas
  Segments, Comps, Reverse DCF      the app's current tables (values)
  Moat, Where to Care, Critical Factors, Management, Journal, Notes   your own work (values)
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


# ---------------------------------------------------------------- Model (DCF)

def _model(wb, fin: Fin, a, res, marginal_tax):
    ws = wb.create_sheet("Model (DCF)")
    _title(ws, "Model: 10-year FCFF forecast and DCF value",
           "Blue cells are yours (drivers as active in the app: your value, else the suggestion).")
    if res is None:
        ws["A4"] = "The model couldn't be built for this company in the app, so there's nothing to export."
        return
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
           ("Terminal ROIC", act.get("terminal_roic"), PCT)]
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
    _three_stage_block(ws, v + len(val) + 4, N, R, act, mt, mtax, gT, v)
    ws.column_dimensions["A"].width = 40
    for j in range(2, 33):
        ws.column_dimensions[L(j)].width = 11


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


def _body_sheet(wb, name, title, body):
    """Your own work (dicts and lists from the app's saved analyses), laid out readably."""
    ws = wb.create_sheet(name[:31])
    _title(ws, title, "Your inputs as saved in the app.")
    r = [3]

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
        ws["A4"] = "Nothing saved yet for this company."
    else:
        for k, v in body.items():
            if not str(k).startswith("_"):
                put(k, v, 0)
    ws.column_dimensions["A"].width = 32
    ws.column_dimensions["B"].width = 60
    for c in ("B", "C", "D"):
        for row in ws.iter_rows(min_col=2, max_col=4):
            for cell in row:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        break
    return ws


# ---------------------------------------------------------------- the book

def export_full(path: str | Path, data, ctx: dict) -> Path:
    """ctx keys (all optional): buffett_a, buffett_res, model_a, model_res, tl_sugg, tl_inp, tl_res,
    segments [(heading, df, kind)], comps [(heading, df, kind)], rdcf (dict), bodies {sheet: (title, body)}."""
    path = Path(path)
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
    if ctx.get("buffett_a") is not None:
        _buffett(wb, fin, ctx["buffett_a"], ctx.get("buffett_res"))
    if ctx.get("model_a") is not None:
        _model(wb, fin, ctx["model_a"], ctx.get("model_res"), None)
    _ratios(wb, fin)
    if ctx.get("tl_inp") is not None:
        _tloss(wb, ctx.get("tl_sugg"), ctx["tl_inp"], ctx.get("tl_res"))
    if ctx.get("segments"):
        _frame_sheet(wb, "Segments", "Segments", ctx["segments"])
    if ctx.get("comps"):
        _frame_sheet(wb, "Comps", "Comparable companies", ctx["comps"])
    if ctx.get("rdcf"):
        _body_sheet(wb, "Reverse DCF", "Reverse DCF: what the price implies", ctx["rdcf"])
    for sheet, (title, body) in (ctx.get("bodies") or {}).items():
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
