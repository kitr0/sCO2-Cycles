#!/usr/bin/env python3
"""Build the sCO2 cost analysis Excel workbook from cycle_data.json.

Sheets:
- README    : How to use the workbook
- Inputs    : Cycle data (from TESPy via dump_cycle.py) + cost parameters
              + F* size-factor lookup table. All cells are live; cost
              parameters are editable to explore sensitivities.
- Scenarios : Baseline vs AM-today vs ARPA-E target side-by-side. Each
              scenario column overrides three knobs (main HX f_based,
              recuperator coefficient, compressor override). Everything
              else flows from Inputs.
- Summary   : Top-line totals, savings vs baseline, component share.

All cost math is in Excel formulas. Editing any Inputs cell or any
scenario override updates every downstream cell.
"""

from __future__ import annotations

import json
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

FONT_NAME = "Arial"

# Color conventions (per Anthropic xlsx skill):
COLOR_INPUT = "0000FF"      # blue — hardcoded inputs
COLOR_FORMULA = "000000"    # black — formulas
COLOR_LINK = "008000"       # green — cross-sheet references
HEADER_FILL = PatternFill("solid", start_color="305496")  # dark blue
SUBHEADER_FILL = PatternFill("solid", start_color="D9E1F2")  # light blue
TOTAL_FILL = PatternFill("solid", start_color="FFE699")  # warm yellow

BORDER_THIN = Border(
    left=Side(style="thin", color="BFBFBF"),
    right=Side(style="thin", color="BFBFBF"),
    top=Side(style="thin", color="BFBFBF"),
    bottom=Side(style="thin", color="BFBFBF"),
)

NUM_USD = '"$"#,##0;("$"#,##0);-'
NUM_USD_MM = '"$"#,##0.00,, " M";("$"#,##0.00),, " M";-'
NUM_USD_PER_KW = '"$"#,##0" /kW";("$"#,##0" /kW");-'
NUM_FRAC = '0.000'
NUM_PCT = '0.0%;(0.0%);-'
NUM_INT = '#,##0;(#,##0);-'
NUM_TEMP = '0.0" °C"'
NUM_GENERIC = '0.000'


def style_header(cell, fill=HEADER_FILL, color="FFFFFF"):
    cell.font = Font(name=FONT_NAME, bold=True, color=color, size=12)
    cell.fill = fill
    cell.alignment = Alignment(horizontal="left", vertical="center")


def style_subheader(cell):
    cell.font = Font(name=FONT_NAME, bold=True, color="1F3864", size=11)
    cell.fill = SUBHEADER_FILL
    cell.alignment = Alignment(horizontal="left", vertical="center")


def style_input(cell, num_format=None):
    cell.font = Font(name=FONT_NAME, color=COLOR_INPUT)
    if num_format:
        cell.number_format = num_format


def style_formula(cell, num_format=None, bold=False):
    cell.font = Font(name=FONT_NAME, color=COLOR_FORMULA, bold=bold)
    if num_format:
        cell.number_format = num_format


def style_link(cell, num_format=None):
    cell.font = Font(name=FONT_NAME, color=COLOR_LINK)
    if num_format:
        cell.number_format = num_format


def style_total(cell, num_format=None):
    cell.font = Font(name=FONT_NAME, bold=True, color=COLOR_FORMULA, size=11)
    cell.fill = TOTAL_FILL
    if num_format:
        cell.number_format = num_format


def style_label(cell, indent=0, bold=False):
    cell.font = Font(name=FONT_NAME, bold=bold)
    cell.alignment = Alignment(horizontal="left", indent=indent, vertical="center")


def build_readme(wb: Workbook) -> None:
    ws = wb.create_sheet("README")
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 110

    rows = [
        ("sCO2 Recuperated Brayton Cost Model — 10 MW design point", True, 14),
        ("", False, 11),
        (
            "This workbook implements the Source[9]/Sandia component cost correlations on top of cycle "
            "results computed by TESPy. Cycle thermodynamics is solved in Python (dump_cycle.py); cost "
            "math lives here so you can edit knobs and see results update.",
            False, 11,
        ),
        ("", False, 11),
        ("Sheets", True, 12),
        ("  Inputs    Cycle results (top block) + editable cost parameters + F* lookup table.", False, 11),
        ("           Cycle cells are populated by dump_cycle.py; re-run it after changing the design point.", False, 11),
        ("           Cost cells are free to edit — changes propagate to Scenarios and Summary.", False, 11),
        ("  Scenarios Three side-by-side cost scenarios. Each column has three override knobs at top.", False, 11),
        ("           B=Baseline (vendor PCHE + IG centrifugal); C=AM today; D=ARPA-E target.", False, 11),
        ("           Compressor override cell blank ⇒ uses Source[9] correlation; numeric ⇒ override.", False, 11),
        ("  Summary  Top-line erected cost, $/kW-net, savings vs baseline, component share table.", False, 11),
        ("", False, 11),
        ("Color conventions", True, 12),
        ("  Blue text   = hardcoded input. Edit freely.", False, 11),
        ("  Black text  = formula.", False, 11),
        ("  Green text  = cross-sheet reference.", False, 11),
        ("  Yellow fill = total row / key result.", False, 11),
        ("", False, 11),
        ("How to update for a new design point", True, 12),
        ("  1. Edit the design point inside dump_cycle.py (TIT, pressures, recup effectiveness, etc.).", False, 11),
        ("  2. Run: python dump_cycle.py  (re-sizes mass flow to hit the target net power).", False, 11),
        ("  3. Run: python build_cost_workbook.py  (regenerates this workbook from cycle_data.json).", False, 11),
        ("", False, 11),
        ("All costs are 2017 USD (Source[9] / Sandia correlation baseline).", False, 10),
        ("Multiply by ~1.30 for rough 2026 escalation (CEPCI 580 → ~800).", False, 10),
    ]
    for i, (text, bold, size) in enumerate(rows, start=1):
        c = ws.cell(row=i, column=1, value=text)
        c.font = Font(name=FONT_NAME, bold=bold, size=size)
        c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 22


