#!/usr/bin/env python3
"""Size a 10 MW-net sCO2 recuperated Brayton cycle, then compare three cost
scenarios for the same thermodynamic operating point.

Scenarios:
- baseline   : Vendor PCHE HXs + Source[9] IG centrifugal compressor.
- am_today   : SS347H AM HXs (~33% main HX cut, ~30% recuperator cut) + an
               in-house single-shaft sCO2 compressor (mid of the $260k-$580k
               in-house range = $400k).
- arpa_e     : ARPA-E ULTIMATE-target HX reductions (~50% main HX + ~50%
               recuperator) + same in-house compressor.

The thermodynamic design point (TIT, pressures, recup effectiveness, mass
flow) is identical across all three scenarios; only the cost-model
parameters change.
"""

from __future__ import annotations

from dataclasses import replace
import math

from tespy_sco2_recuperated_brayton import (
    CycleInputs,
    _solve_cycle,
    calculate_component_costs,
)

TARGET_NET_KW = 10_000.0
TOL_KW = 5.0
MAX_ITER = 12

IN_HOUSE_COMPRESSOR_USD = 400_000.0  # midpoint of $260k-$580k estimate

# -------- Scenario definitions (cost-side only) --------------------------
SCENARIOS = [
    {
        "key": "baseline",
        "label": "Baseline (vendor PCHE + IG centrifugal compressor)",
        "main_hx_f_based_usd_per_wk": 3.0,
        "recuperator_cost_coeff": 49.45,
        "compressor_cost_override_usd": None,
    },
    {
        "key": "am_today",
        "label": "AM-today (~33% HX cut, 30% recuperator cut, in-house compressor)",
        "main_hx_f_based_usd_per_wk": 2.0,
        "recuperator_cost_coeff": 49.45 * 0.7,   # ~34.6
        "compressor_cost_override_usd": IN_HOUSE_COMPRESSOR_USD,
    },
    {
        "key": "arpa_e",
        "label": "ARPA-E target (~50% HX cut, in-house compressor)",
        "main_hx_f_based_usd_per_wk": 1.5,
        "recuperator_cost_coeff": 49.45 * 0.5,   # ~24.7
        "compressor_cost_override_usd": IN_HOUSE_COMPRESSOR_USD,
    },
]


def base_inputs() -> CycleInputs:
    return CycleInputs(
        m_dot_kg_s=40.0,
        p_low_bar=85.0,
        p_high_bar=240.0,
        t_comp_in_C=35.0,
        t_turb_in_C=550.0,
        eta_comp=0.85,
        eta_turb=0.90,
        recup_eff_max=0.94,
        recup_ttd_l_C=15.0,
        turbine_cost_model="axial",
        hot_source_inlet_C=600.0,
        export_ts_diagram=False,
        report_component_costs=False,
        run_main_hx_effectiveness_sweep=False,
        run_ambient_temperature_sweep=False,
    )


def net_kw_for(case: CycleInputs) -> tuple[float, tuple]:
    solved = _solve_cycle(case)
    _network, compressor, _recup, _heater, turbine, _cooler, _conns = solved
    w_net_kw = -float(turbine.P.val) - float(compressor.P.val)
    return w_net_kw, solved


def size_for_target() -> tuple[CycleInputs, tuple]:
    case = base_inputs()
    w_net_kw, solved = net_kw_for(case)
    specific = w_net_kw / case.m_dot_kg_s
    print(f"Trial 1: m_dot={case.m_dot_kg_s:6.3f} kg/s -> W_net={w_net_kw/1000:7.4f} MW")
    for trial in range(2, MAX_ITER + 1):
        new_mdot = TARGET_NET_KW / specific
        case = replace(case, m_dot_kg_s=new_mdot)
        w_net_kw, solved = net_kw_for(case)
        specific = w_net_kw / case.m_dot_kg_s
        err = w_net_kw - TARGET_NET_KW
        print(
            f"Trial {trial}: m_dot={case.m_dot_kg_s:6.3f} kg/s -> "
            f"W_net={w_net_kw/1000:7.4f} MW  (err {err/1000:+6.3f} MW)"
        )
        if abs(err) <= TOL_KW:
            return case, solved
    return case, solved


def costs_for_scenario(case_thermo: CycleInputs, scenario: dict, solved: tuple) -> dict:
    case = replace(
        case_thermo,
        main_hx_f_based_usd_per_wk=scenario["main_hx_f_based_usd_per_wk"],
        recuperator_cost_coeff=scenario["recuperator_cost_coeff"],
        compressor_cost_override_usd=scenario["compressor_cost_override_usd"],
    )
    _network, compressor, recuperator, heater, turbine, _cooler, connections = solved
    return calculate_component_costs(
        case=case,
        compressor=compressor,
        recuperator=recuperator,
        heater=heater,
        turbine=turbine,
        connections=connections,
    )


def fmt_usd(x: float) -> str:
    if not math.isfinite(x):
        return "       n/a"
    return f"${x/1e6:6.2f} M"


