#!/usr/bin/env python3
"""Solve the 10 MW sCO2 cycle and dump cycle results to JSON for the workbook.

The Excel cost workbook reads this JSON to populate the Inputs sheet. Re-run
this script any time the cycle design point changes (TIT, pressures,
compressor inlet T, recuperator effectiveness, etc.).
"""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path

from tespy_sco2_recuperated_brayton import CycleInputs, _solve_cycle

TARGET_NET_KW = 10_000.0
TOL_KW = 5.0
MAX_ITER = 12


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


def size_for_target(case: CycleInputs) -> tuple[CycleInputs, tuple]:
    solved = _solve_cycle(case)
    _net, comp, _r, _h, turb, _c, _conn = solved
    w_net_kw = -float(turb.P.val) - float(comp.P.val)
    specific = w_net_kw / case.m_dot_kg_s
    for _ in range(MAX_ITER):
        case = replace(case, m_dot_kg_s=TARGET_NET_KW / specific)
        solved = _solve_cycle(case)
        _net, comp, _r, _h, turb, _c, _conn = solved
        w_net_kw = -float(turb.P.val) - float(comp.P.val)
        specific = w_net_kw / case.m_dot_kg_s
        if abs(w_net_kw - TARGET_NET_KW) <= TOL_KW:
            return case, solved
    return case, solved


def main() -> None:
    print(f"Sizing for {TARGET_NET_KW/1000:.1f} MW net...")
    case, solved = size_for_target(base_inputs())
    network, compressor, recuperator, heater, turbine, _cooler, connections = solved

    # Pull every quantity the cost workbook needs.
    c4 = connections[3]   # turbine inlet
    c5 = connections[4]   # recuperator hot inlet
    c6 = connections[5]   # cooler hot inlet
    c7 = connections[6]   # cooler outlet

    w_comp_w = abs(float(compressor.P.val_SI))
    w_turb_w = abs(float(turbine.P.val_SI))
    w_net_w = w_turb_w - w_comp_w
    q_main_w = abs(float(heater.Q.val_SI))
    q_cool_w = abs(float(c6.m.val_SI) * (float(c7.h.val_SI) - float(c6.h.val_SI)))
    ua_rec_wk = float(recuperator.kA.val_SI)
    t_turb_in_c = float(c4.T.val)
    t_rec_hot_in_c = float(c5.T.val)
    t_cool_co2_in_c = float(c6.T.val)
    t_cool_co2_out_c = float(c7.T.val)

    cycle = {
        "design_point": {
            "target_net_power_kW": TARGET_NET_KW / 1000.0,
            "p_high_bar": case.p_high_bar,
            "p_low_bar": case.p_low_bar,
            "t_comp_in_C": case.t_comp_in_C,
            "t_turb_in_C": case.t_turb_in_C,
            "eta_comp": case.eta_comp,
            "eta_turb": case.eta_turb,
            "recup_eff_max": case.recup_eff_max,
            "turbine_cost_model": case.turbine_cost_model,
            "hot_source_inlet_C": case.hot_source_inlet_C,
        },
        "results": {
            "m_dot_kg_s": case.m_dot_kg_s,
            "W_comp_shaft_W": w_comp_w,
            "W_turb_shaft_W": w_turb_w,
            "W_net_W": w_net_w,
            "Q_main_W": q_main_w,
            "Q_cool_W": q_cool_w,
            "UA_recuperator_W_per_K": ua_rec_wk,
            "T_turb_in_C": t_turb_in_c,
            "T_rec_hot_in_C": t_rec_hot_in_c,
            "T_cool_co2_in_C": t_cool_co2_in_c,
            "T_cool_co2_out_C": t_cool_co2_out_c,
            "thermal_efficiency": w_net_w / q_main_w if q_main_w > 0 else None,
        },
        "cost_defaults": {
            "main_hx_lmtd_C": case.main_hx_lmtd_C,
            "main_hx_f_based_usd_per_wk": case.main_hx_f_based_usd_per_wk,
            "main_hx_use_size_factor": case.main_hx_use_size_factor,
            "main_hx_temp_break_C": case.main_hx_temp_break_C,
            "main_hx_temp_multiplier_above_break": case.main_hx_temp_multiplier_above_break,
            "recuperator_cost_coeff": case.recuperator_cost_coeff,
            "compressor_cost_override_usd": case.compressor_cost_override_usd,
            "cooler_air_inlet_C": case.cooler_air_inlet_C,
            "cooler_air_temp_rise_frac_of_co2_drop": case.cooler_air_temp_rise_frac_of_co2_drop,
            "main_hx_install_material_frac": case.main_hx_install_material_frac,
            "main_hx_install_labor_frac": case.main_hx_install_labor_frac,
            "recuperator_install_material_frac": case.recuperator_install_material_frac,
            "recuperator_install_labor_frac": case.recuperator_install_labor_frac,
            "direct_air_cooler_install_material_frac": case.direct_air_cooler_install_material_frac,
            "direct_air_cooler_install_labor_frac": case.direct_air_cooler_install_labor_frac,
            "compressor_install_material_frac": case.compressor_install_material_frac,
            "compressor_install_labor_frac": case.compressor_install_labor_frac,
            "turbine_install_material_frac": case.turbine_install_material_frac,
            "turbine_install_labor_frac": case.turbine_install_labor_frac,
            "valve_support_frac_of_turbomachinery": case.valve_support_frac_of_turbomachinery,
            "piping_frac_of_total_cost_default": case.piping_frac_of_total_cost_default,
            "piping_frac_of_total_cost_low": case.piping_frac_of_total_cost_low,
            "piping_frac_of_total_cost_high": case.piping_frac_of_total_cost_high,
        },
    }

    out_path = Path("cycle_data.json")
    out_path.write_text(json.dumps(cycle, indent=2), encoding="utf-8")
    print(f"Wrote {out_path}")
    print(
        f"m_dot={case.m_dot_kg_s:.3f} kg/s, "
        f"W_net={w_net_w/1e3:.3f} kW, "
        f"Q_main={q_main_w/1e3:.3f} kW, "
        f"Q_cool={q_cool_w/1e3:.3f} kW, "
        f"UA_rec={ua_rec_wk:,.0f} W/K, "
        f"eta_th={(w_net_w/q_main_w)*100:.2f}%"
    )


if __name__ == "__main__":
    main()