def build_inputs(wb: Workbook, data: dict) -> dict:
    """Build the Inputs sheet. Returns a dict mapping logical names to cell refs
    so other sheets can reference values consistently (e.g., '$B$10' for Q_main).
    """
    ws = wb.create_sheet("Inputs")
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 42
    ws.column_dimensions["B"].width = 16
    ws.column_dimensions["C"].width = 12
    ws.column_dimensions["D"].width = 56

    # Track logical names -> (row, col).
    addr: dict[str, str] = {}

    ws.cell(row=1, column=1, value="sCO2 Recuperated Brayton Cost Model — Inputs")
    style_header(ws.cell(row=1, column=1))
    ws.merge_cells("A1:D1")
    ws.cell(row=2, column=1, value="Cycle data from TESPy (dump_cycle.py); cost parameters editable.")
    ws.cell(row=2, column=1).font = Font(name=FONT_NAME, italic=True, color="595959")
    ws.merge_cells("A2:D2")

    # Helper to write input rows.
    def write_input(row: int, label: str, value, units: str, name: str | None = None,
                     fmt: str | None = None, note: str | None = None, is_input: bool = True,
                     formula: bool = False):
        ws.cell(row=row, column=1, value=label)
        style_label(ws.cell(row=row, column=1))
        c = ws.cell(row=row, column=2, value=value)
        if formula:
            style_formula(c, num_format=fmt)
        elif is_input:
            style_input(c, num_format=fmt)
        else:
            style_formula(c, num_format=fmt)
        ws.cell(row=row, column=3, value=units)
        ws.cell(row=row, column=3).font = Font(name=FONT_NAME, color="595959")
        if note:
            ws.cell(row=row, column=4, value=note)
            ws.cell(row=row, column=4).font = Font(name=FONT_NAME, italic=True, color="595959")
        if name:
            addr[name] = f"$B${row}"

    # Section header: CYCLE RESULTS
    ws.cell(row=4, column=1, value="CYCLE RESULTS (from TESPy — populated by dump_cycle.py)")
    style_subheader(ws.cell(row=4, column=1))
    ws.merge_cells("A4:D4")

    r = data["results"]
    dp = data["design_point"]

    write_input(5,  "Target net power",            dp["target_net_power_kW"], "kW",  "target_kw",    NUM_INT)
    write_input(6,  "Mass flow",                   r["m_dot_kg_s"],            "kg/s","m_dot",        '0.000')
    write_input(7,  "Compressor shaft power",      r["W_comp_shaft_W"],        "W",   "W_comp",       NUM_INT)
    write_input(8,  "Turbine shaft power",         r["W_turb_shaft_W"],        "W",   "W_turb",       NUM_INT)
    write_input(9,  "Net cycle power",             "=B8-B7",                   "W",   "W_net",        NUM_INT, formula=True)
    write_input(10, "External heater duty (Q_main)", r["Q_main_W"],            "W",   "Q_main",       NUM_INT)
    write_input(11, "Air cooler duty (Q_cool)",    r["Q_cool_W"],              "W",   "Q_cool",       NUM_INT)
    write_input(12, "Recuperator UA (TESPy)",      r["UA_recuperator_W_per_K"],"W/K", "UA_rec",       NUM_INT)
    write_input(13, "Turbine inlet T",             r["T_turb_in_C"],           "°C",  "T_turb_in",    '0.00')
    write_input(14, "Recuperator hot-in T",        r["T_rec_hot_in_C"],        "°C",  "T_rec_hot_in", '0.00')
    write_input(15, "Cooler CO2 inlet T",          r["T_cool_co2_in_C"],       "°C",  "T_cool_in",    '0.00')
    write_input(16, "Cooler CO2 outlet T",         r["T_cool_co2_out_C"],      "°C",  "T_cool_out",   '0.00')
    write_input(17, "Thermal efficiency",          "=B9/B10",                  "-",   "eta_th",       '0.0%', formula=True)

    # Section header: COST MODEL PARAMETERS
    ws.cell(row=19, column=1, value="COST MODEL PARAMETERS (editable)")
    style_subheader(ws.cell(row=19, column=1))
    ws.merge_cells("A19:D19")

    cd = data["cost_defaults"]
    write_input(20, "Main HX LMTD",                       cd["main_hx_lmtd_C"], "°C",  "main_hx_lmtd", '0.0',
                note="Larger LMTD → smaller UA → cheaper main HX")
    write_input(21, "Main HX f_based",                    cd["main_hx_f_based_usd_per_wk"], "$/(W/K)", "f_based",
                '0.000', note="Sandia base price; reduce for printed/AM HXs")
    write_input(22, "Main HX use size factor F*?",        bool(cd["main_hx_use_size_factor"]), "TRUE/FALSE", "use_F",
                note="TRUE = use Sandia size-factor lookup")
    write_input(23, "Main HX temp break",                 cd["main_hx_temp_break_C"], "°C", "main_hx_T_break", '0')
    write_input(24, "Main HX temp multiplier (>break)",   cd["main_hx_temp_multiplier_above_break"], "-",
                "main_hx_T_mult", '0.000')
    write_input(25, "Recuperator cost coefficient",       cd["recuperator_cost_coeff"], "-", "rec_coeff", '0.00',
                note="Default 49.45 (Sandia); reduce for printed recuperator")
    comp_override_value = cd["compressor_cost_override_usd"] if cd["compressor_cost_override_usd"] is not None else None
    write_input(26, "Compressor cost override",           comp_override_value, "USD", "comp_override", NUM_USD,
                note="Blank → use Source[9] correlation; numeric → override")
    write_input(27, "Cooler air inlet T",                 cd["cooler_air_inlet_C"], "°C", "T_air_in", '0.0')
    write_input(28, "Cooler air dT frac of CO2 dT",       cd["cooler_air_temp_rise_frac_of_co2_drop"], "-",
                "air_dT_frac", '0.00')

    # Section header: INSTALL FRACTIONS
    ws.cell(row=30, column=1, value="INSTALL FRACTIONS (material + labor markup on bare cost)")
    style_subheader(ws.cell(row=30, column=1))
    ws.merge_cells("A30:D30")

    write_input(31, "Main HX material",               cd["main_hx_install_material_frac"], "-", "main_hx_mat", '0.00')
    write_input(32, "Main HX labor",                  cd["main_hx_install_labor_frac"], "-", "main_hx_lab", '0.00')
    write_input(33, "Recuperator material",           cd["recuperator_install_material_frac"], "-", "rec_mat", '0.00')
    write_input(34, "Recuperator labor",              cd["recuperator_install_labor_frac"], "-", "rec_lab", '0.00')
    write_input(35, "Direct air cooler material",     cd["direct_air_cooler_install_material_frac"], "-", "cool_mat", '0.00')
    write_input(36, "Direct air cooler labor",        cd["direct_air_cooler_install_labor_frac"], "-", "cool_lab", '0.00')
    write_input(37, "Compressor material",            cd["compressor_install_material_frac"], "-", "comp_mat", '0.00')
    write_input(38, "Compressor labor",               cd["compressor_install_labor_frac"], "-", "comp_lab", '0.00')
    write_input(39, "Turbine material",               cd["turbine_install_material_frac"], "-", "turb_mat", '0.00')
    write_input(40, "Turbine labor",                  cd["turbine_install_labor_frac"], "-", "turb_lab", '0.00')

    # Section header: AUX ALLOWANCES
    ws.cell(row=42, column=1, value="AUXILIARY ALLOWANCES")
    style_subheader(ws.cell(row=42, column=1))
    ws.merge_cells("A42:D42")

    write_input(43, "Valve/support frac of turbomachinery",  cd["valve_support_frac_of_turbomachinery"], "-",
                "vs_frac", '0.00')
    write_input(44, "Piping frac of total (default)",        cd["piping_frac_of_total_cost_default"], "-",
                "pipe_def", '0.00')
    write_input(45, "Piping frac of total (low bound)",      cd["piping_frac_of_total_cost_low"], "-",
                "pipe_low", '0.00')
    write_input(46, "Piping frac of total (high bound)",     cd["piping_frac_of_total_cost_high"], "-",
                "pipe_high", '0.00')

    # F* lookup table
    ws.cell(row=48, column=1, value="SIZE FACTOR F* LOOKUP (Sandia main HX, log-interpolated)")
    style_subheader(ws.cell(row=48, column=1))
    ws.merge_cells("A48:D48")
    ws.cell(row=49, column=1, value="UA (W/K)")
    ws.cell(row=49, column=2, value="F*")
    for c in (ws.cell(row=49, column=1), ws.cell(row=49, column=2)):
        c.font = Font(name=FONT_NAME, bold=True)
    table = [(5000, 1.9), (30000, 1.3), (100000, 1.1), (300000, 1.0), (1000000, 1.0)]
    for i, (ua, fs) in enumerate(table, start=50):
        ca = ws.cell(row=i, column=1, value=ua)
        cb = ws.cell(row=i, column=2, value=fs)
        style_input(ca, num_format=NUM_INT)
        style_input(cb, num_format='0.00')
    addr["F_table_ua"] = "Inputs!$A$50:$A$54"
    addr["F_table_F"] = "Inputs!$B$50:$B$54"
    addr["F_table_ua_min_row"] = "Inputs!$A$50"
    addr["F_table_ua_max_row"] = "Inputs!$A$54"
    addr["F_table_F_min_row"] = "Inputs!$B$50"
    addr["F_table_F_max_row"] = "Inputs!$B$54"

    return addr


