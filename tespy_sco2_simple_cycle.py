"""
TESPy sCO2 simple closed Brayton cycle (compressor-heater-turbine-cooler).

Design target:
- Turbine inlet ~550 C and 24 MPa
- Operating speed placeholder: 30,000 RPM (for future maps)

This script builds a closed loop using CycleCloser and SimpleHeatExchangers
and solves a design point. It also includes hooks for compressor/turbine
performance maps once you have them.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import os

import Heater_Calcs as HC

_TESPY_CACHE_HOME = Path(os.getenv("TESPY_CACHE_HOME", Path.cwd() / ".tespy_cache"))
_TESPY_CACHE_HOME.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(_TESPY_CACHE_HOME)
os.environ.setdefault("MPLCONFIGDIR", str(_TESPY_CACHE_HOME / "mpl"))

try:
    from tespy.networks import Network
    from tespy.components import CycleCloser, Compressor, Turbine, SimpleHeatExchanger
    from tespy.connections import Connection
except ImportError as exc:  # pragma: no cover - runtime dependency
    raise SystemExit(
        "TESPy is required for this script. Install with `pip install tespy`."
    ) from exc

try:
    from Turbine_SizingV2 import Inputs as TurbineInputs
    from Turbine_SizingV2 import size_axial_stage, pretty_print
    HAS_TURBINE_SIZER = True
    TURBINE_SIZER_ERROR = None
except Exception as exc:  # pragma: no cover - optional dependency
    try:
        from turbine_sizingV2 import Inputs as TurbineInputs
        from turbine_sizingV2 import size_axial_stage, pretty_print
        HAS_TURBINE_SIZER = True
        TURBINE_SIZER_ERROR = None
    except Exception as exc2:
        HAS_TURBINE_SIZER = False
        TURBINE_SIZER_ERROR = exc2

MPA_TO_BAR = 10.0
BAR_TO_PA = 1e5
DEGC_TO_K = 273.15


@dataclass
class CycleInputs:
    # Primary targets
    turb_inlet_T_C: float = 550.0
    turb_inlet_p_MPa: float = 24.0
    rpm_design: float = 30000.0  # Placeholder for future compressor/turbine maps

    # Low side conditions (adjust as needed)
    comp_inlet_T_C: float = 35.0
    comp_inlet_p_MPa: float = 8.0

    # Mass flow for design point
    m_dot_kg_s: float = 0.5

    # Component efficiencies (design point)
    eta_comp: float = 0.85
    eta_turb: float = 0.90

    # Pressure ratios (pressure losses) across heater/cooler
    heater_pr: float = 0.98
    cooler_pr: float = 0.98

    # Optional map hooks (paths or identifiers for later)
    compressor_map_path: Optional[str] = None
    turbine_map_path: Optional[str] = None

    # Furnace tube sizing (1D heater model)
    run_furnace_sizing: bool = True
    furnace_mode: str = "burner"  # "burner", "furnace_temp", or "heat_flux"
    furnace_T_C: float = 1100.0  # used as initial guess for burner mode
    furnace_h_conv_W_m2K: float = 25.0
    furnace_include_radiation: bool = True
    furnace_emissivity: float = 0.85
    furnace_q_ext_W_m2: Optional[float] = None  # required if mode="heat_flux"
    furnace_heat_input_kW: Optional[float] = None  # if set, use as available burner heat to tube
    furnace_burner_power_kW: Optional[float] = 1000 # gross burner input
    furnace_burner_efficiency: float = 0.80
    furnace_exhaust_loss_frac: float = 0.25  # open-ended furnace default
    furnace_exhaust_UA_W_K: float = 150.0  # temp-driven exhaust loss (tune per furnace)
    furnace_U_loss_W_m2K: float = 2.0
    furnace_A_loss_per_L_m2_m: float = 1.0
    furnace_A_loss_total_m2: Optional[float] = 4.5  # fixed wall area (set None to scale w/ length)
    furnace_opening_area_m2: float = 0.1  # open-end radiation area (tune per furnace)
    furnace_opening_emissivity: float = 0.85
    furnace_T_ambient_C: float = 25.0
    furnace_tube_od_in: float = 0.84
    furnace_tube_wall_in: float = 0.147
    furnace_tube_k_W_mK: float = 20.0
    furnace_dT_step_K: float = 2.0
    furnace_max_length_m: float = 500.0
    furnace_max_T_C: Optional[float] = None  # None disables furnace temperature cap


@dataclass
class CycleObjects:
    network: Network
    cc: CycleCloser
    compressor: Compressor
    heater: SimpleHeatExchanger
    turbine: Turbine
    cooler: SimpleHeatExchanger
    c0: Connection
    c1: Connection
    c2: Connection
    c3: Connection
    c4: Connection


def build_cycle(inputs: CycleInputs) -> CycleObjects:
    nw = Network(iterinfo=False)
    nw.units.set_defaults(
        pressure="bar",
        temperature="degC",
        enthalpy="kJ/kg",
        mass_flow="kg/s",
        power="kW",
        heat="kW",
    )

    # Components
    cc = CycleCloser("cycle closer")
    compressor = Compressor("compressor")
    heater = SimpleHeatExchanger("heater")
    turbine = Turbine("turbine")
    cooler = SimpleHeatExchanger("cooler")

    # Connections (closed loop)
    c0 = Connection(cooler, "out1", cc, "in1", label="c0")
    c1 = Connection(cc, "out1", compressor, "in1", label="c1")
    c2 = Connection(compressor, "out1", heater, "in1", label="c2")
    c3 = Connection(heater, "out1", turbine, "in1", label="c3")
    c4 = Connection(turbine, "out1", cooler, "in1", label="c4")

    nw.add_conns(c0, c1, c2, c3, c4)

    # Component parameters
    compressor.set_attr(eta_s=inputs.eta_comp)
    turbine.set_attr(eta_s=inputs.eta_turb)
    heater.set_attr(pr=inputs.heater_pr)
    cooler.set_attr(pr=inputs.cooler_pr)

    # Connection specifications
    c1.set_attr(
        fluid={"CO2": 1},
        m=inputs.m_dot_kg_s,
        T=inputs.comp_inlet_T_C,
        p=inputs.comp_inlet_p_MPa * MPA_TO_BAR,
    )
    c3.set_attr(
        T=inputs.turb_inlet_T_C,
        p=inputs.turb_inlet_p_MPa * MPA_TO_BAR,
    )

    # Map hooks (placeholders until you provide performance data)
    maybe_apply_compressor_map(compressor, inputs)
    maybe_apply_turbine_map(turbine, inputs)

    return CycleObjects(
        network=nw,
        cc=cc,
        compressor=compressor,
        heater=heater,
        turbine=turbine,
        cooler=cooler,
        c0=c0,
        c1=c1,
        c2=c2,
        c3=c3,
        c4=c4,
    )


def maybe_apply_compressor_map(compressor: Compressor, inputs: CycleInputs) -> None:
    """Hook for compressor maps (pressure rise & efficiency vs flow).

    TESPy expects compressor maps via `char_map_pr` and `char_map_eta_s`,
    optionally with `igva` variable for offdesign runs. Implement once maps exist.
    """
    if not inputs.compressor_map_path:
        return

    # TODO: Load your map and set compressor attributes here.
    # Example (once you have map objects):
    # compressor.set_attr(
    #     char_map_pr=your_pr_map,
    #     char_map_eta_s=your_eta_map,
    #     design=["eta_s"],
    #     offdesign=["char_map_pr", "char_map_eta_s"],
    # )
    # compressor.set_attr(igva="var")  # if you want variable IGV in offdesign
    raise NotImplementedError(
        "Compressor map hook is not implemented yet. Provide a map and add"
        " the set_attr(...) call inside maybe_apply_compressor_map()."
    )


def maybe_apply_turbine_map(turbine: Turbine, inputs: CycleInputs) -> None:
    """Hook for turbine maps / offdesign characteristic curves.

    TESPy uses `eta_s_char` (efficiency characteristic) and Stodola's cone law
    (`cone`) for offdesign turbine behavior. Implement once maps exist.
    """
    if not inputs.turbine_map_path:
        return

    # TODO: Load your characteristic line and apply it here.
    # Example:
    # turbine.set_attr(
    #     eta_s_char=your_eta_char,
    #     design=["eta_s"],
    #     offdesign=["eta_s_char", "cone"],
    # )
    raise NotImplementedError(
        "Turbine map hook is not implemented yet. Provide a map and add"
        " the set_attr(...) call inside maybe_apply_turbine_map()."
    )


def report_results(objs: CycleObjects) -> None:
    comp = objs.compressor
    turb = objs.turbine
    heater = objs.heater
    cooler = objs.cooler

    p_comp = comp.P.val
    p_turb = turb.P.val
    q_in = heater.Q.val
    q_out = cooler.Q.val

    p_net = p_comp + p_turb  # turbine power is negative by TESPy sign convention

    eta_th = None
    if q_in:
        eta_th = -p_net / q_in

    print("\n--- Simple Cycle Summary ---")
    print(f"Compressor power (kW): {p_comp:,.2f}")
    print(f"Turbine power (kW):    {p_turb:,.2f}")
    print(f"Net power (kW):        {p_net:,.2f}")
    print(f"Heater heat input (kW): {q_in:,.2f}")
    print(f"Cooler heat reject (kW): {q_out:,.2f}")
    if eta_th is not None:
        print(f"Thermal efficiency (-P_net/Q_in): {eta_th:.4f}")


def print_station_static_total(objs: CycleObjects) -> None:
    """Print static/total conditions at each station.

    Note: TESPy does not model kinetic energy in the connection state. Therefore
    the reported thermodynamic state has *no* static-vs-total distinction unless
    you add a velocity model externally. Here we print both and they are equal.
    """

    stations = [
        ("c0", objs.c0, "cooler out → cycle closer in"),
        ("c1", objs.c1, "cycle closer out → compressor in"),
        ("c2", objs.c2, "compressor out → heater in"),
        ("c3", objs.c3, "heater out → turbine in"),
        ("c4", objs.c4, "turbine out → cooler in"),
    ]

    # Use SI to avoid confusion if network units are changed.
    header = (
        "stn",
        "m (kg/s)",
        "p_s (bar)",
        "T_s (C)",
        "h_s (kJ/kg)",
        "s_s (kJ/kg/K)",
        "p_t (bar)",
        "T_t (C)",
        "h_t (kJ/kg)",
    )
    rows = []
    for key, c, _desc in stations:
        m = float(c.m.val_SI)
        p_bar = float(c.p.val_SI) / BAR_TO_PA
        T_C = float(c.T.val_SI) - DEGC_TO_K
        h_kJkg = float(c.h.val_SI) / 1000.0
        s_kJkgK = float(c.s.val_SI) / 1000.0

        # No KE model in TESPy connection state → totals equal statics.
        rows.append(
            (
                key,
                f"{m:10.4f}",
                f"{p_bar:10.3f}",
                f"{T_C:10.2f}",
                f"{h_kJkg:12.3f}",
                f"{s_kJkgK:12.4f}",
                f"{p_bar:10.3f}",
                f"{T_C:10.2f}",
                f"{h_kJkg:12.3f}",
            )
        )

    print("\n--- Station Conditions (Static vs Total) ---")
    print(
        "TESPy connections neglect kinetic energy, so static and total values are equal here.\n"
        "If you want a real static/total split, we need velocities (e.g., from geometry or meanline)."
    )
    print(" ".join(f"{h:>12s}" for h in header))
    for r in rows:
        print(" ".join(f"{cell:>12s}" for cell in r))


def run_turbine_sizing_from_cycle(objs: CycleObjects, inputs: CycleInputs) -> None:
    if not HAS_TURBINE_SIZER:
        print("\n--- Turbine Sizing ---")
        print("Skipped: Turbine_SizingV2 import failed.")
        print(f"Reason: {TURBINE_SIZER_ERROR}")
        return

    if any(
        value is None
        for value in (
            objs.c3.p.val,
            objs.c3.T.val,
            objs.c4.p.val,
            objs.c3.m.val,
        )
    ):
        print("\n--- Turbine Sizing ---")
        print("Skipped: Missing cycle results for turbine inlet/outlet.")
        return

    # Note: TESPy states are static values; for a first-cut meanline, we
    # approximate total conditions with these static values.
    pt_in_pa = float(objs.c3.p.val) * BAR_TO_PA
    tt_in_k = float(objs.c3.T.val) + DEGC_TO_K
    p_out_pa = float(objs.c4.p.val) * BAR_TO_PA
    mdot = float(objs.c3.m.val)

    eta_ts = inputs.eta_turb
    try:
        if objs.turbine.eta_s.val is not None:
            eta_ts = float(objs.turbine.eta_s.val)
    except Exception:
        pass

    turb_inputs = TurbineInputs(
        Pt_in_Pa=pt_in_pa,
        Tt_in_K=tt_in_k,
        fluid="CO2",
        mdot_kg_s=mdot,
        P_out_Pa=p_out_pa,
        rpm=inputs.rpm_design,
        eta_ts=eta_ts,
    )

    print("\n--- Turbine Sizing (from TESPy cycle) ---")
    print(
        f"Using: Pt_in={pt_in_pa/1e6:.3f} MPa, "
        f"Tt_in={tt_in_k - DEGC_TO_K:.2f} C, "
        f"Ps_out={p_out_pa/1e6:.3f} MPa, "
        f"mdot={mdot:.4f} kg/s, "
        f"N={inputs.rpm_design:.0f} rpm"
    )

    try:
        res = size_axial_stage(turb_inputs)
    except Exception as exc:
        print("Turbine sizing failed to run.")
        print(f"Reason: {exc}")
        return

    pretty_print(res)


def run_furnace_sizing_from_cycle(objs: CycleObjects, inputs: CycleInputs) -> None:
    if not inputs.run_furnace_sizing:
        return

    if any(
        value is None
        for value in (
            objs.c2.p.val,
            objs.c2.T.val,
            objs.c3.T.val,
            objs.c2.m.val,
        )
    ):
        print("\n--- Furnace Tube Sizing ---")
        print("Skipped: Missing heater inlet/outlet results.")
        return

    boundary = HC.FurnaceBoundary(
        mode="furnace_temp" if inputs.furnace_mode == "burner" else inputs.furnace_mode,
        T_furnace_C=inputs.furnace_T_C,
        h_conv_W_m2K=inputs.furnace_h_conv_W_m2K,
        include_radiation=inputs.furnace_include_radiation,
        emissivity=inputs.furnace_emissivity,
        q_ext_W_m2=inputs.furnace_q_ext_W_m2,
    )
    loss_model = HC.FurnaceLossModel(
        T_ambient_C=inputs.furnace_T_ambient_C,
        U_loss_W_m2K=inputs.furnace_U_loss_W_m2K,
        A_loss_per_L_m2_m=inputs.furnace_A_loss_per_L_m2_m,
        A_loss_total_m2=inputs.furnace_A_loss_total_m2,
        exhaust_loss_frac=inputs.furnace_exhaust_loss_frac,
        exhaust_UA_W_K=inputs.furnace_exhaust_UA_W_K,
        opening_area_m2=inputs.furnace_opening_area_m2,
        opening_emissivity=inputs.furnace_opening_emissivity,
    )

    p_MPa = float(objs.c2.p.val) / MPA_TO_BAR  # bar -> MPa
    T_in_C = float(objs.c2.T.val)
    T_out_C = float(objs.c3.T.val)
    m_dot = float(objs.c2.m.val)

    print("\n--- Furnace Tube Sizing (from TESPy cycle) ---")
    print(
        f"Using: p={p_MPa:.3f} MPa, Tin={T_in_C:.2f} C, "
        f"Tout_target={T_out_C:.2f} C, mdot={m_dot:.4f} kg/s"
    )

    use_burner = (inputs.furnace_mode == "burner")
    if use_burner:
        if inputs.furnace_burner_power_kW is None:
            print("\n--- Furnace Tube Sizing ---")
            print("Skipped: furnace_mode='burner' requires furnace_burner_power_kW.")
            return
        print(
            f"Mode: burner balance, power={inputs.furnace_burner_power_kW:.2f} kW, "
            f"eff={inputs.furnace_burner_efficiency:.2f}, "
            f"exhaust frac={inputs.furnace_exhaust_loss_frac:.2f}"
        )
        balance = HC.size_furnace_tube_with_burner(
            m_dot_kg_s=m_dot,
            p_MPa=p_MPa,
            T_in_C=T_in_C,
            target_T_out_C=T_out_C,
            burner_power_kW=inputs.furnace_burner_power_kW,
            burner_efficiency=inputs.furnace_burner_efficiency,
            tube_od_in=inputs.furnace_tube_od_in,
            tube_wall_in=inputs.furnace_tube_wall_in,
            tube_k_W_mK=inputs.furnace_tube_k_W_mK,
            boundary=boundary,
            loss_model=loss_model,
            dT_step_K=inputs.furnace_dT_step_K,
            max_length_m=inputs.furnace_max_length_m,
            max_T_furnace_C=inputs.furnace_max_T_C,
        )
        HC.print_furnace_balance_summary(balance)
    elif inputs.furnace_heat_input_kW is not None:
        print(
            f"Mode: fixed heat input = {inputs.furnace_heat_input_kW:.2f} kW "
            "(interpreted as net heat delivered to the tube)."
        )
        res = HC.size_refractory_furnace_tube(
            m_dot_kg_s=m_dot,
            p_MPa=p_MPa,
            T_in_C=T_in_C,
            target_Q_kW=inputs.furnace_heat_input_kW,
            tube_od_in=inputs.furnace_tube_od_in,
            tube_wall_in=inputs.furnace_tube_wall_in,
            tube_k_W_mK=inputs.furnace_tube_k_W_mK,
            boundary=boundary,
            dT_step_K=inputs.furnace_dT_step_K,
            max_length_m=inputs.furnace_max_length_m,
        )
        HC.print_furnace_tube_summary(res)
    else:
        # Default: size tube length to reach TESPy heater outlet temperature.
        res = HC.size_refractory_furnace_tube(
            m_dot_kg_s=m_dot,
            p_MPa=p_MPa,
            T_in_C=T_in_C,
            target_T_out_C=T_out_C,
            tube_od_in=inputs.furnace_tube_od_in,
            tube_wall_in=inputs.furnace_tube_wall_in,
            tube_k_W_mK=inputs.furnace_tube_k_W_mK,
            boundary=boundary,
            dT_step_K=inputs.furnace_dT_step_K,
            max_length_m=inputs.furnace_max_length_m,
        )
        HC.print_furnace_tube_summary(res)


def main() -> None:
    inputs = CycleInputs()
    print(
        f"Design targets: T_turb_in={inputs.turb_inlet_T_C:.1f} C, "
        f"p_turb_in={inputs.turb_inlet_p_MPa:.2f} MPa, "
        f"RPM (placeholder)={inputs.rpm_design:,.0f}"
    )
    objs = build_cycle(inputs)

    objs.network.solve("design")
    objs.network.print_results()
    report_results(objs)
    print_station_static_total(objs)
    run_turbine_sizing_from_cycle(objs, inputs)
    run_furnace_sizing_from_cycle(objs, inputs)


if __name__ == "__main__":
    main()
