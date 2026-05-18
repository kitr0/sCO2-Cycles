#!/usr/bin/env python3
"""Verify the cost workbook by evaluating its formulas with `formulas` and
comparing the totals against the canonical `run_10mw_case.py` output.

Expected baseline totals (from run_10mw_case.py):
    Erected total = $11,825,022
    AM-today      = $7,560,000 (approx)
    ARPA-E target = $6,370,000 (approx)
"""

from __future__ import annotations

from pathlib import Path

import formulas

WB_PATH = Path("sCO2_10MW_costs.xlsx").resolve()

EXPECTED = {
    "B45": 11_825_022,    # Baseline erected
    "C45":  7_560_000,    # AM-today erected (within 1%)
    "D45":  6_370_000,    # ARPA-E erected   (within 1%)
}


def to_number(x) -> float | None:
    try:
        v = x.value if hasattr(x, "value") else x
    except Exception:
        v = x
    if hasattr(v, "tolist"):
        v = v.tolist()
    while isinstance(v, list):
        if not v:
            return None
        v = v[0]
    if isinstance(v, (int, float)):
        return float(v)
    return None


def main() -> None:
    xl = formulas.ExcelModel().loads(str(WB_PATH)).finish()
    sol = xl.calculate()

    # Keys look like "'[sCO2_10MW_costs.xlsx]Scenarios'!B45"
    def get(sheet: str, cell: str):
        key = f"'[{WB_PATH.name}]{sheet}'!{cell}"
        if key in sol:
            return to_number(sol[key])
        # Try with uppercase or alternate quoting.
        for k in sol.keys():
            if k.endswith(f"]{sheet}'!{cell}") or k.endswith(f"]{sheet.upper()}'!{cell.upper()}"):
                return to_number(sol[k])
        return None

    print("Selected Scenarios sheet results")
    print("-" * 70)
    rows = [
        ("Main HX bare (B26)",            26),
        ("Recuperator bare (B27)",        27),
        ("Direct air cooler bare (B28)",  28),
        ("Compressor bare (B29)",         29),
        ("Turbine bare (B30)",            30),
        ("Main HX installed (B33)",       33),
        ("Installed subtotal (B38)",      38),
        ("Valve/support installed (B40)", 40),
        ("Base erected (B41)",            41),
        ("Piping default (B44)",          44),
        ("ERECTED TOTAL (B45)",           45),
        ("Specific $/kW-net (B50)",       50),
        ("% reduction (C54)",             54),
    ]
    print(f"{'Item':<32}{'Baseline':>14}{'AM-today':>14}{'ARPA-E':>14}")
    for label, row in rows:
        cells = (f"B{row}", f"C{row}", f"D{row}")
        vals = [get("Scenarios", c) for c in cells]
        def fmt(x):
            if x is None: return "         n/a"
            return f"{x:>14,.2f}" if abs(x) > 1 else f"{x:>14.4f}"
        print(f"{label:<32}{fmt(vals[0])}{fmt(vals[1])}{fmt(vals[2])}")

    # Compare to expected.
    print()
    print("Comparison vs run_10mw_case.py")
    print("-" * 70)
    passed = True
    for cell, expected in EXPECTED.items():
        got = get("Scenarios", cell)
        if got is None:
            print(f"  {cell}: NOT FOUND")
            passed = False
            continue
        rel = abs(got - expected) / expected
        status = "OK" if rel < 0.01 else "MISMATCH"
        if rel >= 0.01:
            passed = False
        print(f"  {cell}: expected ${expected:>11,}, got ${got:>11,.0f}  (rel err {rel*100:.3f}%) [{status}]")

    # Spot-check Summary sheet.
    print()
    print("Summary sheet spot-check")
    print("-" * 70)
    for label, cell in [
        ("Baseline erected (Summary!B16)", "B16"),
        ("AM-today erected  (Summary!C16)", "C16"),
        ("ARPA-E erected    (Summary!D16)", "D16"),
        ("Baseline $/kW     (Summary!B17)", "B17"),
    ]:
        v = get("Summary", cell)
        print(f"  {label}: {v}")

    if passed:
        print("\nALL CHECKS PASSED")
    else:
        print("\nSOME CHECKS FAILED — investigate above")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