def build_scenarios(wb: Workbook, addr: dict) -> dict:
    """Build the Scenarios sheet. Returns the row indices for key totals."""
    ws = wb.create_sheet("Scenarios")
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 44
    for col_letter in ("B", "C", "D"):
        ws.column_dimensions[col_letter].width = 16

    # Helpers to write cross-sheet linked formulas in green.
    def link(cell, formula: str, fmt: str | None = None, bold: bool = False):
        cell.value = formula
        style_link(cell, num_format=fmt)
        if bold:
            cell.font = Font(name=FONT_NAME, color=COLOR_LINK, bold=True)

    def f(cell, formula: str, fmt: str | None = None, bold: bool = False):
        cell.value = formula
        style_formula(cell, num_format=fmt, bold=bold)

    def inp(cell, value, fmt: str | None = None):
        cell.value = value
        style_input(cell, num_format=fmt)

    # Title.
    ws.cell(row=1, column=1, value="Scenario Comparison — Baseline vs Printed HX / In-house Compressor")
    style_header(ws.cell(row=1, column=1))
    ws.merge_cells("A1:D1")
    ws.cell(row=2, column=1, value="Same thermodynamic operating point (Inputs sheet); only three cost knobs vary across scenarios.")
    ws.cell(row=2, column=1).font = Font(name=FONT_NAME, italic=True, color="595959")
    ws.merge_cells("A2:D2")

    # Scenario header row.
    ws.cell(row=4, column=1, value="SCENARIO DEFINITIONS")
    style_subheader(ws.cell(row=4, column=1))
    ws.merge_cells("A4:D4")

    ws.cell(row=5, column=1, value="Parameter")
    for c, name in zip(("B5", "C5", "D5"), ("Baseline", "AM-today", "ARPA-E target")):
        ws[c] = name
        ws[c].font = Font(name=FONT_NAME, bold=True, color="1F3864", size=12)
        ws[c].alignment = Alignment(horizontal="center")
    style_label(ws.cell(row=5, column=1), bold=True)

    ws.cell(row=6, column=1, value="Main HX f_based ($/(W/K))")
    inp(ws.cell(row=6, column=2), 3.0, fmt='0.00')
    inp(ws.cell(row=6, column=3), 2.0, fmt='0.00')
    inp(ws.cell(row=6, column=4), 1.5, fmt='0.00')

    ws.cell(row=7, column=1, value="Recuperator cost coefficient")
    inp(ws.cell(row=7, column=2), 49.45, fmt='0.00')
    inp(ws.cell(row=7, column=3), round(49.45 * 0.7, 2), fmt='0.00')
    inp(ws.cell(row=7, column=4), round(49.45 * 0.5, 2), fmt='0.00')

    ws.cell(row=8, column=1, value="Compressor cost override (USD; blank = correlation)")
    ws.cell(row=8, column=2, value=None)  # blank
    inp(ws.cell(row=8, column=3), 400000, fmt=NUM_USD)
    inp(ws.cell(row=8, column=4), 400000, fmt=NUM_USD)

    # CYCLE-DERIVED INTERMEDIATES (single column B; C and D reuse).
    ws.cell(row=10, column=1, value="CYCLE-DERIVED INTERMEDIATES (shared across scenarios)")
    style_subheader(ws.cell(row=10, column=1))
    ws.merge_cells("A10:D10")

    # Q_main / LMTD
    ws.cell(row=11, column=1, value="UA_main = Q_main / LMTD  (W/K)")
    link(ws.cell(row=11, column=2), f"=Inputs!{addr['Q_main']} / Inputs!{addr['main_hx_lmtd']}", fmt=NUM_INT)

    # F* lookup with clamped log-interp.
    F_table_ua_rows = "Inputs!$A$50:$A$54"
    F_table_F_rows = "Inputs!$B$50:$B$54"

    # Long nested IF for F*. Pull table cell addresses once.
    def F_formula(ua_cell: str) -> str:
        a = lambda i: f"Inputs!$A${49 + i}"  # i=1..5
        b = lambda i: f"Inputs!$B${49 + i}"
        return (
            f"=IF(NOT(Inputs!{addr['use_F']}), 1, "
            f"IF({ua_cell}<={a(1)}, {b(1)}, "
            f"IF({ua_cell}>={a(5)}, {b(5)}, "
            f"IF({ua_cell}<={a(2)}, {b(1)} + (LOG10({ua_cell})-LOG10({a(1)}))/(LOG10({a(2)})-LOG10({a(1)})) * ({b(2)}-{b(1)}), "
            f"IF({ua_cell}<={a(3)}, {b(2)} + (LOG10({ua_cell})-LOG10({a(2)}))/(LOG10({a(3)})-LOG10({a(2)})) * ({b(3)}-{b(2)}), "
            f"IF({ua_cell}<={a(4)}, {b(3)} + (LOG10({ua_cell})-LOG10({a(3)}))/(LOG10({a(4)})-LOG10({a(3)})) * ({b(4)}-{b(3)}), "
            f"{b(4)} + (LOG10({ua_cell})-LOG10({a(4)}))/(LOG10({a(5)})-LOG10({a(4)})) * ({b(5)}-{b(4)})"
            f"))))))"   # close 6 IF()s
        )

    ws.cell(row=12, column=1, value="F* (size factor)")
    f(ws.cell(row=12, column=2), F_formula("$B$11"), fmt='0.000')

    ws.cell(row=13, column=1, value="f_temp_main (1 or multiplier)")
    f(ws.cell(row=13, column=2),
      f"=IF(Inputs!{addr['T_turb_in']} > Inputs!{addr['main_hx_T_break']}, Inputs!{addr['main_hx_T_mult']}, 1)",
      fmt='0.000')

    ws.cell(row=14, column=1, value="UA_rec (W/K)  [from TESPy]")
    link(ws.cell(row=14, column=2), f"=Inputs!{addr['UA_rec']}", fmt=NUM_INT)

    ws.cell(row=15, column=1, value="f_temp_rec (1 below 550°C)")
    f(ws.cell(row=15, column=2),
      f"=IF(Inputs!{addr['T_rec_hot_in']}<550, 1, 1 + 0.02141*(Inputs!{addr['T_rec_hot_in']}-550))",
      fmt='0.0000')

    ws.cell(row=16, column=1, value="Cooler air outlet T (°C)")
    f(ws.cell(row=16, column=2),
      f"=Inputs!{addr['T_air_in']} + Inputs!{addr['air_dT_frac']} * (Inputs!{addr['T_cool_in']} - Inputs!{addr['T_cool_out']})",
      fmt='0.00')

    ws.cell(row=17, column=1, value="Cooler dT1 (hot end)")
    f(ws.cell(row=17, column=2), f"=Inputs!{addr['T_cool_in']} - B16", fmt='0.00')

    ws.cell(row=18, column=1, value="Cooler dT2 (cold end)")
    f(ws.cell(row=18, column=2), f"=Inputs!{addr['T_cool_out']} - Inputs!{addr['T_air_in']}", fmt='0.00')

    ws.cell(row=19, column=1, value="Cooler LMTD (°C)")
    f(ws.cell(row=19, column=2),
      "=IF(ABS(B17-B18)<0.000000001, B17, (B17-B18)/LN(B17/B18))",
      fmt='0.00')

    ws.cell(row=20, column=1, value="UA_cool (W/K) = Q_cool / LMTD")
    f(ws.cell(row=20, column=2), f"=Inputs!{addr['Q_cool']} / B19", fmt=NUM_INT)

    ws.cell(row=21, column=1, value="W_comp (MW)")
    f(ws.cell(row=21, column=2), f"=Inputs!{addr['W_comp']} / 1000000", fmt='0.0000')

    ws.cell(row=22, column=1, value="W_turb (MW)")
    f(ws.cell(row=22, column=2), f"=Inputs!{addr['W_turb']} / 1000000", fmt='0.0000')

    ws.cell(row=23, column=1, value="f_temp_turb  [axial]")
    f(ws.cell(row=23, column=2),
      f"=IF(Inputs!{addr['T_turb_in']}<550, 1, 1 + 0.0001106*(Inputs!{addr['T_turb_in']}-550)^2)",
      fmt='0.0000')

    # BARE COMPONENT COSTS (depend on scenario overrides for HX coeffs + compressor)
    ws.cell(row=25, column=1, value="BARE COMPONENT COSTS (2017 USD)")
    style_subheader(ws.cell(row=25, column=1))
    ws.merge_cells("A25:D25")

    for col, col_letter in enumerate(("B", "C", "D"), start=2):
        # Main HX: f_based(scenario) * F* * UA_main * f_temp_main
        ws.cell(row=26, column=1, value="Main HX bare")
        f(ws.cell(row=26, column=col), f"={col_letter}$6 * $B$12 * $B$11 * $B$13", fmt=NUM_USD)

        # Recuperator: rec_coeff(scenario) * UA_rec^0.7544 * f_temp_rec
        ws.cell(row=27, column=1, value="Recuperator bare")
        f(ws.cell(row=27, column=col), f"={col_letter}$7 * $B$14^0.7544 * $B$15", fmt=NUM_USD)

        # Direct air cooler: 32.88 * UA_cool^0.75  (same across scenarios)
        ws.cell(row=28, column=1, value="Direct air cooler bare")
        f(ws.cell(row=28, column=col), f"=32.88 * $B$20^0.75", fmt=NUM_USD)

        # Compressor: IF(ISNUMBER(override), override, 1230000*W^0.3992)
        ws.cell(row=29, column=1, value="Compressor bare")
        f(ws.cell(row=29, column=col),
          f"=IF(ISNUMBER({col_letter}$8), {col_letter}$8, 1230000*$B$21^0.3992)",
          fmt=NUM_USD)

        # Turbine: axial,  182600*W^0.5561*f_temp_turb
        ws.cell(row=30, column=1, value="Turbine bare (axial)")
        f(ws.cell(row=30, column=col), f"=182600 * $B$22^0.5561 * $B$23", fmt=NUM_USD)

    for r in (26, 27, 28, 29, 30):
        style_label(ws.cell(row=r, column=1), indent=1)

    # INSTALLED COMPONENT COSTS
    ws.cell(row=32, column=1, value="INSTALLED COMPONENT COSTS (2017 USD)")
    style_subheader(ws.cell(row=32, column=1))
    ws.merge_cells("A32:D32")

    install_rows = [
        (33, "Main HX",          26, "main_hx_mat", "main_hx_lab"),
        (34, "Recuperator",      27, "rec_mat",     "rec_lab"),
        (35, "Direct air cooler",28, "cool_mat",    "cool_lab"),
        (36, "Compressor",       29, "comp_mat",    "comp_lab"),
        (37, "Turbine",          30, "turb_mat",    "turb_lab"),
    ]
    for row_idx, name, bare_row, mat_key, lab_key in install_rows:
        ws.cell(row=row_idx, column=1, value=name)
        style_label(ws.cell(row=row_idx, column=1), indent=1)
        for col_letter, col_num in (("B", 2), ("C", 3), ("D", 4)):
            f(ws.cell(row=row_idx, column=col_num),
              f"={col_letter}{bare_row} * (1 + Inputs!{addr[mat_key]} + Inputs!{addr[lab_key]})",
              fmt=NUM_USD)

    # Subtotal of installed (rows 33-37 inclusive).
    ws.cell(row=38, column=1, value="Installed subtotal (HX + turbomachinery)")
    style_label(ws.cell(row=38, column=1), bold=True)
    for col_letter, col_num in (("B", 2), ("C", 3), ("D", 4)):
        f(ws.cell(row=38, column=col_num), f"=SUM({col_letter}33:{col_letter}37)", fmt=NUM_USD, bold=True)

    # Valve/support equipment + installed.
    ws.cell(row=39, column=1, value="Valve/support equipment (% of bare turbomachinery)")
    style_label(ws.cell(row=39, column=1), indent=1)
    for col_letter, col_num in (("B", 2), ("C", 3), ("D", 4)):
        f(ws.cell(row=39, column=col_num),
          f"=Inputs!{addr['vs_frac']} * ({col_letter}29 + {col_letter}30)",
          fmt=NUM_USD)

    ws.cell(row=40, column=1, value="Valve/support installed")
    style_label(ws.cell(row=40, column=1), indent=1)
    for col_letter, col_num in (("B", 2), ("C", 3), ("D", 4)):
        f(ws.cell(row=40, column=col_num),
          f"={col_letter}39 * (1 + Inputs!{addr['turb_mat']} + Inputs!{addr['turb_lab']})",
          fmt=NUM_USD)

    # Base erected (no piping).
    ws.cell(row=41, column=1, value="Base erected (installed + valve/support)")
    style_label(ws.cell(row=41, column=1), bold=True)
    for col_letter, col_num in (("B", 2), ("C", 3), ("D", 4)):
        f(ws.cell(row=41, column=col_num), f"={col_letter}38 + {col_letter}40", fmt=NUM_USD, bold=True)

    # Piping and totals.
    ws.cell(row=43, column=1, value="PIPING ALLOWANCE & TOTALS")
    style_subheader(ws.cell(row=43, column=1))
    ws.merge_cells("A43:D43")

    ws.cell(row=44, column=1, value="Piping allowance (default %)")
    style_label(ws.cell(row=44, column=1), indent=1)
    for col_letter, col_num in (("B", 2), ("C", 3), ("D", 4)):
        f(ws.cell(row=44, column=col_num),
          f"={col_letter}41 / (1 - Inputs!{addr['pipe_def']}) - {col_letter}41",
          fmt=NUM_USD)

    ws.cell(row=45, column=1, value="TOTAL ERECTED (default piping)")
    for col_letter, col_num in (("B", 2), ("C", 3), ("D", 4)):
        f(ws.cell(row=45, column=col_num), f"={col_letter}41 + {col_letter}44", fmt=NUM_USD)
        style_total(ws.cell(row=45, column=col_num), num_format=NUM_USD)
    style_label(ws.cell(row=45, column=1), bold=True)
    ws.cell(row=45, column=1).fill = TOTAL_FILL

    ws.cell(row=46, column=1, value="Piping low (5%)")
    style_label(ws.cell(row=46, column=1), indent=1)
    for col_letter, col_num in (("B", 2), ("C", 3), ("D", 4)):
        f(ws.cell(row=46, column=col_num),
          f"={col_letter}41 / (1 - Inputs!{addr['pipe_low']}) - {col_letter}41",
          fmt=NUM_USD)

    ws.cell(row=47, column=1, value="Erected total (low piping)")
    style_label(ws.cell(row=47, column=1), indent=1)
    for col_letter, col_num in (("B", 2), ("C", 3), ("D", 4)):
        f(ws.cell(row=47, column=col_num), f"={col_letter}41 + {col_letter}46", fmt=NUM_USD)

    ws.cell(row=48, column=1, value="Piping high (20%)")
    style_label(ws.cell(row=48, column=1), indent=1)
    for col_letter, col_num in (("B", 2), ("C", 3), ("D", 4)):
        f(ws.cell(row=48, column=col_num),
          f"={col_letter}41 / (1 - Inputs!{addr['pipe_high']}) - {col_letter}41",
          fmt=NUM_USD)

    ws.cell(row=49, column=1, value="Erected total (high piping)")
    style_label(ws.cell(row=49, column=1), indent=1)
    for col_letter, col_num in (("B", 2), ("C", 3), ("D", 4)):
        f(ws.cell(row=49, column=col_num), f"={col_letter}41 + {col_letter}48", fmt=NUM_USD)

    # Specific cost $/kW.
    ws.cell(row=50, column=1, value="Specific cost ($/kW-net)")
    style_label(ws.cell(row=50, column=1), bold=True)
    for col_letter, col_num in (("B", 2), ("C", 3), ("D", 4)):
        f(ws.cell(row=50, column=col_num),
          f"={col_letter}45 / (Inputs!{addr['W_net']} / 1000)",
          fmt=NUM_USD_PER_KW, bold=True)

    # Savings vs baseline.
    ws.cell(row=52, column=1, value="SAVINGS VS BASELINE")
    style_subheader(ws.cell(row=52, column=1))
    ws.merge_cells("A52:D52")

    ws.cell(row=53, column=1, value="Erected savings vs baseline")
    style_label(ws.cell(row=53, column=1), indent=1)
    f(ws.cell(row=53, column=2), "=0", fmt=NUM_USD)
    f(ws.cell(row=53, column=3), "=$B$45 - C45", fmt=NUM_USD)
    f(ws.cell(row=53, column=4), "=$B$45 - D45", fmt=NUM_USD)

    ws.cell(row=54, column=1, value="% reduction")
    style_label(ws.cell(row=54, column=1), indent=1)
    f(ws.cell(row=54, column=2), "=0", fmt=NUM_PCT)
    f(ws.cell(row=54, column=3), "=C53 / $B$45", fmt=NUM_PCT)
    f(ws.cell(row=54, column=4), "=D53 / $B$45", fmt=NUM_PCT)

    # Stash the key rows so Summary can reference them.
    return {
        "main_hx_inst_row": 33,
        "recup_inst_row": 34,
        "cooler_inst_row": 35,
        "comp_inst_row": 36,
        "turb_inst_row": 37,
        "vs_inst_row": 40,
        "piping_def_row": 44,
        "erected_row": 45,
        "spec_row": 50,
        "save_row": 53,
        "pct_row": 54,
    }


