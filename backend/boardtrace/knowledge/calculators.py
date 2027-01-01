"""Fixed ideal circuit models. Inputs, tolerances and applicability are independent."""

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, localcontext
from itertools import product
from math import isfinite
from typing import get_args

from ..domain.constraints import VERSION
from ..schemas.knowledge import CalculatedValue, CalculationRequest, CalculationResult, CalculatorId

D = Decimal
PI = D("3.1415926535897932384626433832795029")
UNITS = {
    "V": ("V", 0), "mV": ("V", -3), "uV": ("V", -6),
    "A": ("A", 0), "mA": ("A", -3), "uA": ("A", -6), "nA": ("A", -9),
    "ohm": ("ohm", 0), "kohm": ("ohm", 3), "Mohm": ("ohm", 6),
    "F": ("F", 0), "uF": ("F", -6), "nF": ("F", -9), "pF": ("F", -12), "1": ("1", 0),
}
POSITIVE = {"ohm", "F", "1"}
LINEAR = ("negative_feedback", "supply_valid", "differential_input_valid", "load_valid", "dynamic_limits_valid")


def ohm(i, r):
    return i * r,


def dissipation(i, r):
    return i * i * r,


def divider(vin, r_top, r_bottom, vref, r_load=None):
    lower = r_bottom if r_load is None else r_bottom * r_load / (r_bottom + r_load)
    return vref + (vin - vref) * lower / (r_top + lower),


def rc(r, c):
    tau = r * c
    return tau, 1 / (2 * PI * tau)


def noninverting(vin, vref, rf, rg):
    gain = 1 + rf / rg
    return vref + gain * (vin - vref), gain, vin


def inverting(vin, vref, rf, rin):
    gain = -rf / rin
    return vref + gain * (vin - vref), gain, vref


def follower(vin):
    return vin, D(1), vin


def tia(iin, vref, rf):
    return vref - iin * rf, -rf, vref


def difference(vplus, vminus, vref, ratio):
    return vref + ratio * (vplus - vminus), ratio, (ratio * vplus + vref) / (1 + ratio)


def comparator(vref, vout_low, vout_high, r_ref, r_feedback):
    def threshold(output):
        return (r_feedback * vref + r_ref * output) / (r_ref + r_feedback)

    low, high = threshold(vout_low), threshold(vout_high)
    return low, high, (vout_high - vout_low) * r_ref / (r_ref + r_feedback)


@dataclass(frozen=True)
class Model:
    fn: Callable
    parameters: tuple[tuple[str, str], ...]
    outputs: tuple[tuple[str, str], ...]
    conditions: tuple[str, ...]
    sources: tuple[str, ...]
    optional: tuple[str, ...] = ()
    op_amp: bool = False


VOLTAGE = (("vout", "V"),)
GAIN = VOLTAGE + (("gain", "1"), ("ideal_common_mode", "V"))
MODELS = {
    "ohm_voltage": Model(ohm, (("i", "A"), ("r", "ohm")), VOLTAGE, ("ohmic_element",), ("OPENSTAX-DC",)),
    "resistor_power": Model(dissipation, (("i", "A"), ("r", "ohm")), (("power", "W"),),
                            ("ohmic_element", "dc_or_rms_current"), ("OPENSTAX-POWER",)),
    "loaded_divider": Model(divider, (("vin", "V"), ("r_top", "ohm"), ("r_bottom", "ohm"), ("vref", "V"), ("r_load", "ohm")),
                            VOLTAGE, ("stiff_source_reference", "load_model_confirmed"), ("OPENSTAX-DC",), ("r_load",)),
    "rc_lowpass": Model(rc, (("r", "ohm"), ("c", "F")), (("tau", "s"), ("cutoff", "Hz")),
                        ("single_pole", "effective_r_and_c"), ("OPENSTAX-RC",)),
    "noninv_gain_with_reference": Model(noninverting, (("vin", "V"), ("vref", "V"), ("rf", "ohm"), ("rg", "ohm")),
                                        GAIN, LINEAR, ("TI-NONINV", "TI-OPAMP-SPECS"), op_amp=True),
    "inverting_gain_with_reference": Model(inverting, (("vin", "V"), ("vref", "V"), ("rf", "ohm"), ("rin", "ohm")),
                                           GAIN, LINEAR, ("TI-INVERT", "TI-OPAMP-SPECS"), op_amp=True),
    "voltage_follower": Model(follower, (("vin", "V"),), GAIN, LINEAR + ("unity_gain_stable",),
                              ("TI-OPAMP-HANDBOOK", "TI-OPAMP-SPECS"), op_amp=True),
    "transimpedance_dc": Model(tia, (("iin", "A"), ("vref", "V"), ("rf", "ohm")),
                               VOLTAGE + (("transimpedance", "V/A"), ("ideal_common_mode", "V")),
                               LINEAR + ("dc_steady_state", "current_into_summing_node"),
                               ("TI-TIA", "TI-OPAMP-SPECS"), op_amp=True),
    "matched_difference": Model(difference, (("vplus", "V"), ("vminus", "V"), ("vref", "V"), ("ratio", "1")),
                                 GAIN, LINEAR + ("ratios_matched",), ("TI-DIFF", "TI-OPAMP-SPECS"), op_amp=True),
    "comparator_inverting_thresholds": Model(
        comparator, (("vref", "V"), ("vout_low", "V"), ("vout_high", "V"), ("r_ref", "ohm"), ("r_feedback", "ohm")),
        (("falling_threshold", "V"), ("rising_threshold", "V"), ("hysteresis", "V")),
        ("positive_feedback", "supply_valid", "valid_output_levels", "input_range_valid", "stiff_reference", "output_configuration_valid"),
        ("TI-COMPARATOR",),
    ),
}

