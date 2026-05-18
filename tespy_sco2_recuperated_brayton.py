#!/usr/bin/env python3
"""
TESPy sCO2 recuperated Brayton cycle (single recuperator).

Topology:
compressor -> recuperator (cold side) -> heater -> turbine
-> recuperator (hot side) -> air cooler -> compressor
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
import os
import math

_TESPY_CACHE_HOME = Path(os.getenv("TESPY_CACHE_HOME", Path.cwd() / ".tespy_cache"))
_TESPY_CACHE_HOME.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(_TESPY_CACHE_HOME)
os.environ.setdefault("MPLCONFIGDIR", str(_TESPY_CACHE_HOME / "mpl"))

import matplotlib.pyplot as plt

try:
    from tespy.networks import Network
    from tespy.components import (
        CycleCloser,
        Compressor,
        HeatExchanger,
        SimpleHeatExchanger,
        Turbine,
    )
    from tespy.connections import Connection
    from tespy.tools import get_plotting_data
except ImportError as exc:  # pragma: no cover
    raise SystemExit("TESPy is required. Install with `pip install tespy`.") from exc

try:
    from fluprodia import FluidPropertyDiagram
    HAS_FLUPRODIA = True
except ImportError:
    FluidPropertyDiagram = None
    HAS_FLUPRODIA = False


BAR_TO_PA = 1e5
KELVIN_OFFSET = 273.15
PRIMARY_HX_UA_POINTS_W_PER_K = [5.0e3, 3.0e4, 1.0e5, 3.0e5, 1.0e6]
PRIMARY_HX_F_STAR_POINTS = [1.9, 1.3, 1.1, 1.0, 1.0]


@dataclass
class CycleInputs:
    m_dot_kg_s: float = 90.0
    p_low_bar: float = 80.0
    p_high_bar: float = 240.0
    t_comp_in_C: float = 45.0
    t_turb_in_C: float = 700.0
    eta_comp: float = 0.85
    eta_turb: float = 0.90
    heater_pr: float = 0.99
    cooler_pr: float = 0.99
    recup_pr_hot: float = 0.98
    recup_pr_cold: float = 0.98
    # Recuperator specification:
    # - Set recup_eff_max to a value in (0, 1] to use effectiveness as design input.
    # - Keep recup_eff_max=None to use recup_ttd_l_C as before.
    recup_eff_max: float | None = None
    recup_ttd_l_C: float = 15.0
    export_ts_diagram: bool = True
    ts_diagram_path: str = "Images/sco2_recuperated_cycle_ts.png"
    ts_reference_connection: str = "1_comp_in"
    report_component_costs: bool = True

    # Main heat exchanger cost model (from Sandia report, 2019; 2017 USD).
    # Cost_main = F_based * F* * UA_main * f_temp
    # UA_main = Q_main / LMTD_main
    main_hx_lmtd_C: float = 22.0
    main_hx_f_based_usd_per_wk: float = 3.0
    main_hx_use_size_factor: bool = True
    main_hx_temp_break_C: float = 600.0
    main_hx_temp_multiplier_above_break: float = 1.25

    # Recuperator cost coefficient (Source [9] Eq. 10-11).
    # Cost_rec = recuperator_cost_coeff * UA_rec^0.7544 * f_temp
    # Lower this to model AM/printed recuperator cost reductions.
    recuperator_cost_coeff: float = 49.45

    # Optional override for compressor cost (USD, 2017). Use when the project
    # bypasses the Source [9] IG-centrifugal correlation (e.g., in-house design
    # machined from stainless stock). When None, the correlation is used.
    compressor_cost_override_usd: float | None = None

    # Installed-cost (BEC-style) factors from Source [9] and report guidance.
    main_hx_install_material_frac: float = 0.08
    main_hx_install_labor_frac: float = 0.12
    recuperator_install_material_frac: float = 0.02
    recuperator_install_labor_frac: float = 0.03
    direct_air_cooler_install_material_frac: float = 0.08
    direct_air_cooler_install_labor_frac: float = 0.12
    compressor_install_material_frac: float = 0.08
    compressor_install_labor_frac: float = 0.12
    turbine_install_material_frac: float = 0.08
    turbine_install_labor_frac: float = 0.12

    # Valve/support proxy: report suggests turbomachinery support equipment
    # (including stop/control valves, generator, etc.) is ~10% of other
    # component costs. We use this as a first-cut valve/support allowance.
    valve_support_frac_of_turbomachinery: float = 0.10

    # Piping allowance guidance from Source [9]: piping may be 5-20% of sCO2
    # power-block cost. Use a default and also track low/high bounds.
    piping_frac_of_total_cost_default: float = 0.10
    piping_frac_of_total_cost_low: float = 0.05
    piping_frac_of_total_cost_high: float = 0.20

    # Source [9] model choices for turbomachinery.
    # Compressor is fixed to centrifugal IG correlation (Eq. 20).
    # Turbine: "axial" (Eq. 17) or "radial" (Eq. 15).
    turbine_cost_model: str = "axial"

    # Direct air cooler UA estimate assumptions.
    # Source [9] provides cost vs UA, but this simple TESPy model is one-sided,
    # so we approximate cooler UA from Q/LMTD using an air temperature rise rule.
    cooler_air_inlet_C: float = 25.0
    cooler_air_temp_rise_frac_of_co2_drop: float = 0.5

    # Main-HX effectiveness sweep plotting defaults.
    hot_source_inlet_C: float = 450.0
    incumbent_main_hx_eff_min: float = 0.85
    incumbent_main_hx_eff_max: float = 0.95
    run_main_hx_effectiveness_sweep: bool = False
    main_hx_sweep_eff_min: float = 0.70
    main_hx_sweep_eff_max: float = 0.98
    main_hx_sweep_num_points: int = 17
    main_hx_sweep_output_path: str = "Images/main_hx_effectiveness_sweep.png"
    main_hx_sweep_turb_temp_output_path: str | None = None

    # Ambient-temperature sweep defaults (direct air cooler inlet temperature).
    # This sweep keeps hot_source_inlet_C constant and keeps main-HX effectiveness
    # fixed while allowing compressor inlet and turbine inlet temperatures to shift.
    run_ambient_temperature_sweep: bool = False
    ambient_sweep_min_C: float = 25.0
    ambient_sweep_max_C: float = 45.0
    ambient_sweep_num_points: int = 9
    ambient_sweep_output_path: str = "Images/ambient_temperature_sweep.png"
    ambient_sweep_comp_inlet_approach_C: float | None = None
    ambient_sweep_main_hx_effectiveness: float | None = None


def build_network(inputs: CycleInputs):
    nw = Network(iterinfo=False)
    nw.units.set_defaults(
        pressure="bar",
        temperature="degC",
        enthalpy="kJ/kg",
        mass_flow="kg/s",
        power="kW",
        heat="kW",
    )

    compressor = Compressor("compressor")
    recuperator = HeatExchanger("recuperator")
    heater = SimpleHeatExchanger("heater")
    turbine = Turbine("turbine")
    air_cooler = SimpleHeatExchanger("air_cooler")
    cycle_closer = CycleCloser("cycle_closer")

    # Order:
    # compressor -> recuperator(cold side) -> heater -> turbine
    # -> recuperator(hot side) -> air cooler -> compressor
    c1 = Connection(cycle_closer, "out1", compressor, "in1", label="1_comp_in")
    c2 = Connection(compressor, "out1", recuperator, "in2", label="2_recup_cold_in")
    c3 = Connection(recuperator, "out2", heater, "in1", label="3_heater_in")
    c4 = Connection(heater, "out1", turbine, "in1", label="4_turb_in")
    c5 = Connection(turbine, "out1", recuperator, "in1", label="5_recup_hot_in")
    c6 = Connection(recuperator, "out1", air_cooler, "in1", label="6_cooler_in")
    c7 = Connection(air_cooler, "out1", cycle_closer, "in1", label="7_cooler_out")
    nw.add_conns(c1, c2, c3, c4, c5, c6, c7)

    c1.set_attr(
        fluid={"CO2": 1},
        m=inputs.m_dot_kg_s,
        p=inputs.p_low_bar,
        T=inputs.t_comp_in_C,
    )
    c2.set_attr(p=inputs.p_high_bar)
    c4.set_attr(T=inputs.t_turb_in_C)

    compressor.set_attr(eta_s=inputs.eta_comp)
    turbine.set_attr(eta_s=inputs.eta_turb)
    heater.set_attr(pr=inputs.heater_pr)
    air_cooler.set_attr(pr=inputs.cooler_pr)
    recup_attr = {
        "pr1": inputs.recup_pr_hot,
        "pr2": inputs.recup_pr_cold,
    }
    if inputs.recup_eff_max is None:
        recup_attr["ttd_l"] = inputs.recup_ttd_l_C
    else:
        if not (0.0 < inputs.recup_eff_max <= 1.0):
            raise ValueError("recup_eff_max must be in the interval (0, 1].")
        recup_attr["eff_max"] = inputs.recup_eff_max
    recuperator.set_attr(**recup_attr)

    return nw, compressor, recuperator, heater, turbine, air_cooler, [c1, c2, c3, c4, c5, c6, c7]


def _solve_cycle(case: CycleInputs):
    (
        network,
        compressor,
        recuperator,
        heater,
        turbine,
        air_cooler,
        connections,
    ) = build_network(case)
    network.solve("design")
    if not network.converged:
        raise RuntimeError("TESPy did not converge for the selected design inputs.")
    return network, compressor, recuperator, heater, turbine, air_cooler, connections


def _solve_for_main_hx_effectiveness(
    base_case: CycleInputs,
    main_hx_effectiveness: float,
    max_iter: int = 10,
    tol_turb_in_C: float = 0.1,
):
    if not (0.0 < main_hx_effectiveness < 1.0):
        raise ValueError("main_hx_effectiveness must be in the interval (0, 1).")

    t_turb_target = base_case.t_turb_in_C
    final_case = replace(base_case)
    solved = None

    for _ in range(max_iter):
        iter_case = replace(final_case, t_turb_in_C=t_turb_target)
        solved = _solve_cycle(iter_case)
        network, compressor, recuperator, heater, turbine, air_cooler, connections = solved

        t_heater_in_c = float(connections[2].T.val)   # recuperator cold outlet
        t_hot_source_c = float(iter_case.hot_source_inlet_C)
        denom = t_hot_source_c - t_heater_in_c
        if denom <= 0.0:
            raise RuntimeError(
                "hot_source_inlet_C must be greater than heater inlet temperature "
                "for effectiveness-based sweep."
            )

        t_turb_next = t_heater_in_c + main_hx_effectiveness * denom
        t_turb_next = min(t_turb_next, t_hot_source_c - 1e-3)

        if abs(t_turb_next - t_turb_target) <= tol_turb_in_C:
            final_case = replace(iter_case, t_turb_in_C=t_turb_next)
            solved = _solve_cycle(final_case)
            network, compressor, recuperator, heater, turbine, air_cooler, connections = solved
            t_heater_in_c = float(connections[2].T.val)
            t_heater_out_c = float(connections[3].T.val)
            eff_actual = (t_heater_out_c - t_heater_in_c) / (
                t_hot_source_c - t_heater_in_c
            )
            return final_case, eff_actual, solved

        t_turb_target = t_turb_next
        final_case = iter_case

    if solved is None:
        raise RuntimeError("Main-HX effectiveness solve did not start.")

    network, compressor, recuperator, heater, turbine, air_cooler, connections = solved
    t_heater_in_c = float(connections[2].T.val)
    t_heater_out_c = float(connections[3].T.val)
    eff_actual = (t_heater_out_c - t_heater_in_c) / (
        final_case.hot_source_inlet_C - t_heater_in_c
    )
    return final_case, eff_actual, solved


def print_station_table(connections):
    print("\nStation predictions")
    print(
        f"{'Label':<16}{'m (kg/s)':>10}{'p (bar)':>12}{'T (C)':>10}"
        f"{'h (kJ/kg)':>14}{'s (kJ/kg/K)':>14}"
    )
    print("-" * 76)
    for c in connections:
        m = float(c.m.val_SI)
        p_bar = float(c.p.val_SI) / BAR_TO_PA
        t_c = float(c.T.val_SI) - KELVIN_OFFSET
        h_kjkg = float(c.h.val_SI) / 1000.0
        s_kjkgk = float(c.s.val_SI) / 1000.0
        print(
            f"{c.label:<16}{m:10.3f}{p_bar:12.3f}{t_c:10.2f}"
            f"{h_kjkg:14.3f}{s_kjkgk:14.4f}"
        )


def print_cycle_summary(case: CycleInputs, compressor, recuperator, heater, turbine):
    w_comp_kW = float(compressor.P.val)
    w_turb_kW = -float(turbine.P.val)
    w_net_kW = w_turb_kW - w_comp_kW
    q_in_kW = float(heater.Q.val)
    q_recup_kW = abs(float(recuperator.Q.val))
    eta_th = w_net_kW / q_in_kW if q_in_kW > 0 else float("nan")

    print("\nCycle summary")
    print(f"Compressor power input:   {w_comp_kW:10.2f} kW")
    print(f"Turbine power output:     {w_turb_kW:10.2f} kW")
    print(f"Net cycle power output:   {w_net_kW:10.2f} kW")
    print(f"External heater duty:     {q_in_kW:10.2f} kW")
    print(f"Recuperator heat transfer:{q_recup_kW:10.2f} kW")
    print(f"Thermal efficiency:       {eta_th:10.4f} (-)")
    if case.recup_eff_max is None:
        print(f"Recuperator design spec:  ttd_l = {case.recup_ttd_l_C:.2f} C")
    else:
        print(f"Recuperator design spec:  eff_max = {case.recup_eff_max:.3f} (-)")
    print(
        "Recuperator actuals:      "
        f"eff_hot={recuperator.eff_hot.val:.4f}, "
        f"eff_cold={recuperator.eff_cold.val:.4f}, "
        f"eff_max={recuperator.eff_max.val:.4f}"
    )
    print(
        "Recuperator terminal dT:  "
        f"ttd_u={recuperator.ttd_u.val:.2f} C, "
        f"ttd_l={recuperator.ttd_l.val:.2f} C"
    )


def _log_interp(x: float, xp: list[float], fp: list[float]) -> float:
    if x <= xp[0]:
        return fp[0]
    if x >= xp[-1]:
        return fp[-1]
    lx = math.log10(x)
    for idx in range(len(xp) - 1):
        if xp[idx] <= x <= xp[idx + 1]:
            lx1 = math.log10(xp[idx])
            lx2 = math.log10(xp[idx + 1])
            f1 = fp[idx]
            f2 = fp[idx + 1]
            frac = (lx - lx1) / (lx2 - lx1)
            return f1 + frac * (f2 - f1)
    return fp[-1]


def _lmtd(delta_t_1: float, delta_t_2: float) -> float:
    if delta_t_1 <= 0.0 or delta_t_2 <= 0.0:
        raise ValueError(
            f"LMTD requires positive terminal differences, got "
            f"dT1={delta_t_1:.4f}, dT2={delta_t_2:.4f}."
        )
    if math.isclose(delta_t_1, delta_t_2, rel_tol=1e-12, abs_tol=1e-12):
        return delta_t_1
    return (delta_t_1 - delta_t_2) / math.log(delta_t_1 / delta_t_2)


def calculate_component_costs(
    case: CycleInputs,
    compressor,
    recuperator,
    heater,
    turbine,
    connections,
) -> dict:
    # Reference states from solved network connections.
    c4 = connections[3]  # turbine inlet
    c5 = connections[4]  # recuperator hot inlet
    c6 = connections[5]  # cooler inlet (CO2 side)
    c7 = connections[6]  # cooler outlet (CO2 side)

    notes: list[str] = []

    # -----------------------------
    # Main heat exchanger (original report model)
    # -----------------------------
    q_main_w = abs(float(heater.Q.val_SI))
    ua_main_wk = q_main_w / case.main_hx_lmtd_C
    f_star_main = 1.0
    if case.main_hx_use_size_factor:
        f_star_main = _log_interp(
            ua_main_wk, PRIMARY_HX_UA_POINTS_W_PER_K, PRIMARY_HX_F_STAR_POINTS
        )
    f_temp_main = (
        case.main_hx_temp_multiplier_above_break
        if case.t_turb_in_C > case.main_hx_temp_break_C
        else 1.0
    )
    cost_main_usd_2017 = (
        case.main_hx_f_based_usd_per_wk * f_star_main * ua_main_wk * f_temp_main
    )

    # -----------------------------
    # Recuperator (Source [9], Eq. 10-11)
    # -----------------------------
    ua_rec_wk = float(recuperator.kA.val_SI)
    t_rec_hot_in_c = float(c5.T.val)
    if t_rec_hot_in_c < 550.0:
        f_temp_rec = 1.0
    else:
        f_temp_rec = 1.0 + 0.02141 * (t_rec_hot_in_c - 550.0)
    cost_rec_usd_2017 = case.recuperator_cost_coeff * (ua_rec_wk ** 0.7544) * f_temp_rec
    if not (1.6e5 <= ua_rec_wk <= 2.15e8):
        notes.append(
            "Recuperator UA is outside Source [9] validity range "
            "(1.6e5 to 2.15e8 W/K)."
        )

    # -----------------------------
    # Direct air cooler (Source [9], Eq. 13)
    # -----------------------------
    q_cool_w = abs(float(c6.m.val_SI) * (float(c7.h.val_SI) - float(c6.h.val_SI)))
    t_co2_in_c = float(c6.T.val)
    t_co2_out_c = float(c7.T.val)
    t_air_in_c = case.cooler_air_inlet_C
    dT_co2 = t_co2_in_c - t_co2_out_c
    t_air_out_c = t_air_in_c + case.cooler_air_temp_rise_frac_of_co2_drop * dT_co2
    if t_air_out_c >= t_co2_in_c:
        t_air_out_c = t_co2_in_c - 1e-3
        notes.append(
            "Adjusted direct-air-cooler outlet air temperature to keep positive "
            "terminal temperature difference."
        )

    ua_cool_wk = float("nan")
    cost_cool_usd_2017 = float("nan")
    try:
        dt1 = t_co2_in_c - t_air_out_c
        dt2 = t_co2_out_c - t_air_in_c
        lmtd_cool = _lmtd(dt1, dt2)
        ua_cool_wk = q_cool_w / lmtd_cool
        cost_cool_usd_2017 = 32.88 * (ua_cool_wk ** 0.75)
        if not (8.6e5 <= ua_cool_wk <= 7.5e7):
            notes.append(
                "Direct air cooler UA is outside Source [9] validity range "
                "(8.6e5 to 7.5e7 W/K)."
            )
    except ValueError as exc:
        notes.append(f"Direct air cooler UA could not be estimated from LMTD: {exc}")

    # -----------------------------
    # Compressor (Source [9], Eq. 20, IG centrifugal) or user override
    # -----------------------------
    w_comp_mw = abs(float(compressor.P.val_SI)) / 1e6
    if case.compressor_cost_override_usd is not None:
        cost_comp_usd_2017 = float(case.compressor_cost_override_usd)
        comp_basis_txt = (
            f"User override: W_sh={w_comp_mw:.4f} MW, "
            f"cost={cost_comp_usd_2017:,.0f} USD"
        )
    else:
        cost_comp_usd_2017 = 1_230_000.0 * (w_comp_mw ** 0.3992)
        comp_basis_txt = f"IG centrifugal: W_sh={w_comp_mw:.4f} MW"
        if not (1.5 <= w_comp_mw <= 200.0):
            notes.append(
                "Compressor shaft power is outside Source [9] IG validity range "
                "(1.5 to 200 MWsh)."
            )

    # -----------------------------
    # Turbine (Source [9], Eq. 15/16 or Eq. 17/18)
    # -----------------------------
    turb_model = case.turbine_cost_model.lower()
    w_turb_mw = abs(float(turbine.P.val_SI)) / 1e6
    t_turb_in_c = float(c4.T.val)
    cost_turb_usd_2017 = float("nan")
    turb_basis_txt = ""
    if turb_model == "axial":
        if t_turb_in_c < 550.0:
            f_temp_turb = 1.0
        else:
            f_temp_turb = 1.0 + 1.106e-4 * ((t_turb_in_c - 550.0) ** 2)
        cost_turb_usd_2017 = 182_600.0 * (w_turb_mw ** 0.5561) * f_temp_turb
        turb_basis_txt = f"Axial turbine: W_sh={w_turb_mw:.4f} MW, fT={f_temp_turb:.4f}"
        if not (10.0 <= w_turb_mw <= 750.0):
            notes.append(
                "Turbine shaft power is outside Source [9] axial validity range "
                "(10 to 750 MWsh)."
            )
    elif turb_model == "radial":
        if t_turb_in_c < 550.0:
            f_temp_turb = 1.0
        else:
            f_temp_turb = 1.0 + 1.137e-5 * ((t_turb_in_c - 550.0) ** 2)
        cost_turb_usd_2017 = 406_200.0 * (w_turb_mw ** 0.8) * f_temp_turb
        turb_basis_txt = f"Radial turbine: W_sh={w_turb_mw:.4f} MW, fT={f_temp_turb:.4f}"
        if not (8.0 <= w_turb_mw <= 35.0):
            notes.append(
                "Turbine shaft power is outside Source [9] radial validity range "
                "(8 to 35 MWsh)."
            )
    else:
        notes.append(
            f"Unsupported turbine_cost_model='{case.turbine_cost_model}', "
            "expected 'axial' or 'radial'."
        )

    # Aggregate (equipment-only)
    cost_total_usd_2017 = (
        cost_main_usd_2017
        + cost_rec_usd_2017
        + cost_cool_usd_2017
        + cost_comp_usd_2017
        + cost_turb_usd_2017
    )

    # Installed-cost estimates (BEC-style for selected components).
    installed_main_usd_2017 = cost_main_usd_2017 * (
        1.0 + case.main_hx_install_material_frac + case.main_hx_install_labor_frac
    )
    installed_rec_usd_2017 = cost_rec_usd_2017 * (
        1.0 + case.recuperator_install_material_frac + case.recuperator_install_labor_frac
    )
    installed_cool_usd_2017 = cost_cool_usd_2017 * (
        1.0
        + case.direct_air_cooler_install_material_frac
        + case.direct_air_cooler_install_labor_frac
    )
    installed_comp_usd_2017 = cost_comp_usd_2017 * (
        1.0 + case.compressor_install_material_frac + case.compressor_install_labor_frac
    )
    installed_turb_usd_2017 = cost_turb_usd_2017 * (
        1.0 + case.turbine_install_material_frac + case.turbine_install_labor_frac
    )
    installed_subtotal_no_aux_usd_2017 = (
        installed_main_usd_2017
        + installed_rec_usd_2017
        + installed_cool_usd_2017
        + installed_comp_usd_2017
        + installed_turb_usd_2017
    )

    # Valve/support proxy (equipment + installed) based on turbomachinery cost.
    turbomachinery_equipment_usd_2017 = cost_comp_usd_2017 + cost_turb_usd_2017
    valve_support_equipment_usd_2017 = (
        case.valve_support_frac_of_turbomachinery * turbomachinery_equipment_usd_2017
    )
    notes.append(
        "No direct valve-only correlation in Source [9]; valve/support cost is "
        "estimated as a fraction of turbomachinery cost."
    )
    valve_support_installed_usd_2017 = valve_support_equipment_usd_2017 * (
        1.0 + case.turbine_install_material_frac + case.turbine_install_labor_frac
    )

    base_erected_no_piping_usd_2017 = (
        installed_subtotal_no_aux_usd_2017 + valve_support_installed_usd_2017
    )

    def _add_piping_from_fraction(fraction_of_total: float) -> tuple[float, float]:
        if not (0.0 <= fraction_of_total < 1.0):
            raise ValueError(
                "piping fraction of total cost must be in [0, 1). "
                f"Got {fraction_of_total}."
            )
        if math.isclose(fraction_of_total, 1.0):
            raise ValueError("piping fraction of total cost cannot equal 1.")
        total_with_piping = base_erected_no_piping_usd_2017 / (1.0 - fraction_of_total)
        piping_allowance = total_with_piping - base_erected_no_piping_usd_2017
        return total_with_piping, piping_allowance

    erected_total_default_usd_2017, piping_allowance_default_usd_2017 = _add_piping_from_fraction(
        case.piping_frac_of_total_cost_default
    )
    erected_total_low_usd_2017, piping_allowance_low_usd_2017 = _add_piping_from_fraction(
        case.piping_frac_of_total_cost_low
    )
    erected_total_high_usd_2017, piping_allowance_high_usd_2017 = _add_piping_from_fraction(
        case.piping_frac_of_total_cost_high
    )
    notes.append(
        "No explicit piping cost correlation is given in provided documents; "
        "piping is estimated via power-block cost fraction guidance."
    )

    if case.piping_frac_of_total_cost_low > case.piping_frac_of_total_cost_high:
        notes.append(
            "piping_frac_of_total_cost_low is greater than high; low/high totals may look inverted."
        )

    w_net_kw = -float(turbine.P.val) - float(compressor.P.val)
    cost_per_kw_net = (
        cost_total_usd_2017 / w_net_kw if (w_net_kw > 0 and math.isfinite(cost_total_usd_2017)) else float("nan")
    )
    erected_default_per_kw_net = (
        erected_total_default_usd_2017 / w_net_kw
        if (w_net_kw > 0 and math.isfinite(erected_total_default_usd_2017))
        else float("nan")
    )

    return {
        "main_hx_cost_usd_2017": cost_main_usd_2017,
        "main_hx_ua_wk": ua_main_wk,
        "main_hx_f_star": f_star_main,
        "main_hx_f_temp": f_temp_main,
        "recuperator_cost_usd_2017": cost_rec_usd_2017,
        "recuperator_ua_wk": ua_rec_wk,
        "cooler_cost_usd_2017": cost_cool_usd_2017,
        "cooler_ua_wk": ua_cool_wk,
        "compressor_cost_usd_2017": cost_comp_usd_2017,
        "compressor_basis": comp_basis_txt,
        "turbine_cost_usd_2017": cost_turb_usd_2017,
        "turbine_basis": turb_basis_txt,
        "total_cost_usd_2017": cost_total_usd_2017,
        "specific_cost_usd_per_kw_net": cost_per_kw_net,
        "installed_main_hx_usd_2017": installed_main_usd_2017,
        "installed_recuperator_usd_2017": installed_rec_usd_2017,
        "installed_direct_air_cooler_usd_2017": installed_cool_usd_2017,
        "installed_compressor_usd_2017": installed_comp_usd_2017,
        "installed_turbine_usd_2017": installed_turb_usd_2017,
        "installed_subtotal_no_aux_usd_2017": installed_subtotal_no_aux_usd_2017,
        "valve_support_equipment_usd_2017": valve_support_equipment_usd_2017,
        "valve_support_installed_usd_2017": valve_support_installed_usd_2017,
        "base_erected_no_piping_usd_2017": base_erected_no_piping_usd_2017,
        "piping_allowance_default_usd_2017": piping_allowance_default_usd_2017,
        "piping_allowance_low_usd_2017": piping_allowance_low_usd_2017,
        "piping_allowance_high_usd_2017": piping_allowance_high_usd_2017,
        "erected_total_default_usd_2017": erected_total_default_usd_2017,
        "erected_total_low_usd_2017": erected_total_low_usd_2017,
        "erected_total_high_usd_2017": erected_total_high_usd_2017,
        "erected_default_usd_per_kw_net": erected_default_per_kw_net,
        "notes": notes,
    }


def print_component_cost_summary(
    case: CycleInputs,
    compressor,
    recuperator,
    heater,
    turbine,
    connections,
) -> tuple[float, float, float, float]:
    costs = calculate_component_costs(
        case=case,
        compressor=compressor,
        recuperator=recuperator,
        heater=heater,
        turbine=turbine,
        connections=connections,
    )

    print("\nComponent equipment costs (2017 USD)")
    print(f"Main HX cost (orig report): {costs['main_hx_cost_usd_2017']:12,.0f} $")
    print(f"  Main HX UA estimate:      {costs['main_hx_ua_wk']:12,.0f} W/K")
    print(
        "  Main HX factors:          "
        f"F*={costs['main_hx_f_star']:.3f}, fT={costs['main_hx_f_temp']:.3f}"
    )
    print(f"Recuperator cost (Source9): {costs['recuperator_cost_usd_2017']:12,.0f} $")
    print(f"  Recuperator UA (TESPy):   {costs['recuperator_ua_wk']:12,.0f} W/K")
    print(f"Direct air cooler cost:     {costs['cooler_cost_usd_2017']:12,.0f} $")
    if math.isfinite(costs["cooler_ua_wk"]):
        print(f"  Cooler UA estimate:       {costs['cooler_ua_wk']:12,.0f} W/K")
    print(f"Compressor cost:            {costs['compressor_cost_usd_2017']:12,.0f} $")
    if costs["compressor_basis"]:
        print(f"  Compressor basis:         {costs['compressor_basis']}")
    print(f"Turbine cost:               {costs['turbine_cost_usd_2017']:12,.0f} $")
    if costs["turbine_basis"]:
        print(f"  Turbine basis:            {costs['turbine_basis']}")
    print(f"Total selected components:  {costs['total_cost_usd_2017']:12,.0f} $")
    if math.isfinite(costs["specific_cost_usd_per_kw_net"]):
        print(
            "Specific cost (per net kW): "
            f"{costs['specific_cost_usd_per_kw_net']:12,.1f} $/kW"
        )

    print("\nInstalled / erected estimate (2017 USD)")
    print(
        "Installed subtotal "
        f"(HXs + compressor + turbine): {costs['installed_subtotal_no_aux_usd_2017']:12,.0f} $"
    )
    print(
        "Valve/support proxy (installed): "
        f"{costs['valve_support_installed_usd_2017']:12,.0f} $"
    )
    print(
        "Base erected cost (no piping):   "
        f"{costs['base_erected_no_piping_usd_2017']:12,.0f} $"
    )
    print(
        "Piping allowance (default):      "
        f"{costs['piping_allowance_default_usd_2017']:12,.0f} $ "
        f"({100*case.piping_frac_of_total_cost_default:.1f}% of total)"
    )
    print(
        "Estimated total erected cost:    "
        f"{costs['erected_total_default_usd_2017']:12,.0f} $"
    )
    print(
        "Erected cost range (low-high):   "
        f"{costs['erected_total_low_usd_2017']:,.0f} $ "
        f"to {costs['erected_total_high_usd_2017']:,.0f} $"
    )
    if math.isfinite(costs["erected_default_usd_per_kw_net"]):
        print(
            "Erected specific cost:           "
            f"{costs['erected_default_usd_per_kw_net']:12,.1f} $/kW-net"
        )
    if costs["notes"]:
        print("\nCost model notes")
        for note in costs["notes"]:
            print(f"- {note}")

    return (
        costs["total_cost_usd_2017"],
        costs["specific_cost_usd_per_kw_net"],
        costs["erected_total_default_usd_2017"],
        costs["erected_default_usd_per_kw_net"],
    )


def plot_main_hx_efficiency_cost_sweep(
    base_inputs: CycleInputs | None = None,
    eff_min: float = 0.70,
    eff_max: float = 0.98,
    num_points: int = 17,
    output_path: str = "Images/main_hx_effectiveness_sweep.png",
    turb_temp_output_path: str | None = None,
) -> None:
    if num_points < 2:
        raise ValueError("num_points must be >= 2.")
    if not (0.0 < eff_min < eff_max < 1.0):
        raise ValueError("Require 0 < eff_min < eff_max < 1 for effectiveness sweep.")

    base = base_inputs or CycleInputs()
    # Keep sweep focused on numeric results, not per-point plot exports.
    sweep_case = replace(base, export_ts_diagram=False, report_component_costs=False)

    targets = [
        eff_min + i * (eff_max - eff_min) / (num_points - 1) for i in range(num_points)
    ]
    eff_actual_list: list[float] = []
    eta_list: list[float] = []
    erected_cost_list: list[float] = []
    turb_inlet_list_c: list[float] = []

    for eff_target in targets:
        try:
            final_case, eff_actual, solved = _solve_for_main_hx_effectiveness(
                sweep_case, eff_target
            )
            (
                _network,
                compressor,
                recuperator,
                heater,
                turbine,
                _air_cooler,
                connections,
            ) = solved

            w_net_kw = -float(turbine.P.val) - float(compressor.P.val)
            q_in_kw = float(heater.Q.val)
            eta_cycle = w_net_kw / q_in_kw if q_in_kw > 0 else float("nan")
            cost_data = calculate_component_costs(
                case=final_case,
                compressor=compressor,
                recuperator=recuperator,
                heater=heater,
                turbine=turbine,
                connections=connections,
            )

            eff_actual_list.append(eff_actual)
            eta_list.append(eta_cycle)
            erected_cost_list.append(float(cost_data["erected_total_default_usd_2017"]))
            turb_inlet_list_c.append(float(connections[3].T.val))
        except Exception as exc:
            print(
                f"Sweep point failed for target main-HX effectiveness {eff_target:.3f}: {exc}"
            )

    if len(eff_actual_list) < 2:
        raise RuntimeError("Insufficient valid sweep points for plotting.")

    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    fig, ax_eta = plt.subplots(figsize=(10, 6))
    ax_cost = ax_eta.twinx()

    span_min = min(base.incumbent_main_hx_eff_min, base.incumbent_main_hx_eff_max)
    span_max = max(base.incumbent_main_hx_eff_min, base.incumbent_main_hx_eff_max)
    ax_eta.axvspan(
        span_min,
        span_max,
        color="green",
        alpha=0.18,
        label="Incumbent HX effectiveness range",
    )

    eta_pct = [100.0 * x for x in eta_list]
    erected_cost_musd = [x / 1e6 for x in erected_cost_list]
    l1 = ax_eta.plot(
        eff_actual_list,
        eta_pct,
        color="tab:blue",
        marker="o",
        linewidth=2,
        label="Cycle efficiency",
    )
    l2 = ax_cost.plot(
        eff_actual_list,
        erected_cost_musd,
        color="tab:orange",
        marker="s",
        linewidth=2,
        label="Total erected cost",
    )

    ax_eta.set_xlabel("Main heat exchanger effectiveness (-)")
    ax_eta.set_ylabel("Overall thermal efficiency (%)", color="tab:blue")
    ax_cost.set_ylabel("Total erected cost (million USD)", color="tab:orange")
    ax_eta.grid(True, linestyle="--", alpha=0.5)
    ax_eta.set_title("Efficiency and Cost vs Main HX Effectiveness")

    handles = [l1[0], l2[0]]
    labels = [h.get_label() for h in handles]
    handles.append(ax_eta.patches[0])
    labels.append("Incumbent HX effectiveness range")
    ax_eta.legend(handles, labels, loc="best")

    fig.tight_layout()
    fig.savefig(out_path, dpi=220)
    plt.close(fig)
    print(f"\nSaved main-HX effectiveness sweep plot: {out_path}")

    # Optional companion plot: turbine inlet temperature vs main-HX effectiveness.
    if turb_temp_output_path is None:
        turb_temp_out = out_path.with_name(
            f"{out_path.stem}_turbine_inlet{out_path.suffix}"
        )
    else:
        turb_temp_out = Path(turb_temp_output_path)
    turb_temp_out.parent.mkdir(parents=True, exist_ok=True)

    fig_t, ax_t = plt.subplots(figsize=(10, 6))
    ax_t.axvspan(
        span_min,
        span_max,
        color="green",
        alpha=0.18,
        label="Incumbent HX effectiveness range",
    )
    ax_t.plot(
        eff_actual_list,
        turb_inlet_list_c,
        color="tab:red",
        marker="^",
        linewidth=2,
        label="Turbine inlet temperature",
    )
    ax_t.set_xlabel("Main heat exchanger effectiveness (-)")
    ax_t.set_ylabel("Turbine inlet temperature (degC)")
    ax_t.set_title("Turbine Inlet Temperature vs Main HX Effectiveness")
    ax_t.grid(True, linestyle="--", alpha=0.5)
    ax_t.legend(loc="best")
    fig_t.tight_layout()
    fig_t.savefig(turb_temp_out, dpi=220)
    plt.close(fig_t)
    print(f"Saved turbine-inlet sweep plot: {turb_temp_out}")


def plot_ambient_temperature_sweep(
    base_inputs: CycleInputs | None = None,
    ambient_min_C: float = 25.0,
    ambient_max_C: float = 45.0,
    num_points: int = 9,
    output_path: str = "Images/ambient_temperature_sweep.png",
    comp_inlet_approach_C: float | None = None,
    main_hx_effectiveness: float | None = None,
) -> None:
    if num_points < 2:
        raise ValueError("num_points must be >= 2.")
    if ambient_min_C >= ambient_max_C:
        raise ValueError("Require ambient_min_C < ambient_max_C.")

    base = base_inputs or CycleInputs()
    sweep_case = replace(base, export_ts_diagram=False, report_component_costs=False)
    sweep_notes: list[str] = []

    # If not explicitly provided, preserve the current design's compressor approach.
    if comp_inlet_approach_C is None:
        comp_inlet_approach_C = sweep_case.t_comp_in_C - sweep_case.cooler_air_inlet_C
    if comp_inlet_approach_C < 0.0:
        sweep_notes.append(
            "Compressor inlet approach was negative in base inputs; clamped to 0 C."
        )
        comp_inlet_approach_C = 0.0

    # Hold main-HX effectiveness constant across ambient conditions.
    if main_hx_effectiveness is None:
        solved_base = _solve_cycle(sweep_case)
        (
            _network_b,
            _compressor_b,
            _recuperator_b,
            _heater_b,
            _turbine_b,
            _air_cooler_b,
            conns_b,
        ) = solved_base
        t_heater_in_c = float(conns_b[2].T.val)
        t_heater_out_c = float(conns_b[3].T.val)
        denom = sweep_case.hot_source_inlet_C - t_heater_in_c
        if denom <= 0.0:
            raise RuntimeError(
                "hot_source_inlet_C must be greater than heater inlet temperature."
            )
        main_hx_effectiveness = (t_heater_out_c - t_heater_in_c) / denom

    if main_hx_effectiveness <= 0.0:
        raise ValueError("main_hx_effectiveness must be in the interval (0, 1).")
    if main_hx_effectiveness >= 1.0:
        sweep_notes.append(
            "main_hx_effectiveness reached/exceeded 1.0; clamped to 0.999 for numerical stability."
        )
        main_hx_effectiveness = 0.999

    ambient_targets = [
        ambient_min_C + i * (ambient_max_C - ambient_min_C) / (num_points - 1)
        for i in range(num_points)
    ]
    ambient_valid_c: list[float] = []
    eta_list: list[float] = []
    turb_inlet_list_c: list[float] = []

    for ambient_c in ambient_targets:
        try:
            # Let compressor inlet temperature move with ambient via fixed approach.
            t_comp_in_c = ambient_c + comp_inlet_approach_C
            point_case = replace(
                sweep_case,
                cooler_air_inlet_C=ambient_c,
                t_comp_in_C=t_comp_in_c,
            )
            _final_case, _eff_actual, solved = _solve_for_main_hx_effectiveness(
                point_case, main_hx_effectiveness
            )
            (
                _network,
                compressor,
                _recuperator,
                heater,
                turbine,
                _air_cooler,
                connections,
            ) = solved
            w_net_kw = -float(turbine.P.val) - float(compressor.P.val)
            q_in_kw = float(heater.Q.val)
            eta_cycle = w_net_kw / q_in_kw if q_in_kw > 0 else float("nan")

            ambient_valid_c.append(ambient_c)
            eta_list.append(eta_cycle)
            turb_inlet_list_c.append(float(connections[3].T.val))
        except Exception as exc:
            print(
                f"Ambient sweep point failed at ambient {ambient_c:.2f} C: {exc}"
            )

    if len(ambient_valid_c) < 2:
        raise RuntimeError("Insufficient valid ambient sweep points for plotting.")

    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    fig, ax_eta = plt.subplots(figsize=(10, 6))
    ax_turb = ax_eta.twinx()

    eta_pct = [100.0 * x for x in eta_list]
    l1 = ax_eta.plot(
        ambient_valid_c,
        eta_pct,
        color="tab:blue",
        marker="o",
        linewidth=2,
        label="Cycle efficiency",
    )
    l2 = ax_turb.plot(
        ambient_valid_c,
        turb_inlet_list_c,
        color="tab:red",
        marker="^",
        linewidth=2,
        label="Turbine inlet temperature",
    )

    ax_eta.set_xlabel("Ambient temperature at direct air cooler inlet (degC)")
    ax_eta.set_ylabel("Overall thermal efficiency (%)", color="tab:blue")
    ax_turb.set_ylabel("Turbine inlet temperature (degC)", color="tab:red")
    ax_eta.grid(True, linestyle="--", alpha=0.5)
    ax_eta.set_title("Efficiency and Turbine Inlet Temperature vs Ambient Temperature")

    handles = [l1[0], l2[0]]
    labels = [h.get_label() for h in handles]
    ax_eta.legend(handles, labels, loc="best")

    fig.tight_layout()
    fig.savefig(out_path, dpi=220)
    plt.close(fig)
    print(f"\nSaved ambient-temperature sweep plot: {out_path}")
    print(
        "Ambient sweep assumptions: "
        f"hot_source_inlet_C={sweep_case.hot_source_inlet_C:.2f} C, "
        f"main_HX_eff={main_hx_effectiveness:.4f}, "
        f"comp_inlet_approach={comp_inlet_approach_C:.2f} C."
    )
    if sweep_notes:
        print("Ambient sweep notes:")
        for note in sweep_notes:
            print(f"- {note}")


def save_ts_diagram(network, connections, output_path: str, reference_connection: str) -> None:
    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Primary cycle points from TESPy results (always available).
    labels = [c.label for c in connections]
    s_cycle = [float(c.s.val_SI) / 1000.0 for c in connections]  # kJ/(kg K)
    t_cycle = [float(c.T.val_SI) - KELVIN_OFFSET for c in connections]  # degC
    # Close loop for plotting.
    s_cycle.append(s_cycle[0])
    t_cycle.append(t_cycle[0])

    fig, ax = plt.subplots(figsize=(10, 6))

    if HAS_FLUPRODIA:
        try:
            diagram = FluidPropertyDiagram("CO2")
            # Moderate isoline density to keep render fast for script usage.
            diagram.set_unit_system(T="°C", p="MPa", h="kJ/kg", s="kJ/kgK")
            diagram.set_isolines(
                T=[0, 50, 100, 150, 200, 300, 400, 500, 600],
                p=[5, 7.5, 10, 15, 20, 25, 30],
            )
            diagram.calc_isolines()
            diagram.draw_isolines("Ts", fig=fig, ax=ax, x_min=min(s_cycle) * 0.9, x_max=max(s_cycle) * 1.1)
        except Exception:
            # If fluprodia fails for any reason, still provide a plain T-s plot.
            pass

    ax.plot(s_cycle, t_cycle, marker="o", linewidth=2, color="tab:red")
    for idx, label in enumerate(labels):
        ax.annotate(label, (s_cycle[idx], t_cycle[idx]), textcoords="offset points", xytext=(5, 5), fontsize=8)

    ax.set_title("sCO2 Recuperated Brayton Cycle (T-s)")
    ax.set_xlabel("Entropy, s [kJ/kg/K]")
    ax.set_ylabel("Temperature, T [degC]")
    ax.grid(True, linestyle="--", alpha=0.5)
    fig.tight_layout()
    fig.savefig(out_path, dpi=200)
    plt.close(fig)

    # Optional: retrieve TESPy process plotting data (for advanced postprocessing).
    # This validates that a branch can be extracted for fluprodia-based workflows.
    _ = get_plotting_data(network, reference_connection)
    print(f"\nSaved T-s diagram: {out_path}")
    if not HAS_FLUPRODIA:
        print("Note: fluprodia not installed, exported plain T-s cycle line without isolines.")


def run_design_case(inputs: CycleInputs | None = None) -> None:
    case = inputs or CycleInputs()
    (
        network,
        compressor,
        recuperator,
        heater,
        turbine,
        _air_cooler,
        connections,
    ) = build_network(case)

    network.solve("design")
    if not network.converged:
        raise RuntimeError("TESPy did not converge for the selected design inputs.")

    print_station_table(connections)
    print_cycle_summary(case, compressor, recuperator, heater, turbine)
    total_component_cost_usd_2017 = float("nan")
    specific_cost_usd_per_kw = float("nan")
    erected_total_usd_2017 = float("nan")
    erected_specific_usd_per_kw = float("nan")
    if case.report_component_costs:
        (
            total_component_cost_usd_2017,
            specific_cost_usd_per_kw,
            erected_total_usd_2017,
            erected_specific_usd_per_kw,
        ) = print_component_cost_summary(
            case=case,
            compressor=compressor,
            recuperator=recuperator,
            heater=heater,
            turbine=turbine,
            connections=connections,
        )
    w_net_kw = -float(turbine.P.val) - float(compressor.P.val)
    q_in_kw = float(heater.Q.val)
    eta_overall = w_net_kw / q_in_kw if q_in_kw > 0 else float("nan")

    print("\nFinal key results")
    if math.isfinite(total_component_cost_usd_2017):
        print(f"Net component cost (USD): {total_component_cost_usd_2017:,.0f} $")
    if math.isfinite(specific_cost_usd_per_kw):
        print(f"Net specific cost:             {specific_cost_usd_per_kw:,.1f} $/kW-net")
    if math.isfinite(erected_total_usd_2017):
        print(f"Estimated erected cost:        {erected_total_usd_2017:,.0f} $")
    if math.isfinite(erected_specific_usd_per_kw):
        print(f"Erected specific cost:         {erected_specific_usd_per_kw:,.1f} $/kW-net")
    print(f"Overall thermal efficiency:    {eta_overall:.4f} (-)")
    if case.export_ts_diagram:
        save_ts_diagram(
            network=network,
            connections=connections,
            output_path=case.ts_diagram_path,
            reference_connection=case.ts_reference_connection,
        )

    if case.run_main_hx_effectiveness_sweep:
        print("\nRunning main-HX effectiveness sweep...")
        plot_main_hx_efficiency_cost_sweep(
            base_inputs=case,
            eff_min=case.main_hx_sweep_eff_min,
            eff_max=case.main_hx_sweep_eff_max,
            num_points=case.main_hx_sweep_num_points,
            output_path=case.main_hx_sweep_output_path,
            turb_temp_output_path=case.main_hx_sweep_turb_temp_output_path,
        )

    if case.run_ambient_temperature_sweep:
        print("\nRunning ambient-temperature sweep...")
        plot_ambient_temperature_sweep(
            base_inputs=case,
            ambient_min_C=case.ambient_sweep_min_C,
            ambient_max_C=case.ambient_sweep_max_C,
            num_points=case.ambient_sweep_num_points,
            output_path=case.ambient_sweep_output_path,
            comp_inlet_approach_C=case.ambient_sweep_comp_inlet_approach_C,
            main_hx_effectiveness=case.ambient_sweep_main_hx_effectiveness,
        )


if __name__ == "__main__":
    run_design_case()