def build_summary(wb: Workbook, addr: dict, sc_rows: dict) -> None:
    ws = wb.create_sheet("Summary")
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 36
    for col_letter in ("B", "C", "D", "E", "F", "G"):
        ws.column_dimensions[col_letter].width = 16

    ws.cell(row=1, column=1, value="Summary — 10 MW sCO2 Recuperated Brayton (2017 USD)")
    style_header(ws.cell(row=1, column=1))
    ws.merge_cells("A1:G1")

    def f(cell, formula, fmt=None, bold=False):
        cell.value = formula
        style_formula(cell, num_format=fmt, bold=bold)

    def link(cell, formula, fmt=None):
        cell.value = formula
        style_link(cell, num_format=fmt)

    # Cycle one-liner.
    ws.cell(row=3, column=1, value="CYCLE OPERATING POINT")
    style_subheader(ws.cell(row=3, column=1))
    ws.merge_cells("A3:G3")

    headers = ["Metric", "Value", "Units"]
    for i, h in enumerate(headers, start=1):
        c = ws.cell(row=4, column=i, value=h)
        c.font = Font(name=FONT_NAME, bold=True)

    cycle_rows = [
        ("Target net power",       f"=Inputs!{addr['target_kw']}",       "kW"),
        ("Mass flow",              f"=Inputs!{addr['m_dot']}",            "kg/s"),
        ("Net cycle power",        f"=Inputs!{addr['W_net']}/1000",       "kW"),
        ("Heater duty Q_main",     f"=Inputs!{addr['Q_main']}/1000",      "kW"),
        ("Air cooler duty",        f"=Inputs!{addr['Q_cool']}/1000",      "kW"),
        ("Thermal efficiency",     f"=Inputs!{addr['eta_th']}",           "-"),
        ("Turbine inlet T",        f"=Inputs!{addr['T_turb_in']}",        "°C"),
        ("Recuperator UA (TESPy)", f"=Inputs!{addr['UA_rec']}",           "W/K"),
    ]
    for i, (label, expr, units) in enumerate(cycle_rows, start=5):
        ws.cell(row=i, column=1, value=label)
        link(ws.cell(row=i, column=2), expr,
             fmt=('0.0%' if label == "Thermal efficiency" else NUM_INT if "duty" in label.lower() or label == "Target net power" or "power" in label.lower() or "UA" in label else '0.00'))
        ws.cell(row=i, column=3, value=units).font = Font(name=FONT_NAME, color="595959")

    # Scenario totals table.
    ws.cell(row=14, column=1, value="SCENARIO TOTALS")
    style_subheader(ws.cell(row=14, column=1))
    ws.merge_cells("A14:G14")

    sc_headers = ["", "Baseline", "AM-today", "ARPA-E target"]
    for i, h in enumerate(sc_headers, start=1):
        c = ws.cell(row=15, column=i, value=h)
        c.font = Font(name=FONT_NAME, bold=True, color="1F3864", size=11)
        c.alignment = Alignment(horizontal="center")
    erected_row_in_scen = sc_rows["erected_row"]
    spec_row_in_scen = sc_rows["spec_row"]
    save_row_in_scen = sc_rows["save_row"]
    pct_row_in_scen = sc_rows["pct_row"]

    ws.cell(row=16, column=1, value="Total erected cost")
    for i, col in enumerate(("B", "C", "D"), start=2):
        link(ws.cell(row=16, column=i), f"=Scenarios!{col}{erected_row_in_scen}", fmt=NUM_USD)

    ws.cell(row=17, column=1, value="Specific cost ($/kW-net)")
    for i, col in enumerate(("B", "C", "D"), start=2):
        link(ws.cell(row=17, column=i), f"=Scenarios!{col}{spec_row_in_scen}", fmt=NUM_USD_PER_KW)

    ws.cell(row=18, column=1, value="Savings vs baseline")
    for i, col in enumerate(("B", "C", "D"), start=2):
        link(ws.cell(row=18, column=i), f"=Scenarios!{col}{save_row_in_scen}", fmt=NUM_USD)

    ws.cell(row=19, column=1, value="% reduction")
    for i, col in enumerate(("B", "C", "D"), start=2):
        link(ws.cell(row=19, column=i), f"=Scenarios!{col}{pct_row_in_scen}", fmt=NUM_PCT)

    # Highlight key results.
    for c in (ws.cell(row=16, column=2), ws.cell(row=16, column=3), ws.cell(row=16, column=4)):
        style_total(c, num_format=NUM_USD)

    # Component share by scenario.
    ws.cell(row=21, column=1, value="COMPONENT INSTALLED COST BY SCENARIO")
    style_subheader(ws.cell(row=21, column=1))
    ws.merge_cells("A21:G21")

    share_headers = ["Component", "Baseline ($)", "AM-today ($)", "ARPA-E ($)",
                     "Baseline (% erected)", "AM-today (% erected)", "ARPA-E (% erected)"]
    for i, h in enumerate(share_headers, start=1):
        c = ws.cell(row=22, column=i, value=h)
        c.font = Font(name=FONT_NAME, bold=True, color="1F3864", size=10)
        c.alignment = Alignment(horizontal="center", wrap_text=True)
    ws.row_dimensions[22].height = 32

    component_rows = [
        ("Main HX",            sc_rows["main_hx_inst_row"]),
        ("Recuperator",        sc_rows["recup_inst_row"]),
        ("Direct air cooler",  sc_rows["cooler_inst_row"]),
        ("Compressor",         sc_rows["comp_inst_row"]),
        ("Turbine",            sc_rows["turb_inst_row"]),
        ("Valve/support",      sc_rows["vs_inst_row"]),
        ("Piping",             sc_rows["piping_def_row"]),
    ]
    for i, (name, sr) in enumerate(component_rows, start=23):
        ws.cell(row=i, column=1, value=name)
        for j, col in enumerate(("B", "C", "D"), start=2):
            link(ws.cell(row=i, column=j), f"=Scenarios!{col}{sr}", fmt=NUM_USD)
        # Share columns.
        for j, col in enumerate(("B", "C", "D"), start=5):
            f(ws.cell(row=i, column=j),
              f"=Scenarios!{col}{sr} / Scenarios!{col}{erected_row_in_scen}",
              fmt=NUM_PCT)

    # Totals row.
    total_row = 23 + len(component_rows)
    ws.cell(row=total_row, column=1, value="TOTAL ERECTED")
    style_label(ws.cell(row=total_row, column=1), bold=True)
    ws.cell(row=total_row, column=1).fill = TOTAL_FILL
    for j, col in enumerate(("B", "C", "D"), start=2):
        f(ws.cell(row=total_row, column=j),
          f"=SUM({get_column_letter(j)}23:{get_column_letter(j)}{total_row-1})",
          fmt=NUM_USD, bold=True)
        style_total(ws.cell(row=total_row, column=j), num_format=NUM_USD)
    for j, col in enumerate(("B", "C", "D"), start=5):
        f(ws.cell(row=total_row, column=j),
          f"=SUM({get_column_letter(j)}23:{get_column_letter(j)}{total_row-1})",
          fmt=NUM_PCT, bold=True)
        style_total(ws.cell(row=total_row, column=j), num_format=NUM_PCT)


def main() -> None:
    data = json.loads(Path("cycle_data.json").read_text(encoding="utf-8"))
    wb = Workbook()
    wb.remove(wb.active)  # drop default sheet

    build_readme(wb)
    addr = build_inputs(wb, data)
    sc_rows = build_scenarios(wb, addr)
    build_summary(wb, addr, sc_rows)

    out_path = Path("sCO2_10MW_costs.xlsx")
    wb.save(out_path)
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()