if set(MODELS) != set(get_args(CalculatorId)):
    raise RuntimeError("Calculator schema and registry differ")


def extrema(model: Model, bounds: list[tuple[Decimal, ...]], nominal: tuple[Decimal, ...]):
    corners = list(product(*bounds))
    # I² has its minimum at zero when the current interval crosses zero.
    if model.fn is dissipation and min(bounds[0]) < 0 < max(bounds[0]):
        corners.extend((D(0), resistance) for resistance in bounds[1])
    results = [model.fn(*point) for point in corners]
    return [(value, min(column), max(column)) for value, column in zip(model.fn(*nominal), zip(*results))]


def calculate(request: CalculationRequest, catalog) -> CalculationResult:
    model = MODELS[request.calculator_id]
    sources = [catalog.sources[key].citation for key in model.sources]

    def result(status, issues, values=None, applicability="unknown"):
        return CalculationResult(**VERSION, calculator_id=request.calculator_id, data_mode=request.data_mode,
                                 status=status, applicability=applicability, values=values or {}, issues=issues, sources=sources)

    names = {name for name, _ in model.parameters}
    conditions = model.conditions
    if model.fn is divider and "r_load" not in request.inputs:
        conditions += ("unloaded",)
    if request.inputs.keys() - names or request.conditions.keys() - set(conditions):
        return result("invalid_input", ["Unexpected parameter or condition for this calculator."])
    windows = {"ideal_common_mode": request.common_mode_window, "vout": request.output_window}
    for window in windows.values():
        if window is not None and (not model.op_amp or window.min_v >= window.max_v):
            return result("invalid_input", ["Voltage windows require ordered limits and a linear amplifier model."])
    missing = [name for name, _ in model.parameters if (name not in model.optional or name in request.inputs)
               and (name not in request.inputs or request.inputs[name].value is None)]
    if missing:
        return result("missing_input", [f"Missing value: {name}" for name in missing])

    nominal, bounds, unknown_tolerance = [], [], []
    with localcontext() as context:
        context.prec = 40
        for name, dimension in model.parameters:
            if name not in request.inputs:
                continue
            quantity = request.inputs[name]
            unit, exponent = UNITS[quantity.unit]
            if unit != dimension:
                return result("invalid_input", [f"{name} requires units compatible with {dimension}."])
            value = D(str(quantity.value)).scaleb(exponent)
            if quantity.tolerance_percent is None:
                unknown_tolerance.append(name)
            tolerance = D(str(quantity.tolerance_percent or 0)) / 100
            delta = abs(value) * tolerance
            ends = value - delta, value + delta
            if dimension in POSITIVE and ends[0] <= 0:
                return result("invalid_input", [f"{name} and its tolerance range must be strictly positive."])
            nominal.append(value)
            bounds.append(ends)
        if model.fn is comparator and bounds[1][1] >= bounds[2][0]:
            return result("invalid_input", ["Low and high output intervals must be non-overlapping and ordered."])
        try:
            readings = extrema(model, bounds, tuple(nominal))
            values = {}
            for (name, unit), numbers in zip(model.outputs, readings):
                value, low, high = (float(item) for item in numbers)
                if any(not isfinite(converted) or (converted == 0 and original != 0)
                       for converted, original in zip((value, low, high), numbers)):
                    raise ArithmeticError
                values[name] = CalculatedValue(value=value, unit=unit, min_value=None if unknown_tolerance else low,
                                               max_value=None if unknown_tolerance else high)
        except ArithmeticError:
            return result("invalid_input", ["The calculation exceeds the supported numeric range."])
    unknown = [f"Unconfirmed condition: {key}" for key in conditions if request.conditions.get(key) is None]
    outside = [f"Condition failed: {key}" for key in conditions if request.conditions.get(key) is False]
    if unknown_tolerance:
        unknown.append("Tolerance interval unavailable for unquantified inputs: " + ", ".join(unknown_tolerance))
    if model.op_amp:
        for name, window in windows.items():
            reading = values[name]
            if window is None:
                unknown.append(f"Verified voltage window missing: {name}")
            elif not window.min_v <= reading.value <= window.max_v or (
                reading.min_value is not None and
                not window.min_v <= reading.min_value <= reading.max_value <= window.max_v
            ):
                outside.append(f"Outside verified voltage window: {name}")
    applicability = "outside_model" if outside else "unknown" if unknown else "conditions_met"
    supply_missing = "supply_valid" in conditions and request.conditions.get("supply_valid") is None
    return result("missing_input" if supply_missing else "calculated", outside + unknown, values, applicability)