def fmt_share(part: float, total: float) -> str:
    if not (math.isfinite(part) and math.isfinite(total) and total > 0):
        return "    -"
    return f"{100.0 * part / total:5.1f}%"


def main() -> None:
    print("Sizing mass flow for 10 MW net (thermodynamics shared by all scenarios)...\n")
    final_case, solved = size_for_target()

    _network, compressor, recuperator, heater, turbine, _cooler, connections = solved
    w_net_kw = -float(turbine.P.val) - float(compressor.P.val)
    q_in_kw = float(heater.Q.val)
    eta_th = w_net_kw / q_in_kw if q_in_kw > 0 else float("nan")
    print(
        f"\nDesign point: m_dot={final_case.m_dot_kg_s:.3f} kg/s, "
        f"W_net={w_net_kw/1000:.3f} MW, eta_th={eta_th*100:.2f}%, "
        f"Q_in={q_in_kw/1000:.2f} MW"
    )

    # Run cost for each scenario.
    results: list[dict] = []
    for sc in SCENARIOS:
        costs = costs_for_scenario(final_case, sc, solved)
        results.append({"scenario": sc, "costs": costs})

    # Per-component installed-cost table.
    print("\n" + "=" * 92)
    print(" Component installed cost by scenario (2017 USD, millions)")
    print("=" * 92)
    header = f"{'Component':<28}" + "".join(f"{sc['key']:>14}" for sc in SCENARIOS)
    print(header)
    print("-" * 92)
    rows = [
        ("Main HX",                "installed_main_hx_usd_2017"),
        ("Recuperator",            "installed_recuperator_usd_2017"),
        ("Direct air cooler",      "installed_direct_air_cooler_usd_2017"),
        ("Compressor",             "installed_compressor_usd_2017"),
        ("Turbine",                "installed_turbine_usd_2017"),
        ("Valve/support (proxy)",  "valve_support_installed_usd_2017"),
        ("Piping allowance",       "piping_allowance_default_usd_2017"),
    ]
    for label, key in rows:
        line = f"{label:<28}"
        for r in results:
            val = r["costs"].get(key, float("nan"))
            line += f"{fmt_usd(val):>14}"
        print(line)
    print("-" * 92)

    # Totals + specific cost.
    totals_line = f"{'TOTAL ERECTED':<28}"
    spec_line   = f"{'Specific ($/kW-net)':<28}"
    for r in results:
        erected = r["costs"]["erected_total_default_usd_2017"]
        totals_line += f"{fmt_usd(erected):>14}"
        spec_kw = r["costs"]["erected_default_usd_per_kw_net"]
        spec_line += f"{spec_kw:>13,.0f}$"
    print(totals_line)
    print(spec_line)

    # Piping low/high bounds.
    low_line  = f"{'  piping low (5%)':<28}"
    high_line = f"{'  piping high (20%)':<28}"
    for r in results:
        low_line  += f"{fmt_usd(r['costs']['erected_total_low_usd_2017']):>14}"
        high_line += f"{fmt_usd(r['costs']['erected_total_high_usd_2017']):>14}"
    print(low_line)
    print(high_line)

    # Component share table (percent of erected for each scenario).
    print("\n" + "=" * 92)
    print(" Component share of erected total by scenario")
    print("=" * 92)
    print(f"{'Component':<28}" + "".join(f"{sc['key']:>14}" for sc in SCENARIOS))
    print("-" * 92)
    for label, key in rows:
        line = f"{label:<28}"
        for r in results:
            erected = r["costs"]["erected_total_default_usd_2017"]
            val = r["costs"].get(key, float("nan"))
            line += f"{fmt_share(val, erected):>14}"
        print(line)

    # Savings vs baseline.
    print("\n" + "=" * 92)
    print(" Savings vs baseline scenario")
    print("=" * 92)
    base_erected = results[0]["costs"]["erected_total_default_usd_2017"]
    for r in results[1:]:
        erected = r["costs"]["erected_total_default_usd_2017"]
        save = base_erected - erected
        pct = 100.0 * save / base_erected if base_erected > 0 else float("nan")
        print(
            f"{r['scenario']['key']:<12}: erected ${erected/1e6:6.2f} M "
            f"vs baseline ${base_erected/1e6:6.2f} M -> "
            f"save ${save/1e6:6.2f} M ({pct:5.1f}% reduction)"
        )

    # Legend.
    print("\nScenario definitions:")
    for sc in SCENARIOS:
        compressor_note = (
            f"compressor=${sc['compressor_cost_override_usd']:,.0f} (override)"
            if sc["compressor_cost_override_usd"] is not None
            else "compressor=Source[9] correlation"
        )
        print(
            f"  {sc['key']:<10}: f_based={sc['main_hx_f_based_usd_per_wk']:.2f} $/(W/K), "
            f"rec_coeff={sc['recuperator_cost_coeff']:.2f}, {compressor_note}"
        )
        print(f"               {sc['label']}")


if __name__ == "__main__":
    main()
