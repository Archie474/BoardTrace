from copy import deepcopy
import math
import unittest

from pydantic import ValidationError

from boardtrace.knowledge.calculators import LINEAR, calculate
from boardtrace.knowledge.catalog import load_catalog
from boardtrace.knowledge.search import search
from boardtrace.schemas.api import KnowledgeQuery
from boardtrace.schemas.knowledge import CalculationRequest, KnowledgeContextQuery


def quantity(value, unit, tolerance=0):
    return {"value": value, "unit": unit, "tolerance_percent": tolerance}


class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = load_catalog()

    def query(self, query="电源无输出", *, contextual=True, **fields):
        model = KnowledgeContextQuery if contextual else KnowledgeQuery
        values = dict(schema_version="1.0", query=query, tags=[], available_instruments=[], data_mode="real")
        return search(model(**(values | fields)), self.catalog)

    def test_same_symptom_returns_linked_alternatives_in_stable_order(self):
        result = self.query()
        self.assertEqual(result, self.query())
        ids = {rule.rule_id for rule in result.rules}
        self.assertTrue({"LDO-HEADROOM-001", "BUCK-POWER-001", "BOOST-POWER-001"} <= ids)
        self.assertEqual(result.matches[0].failure_assessments[0].occurrence, "unknown")
        self.assertEqual({row.source_id for row in result.sources}, {sid for rule in result.rules for sid in rule.source_ids})
        one = self.query(limit=1)
        self.assertTrue(one.truncated)
        self.assertEqual(one.rules, result.rules[:1])

    def test_model_operating_power_and_pin_filters(self):
        fields = dict(module="ldo", part_number="tlv75533pdbvr", power_state="ON_CURRENT_LIMITED",
                      pin_role="input", net="VIN", operating_mode="steady_state", available_instruments=["multimeter"])
        result = self.query(**fields)
        # Supply family identifiers and orderable voltage-variant strings are both supported.
        self.assertEqual(result.rules[0].rule_id, "LDO-TLV755P-001")
        self.assertIn("net:VIN", result.matches[0].matched_on)
        self.assertIn("operating_mode:steady_state", result.matches[0].matched_on)
        self.assertEqual([item.template_id for item in result.rules[0].test_templates], ["dc_power_path"])
        for override in ({"part_number": "AMS1117"}, {"power_state": "OFF_AND_SAFE"}, {"operating_mode": "startup"}):
            result = self.query(**(fields | override))
            self.assertEqual([rule.rule_id for rule in result.rules], ["LDO-HEADROOM-001"])
        self.assertFalse(self.query(**(fields | {"pin_role": "ground"})).rules)

    def test_missing_context_and_review_states_keep_templates_blocked(self):
        result = self.query("i2c no ack", module="i2c", available_instruments=["oscilloscope"], max_risk="MEDIUM")
        statuses = {item.template_id: item.status for item in result.matches[0].templates}
        self.assertEqual(statuses["check_bus_waveforms"], "unknown")
        self.assertEqual(statuses["decode_bus_frames"], "blocked")
        self.assertFalse(result.rules[0].test_templates)
        restricted = self.query("i2c", module="i2c", max_risk="LOW")
        self.assertEqual([item.template_id for item in restricted.matches[0].templates], ["design_review"])
        unreviewed = self.query("去耦", module="decoupling")
        self.assertEqual(unreviewed.rules[0].review_state, "needs_review")
        self.assertFalse(unreviewed.rules[0].test_templates)
        self.assertTrue(all(item.status == "review_required" for item in unreviewed.matches[0].templates))
        absent = self.query("unknown custom signal", net="NET_CUSTOM")
        self.assertFalse(absent.rules)
        self.assertTrue(absent.warnings)

    def test_topology_matches_and_rejects_wrong_feedback(self):
        patterns = [(entry.rule.module, entry.topology) for entry in self.catalog.entries.values() if entry.topology]
        self.assertEqual(len(patterns), 6)
        for module, pattern in patterns:
            with self.subTest(module=module):
                result = self.query("gain_error", module=module, topology=pattern)
                self.assertEqual(result.rules[0].module, module)
                self.assertTrue(any(item.startswith("topology.feedback:") for item in result.matches[0].matched_on))
                wrong = pattern.model_dump()
                wrong["feedback"] = "positive" if wrong["feedback"] == "negative" else "negative"
                self.assertFalse(self.query("gain_error", module=module, topology=wrong).rules)
        result = self.query("增益异常", module="opamp_inverting")
        self.assertIn("topology", result.matches[0].unresolved)

    def test_real_mock_separation_and_fault_tree_references(self):
        self.assertFalse(self.query("mock", contextual=False).rules)
        mock = self.query("no_output", contextual=False, data_mode="mock")
        self.assertEqual([rule.rule_id for rule in mock.rules], ["MOCK-FIXTURE-001"])
        self.assertEqual(len(self.catalog.trees), 6)
        damaged = deepcopy(next(iter(self.catalog.trees.values())))
        damaged.nodes[1].children[0] = damaged.root
        with self.assertRaises(ValueError):
            damaged.validate_links(self.catalog.entries)


class CalculatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = load_catalog()

    def run_model(self, ident, inputs, **fields):
        request = CalculationRequest(schema_version="1.0", data_mode="mock", calculator_id=ident, inputs=inputs, **fields)
        return calculate(request, self.catalog)

    def amp(self, ident, inputs, **fields):
        defaults = dict(conditions=dict.fromkeys(LINEAR, True),
                        common_mode_window={"min_v": 0, "max_v": 4},
                        output_window={"min_v": 0, "max_v": 5})
        return self.run_model(ident, inputs, **(defaults | fields))

    def test_referenced_amplifiers_and_signed_tia(self):
        common = {"vin": quantity(2100, "mV"), "vref": quantity(2, "V"), "rf": quantity(20, "kohm")}
        a = self.amp("noninv_gain_with_reference", common | {"rg": quantity(10, "kohm")})
        b = self.amp("inverting_gain_with_reference", common | {"rin": quantity(10, "kohm")})
        self.assertAlmostEqual(a.values["vout"].value, 2.3)
        self.assertAlmostEqual(b.values["vout"].value, 1.8)
        self.assertEqual([a.applicability, b.applicability], ["conditions_met", "conditions_met"])
        conditions = dict.fromkeys((*LINEAR, "dc_steady_state", "current_into_summing_node"), True)
        for current, expected in [(5, 1.5), (-5, 2.5)]:
            result = self.amp("transimpedance_dc", {"iin": quantity(current, "uA"), "vref": common["vref"],
                                                   "rf": quantity(100, "kohm")}, conditions=conditions)
            self.assertAlmostEqual(result.values["vout"].value, expected)
            self.assertEqual(result.values["transimpedance"].unit, "V/A")
            self.assertEqual(result.values["transimpedance"].value, -100_000)

    def test_missing_wrong_feedback_common_mode_and_limited_output(self):
        missing = self.amp("noninv_gain_with_reference", {"vin": quantity(None, "V")})
        self.assertEqual(missing.status, "missing_input")
        self.assertFalse(missing.values)
        inputs = {"vin": quantity(2, "V"), "vref": quantity(1, "V"), "rf": quantity(20, "kohm", 10),
                  "rg": quantity(10, "kohm", 10)}
        bare = self.run_model("noninv_gain_with_reference", inputs)
        self.assertEqual((bare.status, bare.applicability, bare.values["vout"].value), ("missing_input", "unknown", 4))
        wrong = self.amp("noninv_gain_with_reference", inputs, conditions={**dict.fromkeys(LINEAR, True), "negative_feedback": False})
        self.assertEqual(wrong.applicability, "outside_model")
        limited = self.amp("noninv_gain_with_reference", inputs, output_window={"min_v": 0, "max_v": 4.2},
                           common_mode_window={"min_v": 0, "max_v": 1.5})
        self.assertEqual(limited.applicability, "outside_model")
        self.assertGreater(limited.values["vout"].max_value, 4.2)
        self.assertIn("Outside verified voltage window: ideal_common_mode", limited.issues)
        follower = self.amp("voltage_follower", {"vin": quantity(1, "V")},
                            conditions={**dict.fromkeys(LINEAR, True), "unity_gain_stable": False})
        self.assertEqual(follower.applicability, "outside_model")

    def test_difference_comparator_and_incomplete_tolerance(self):
        diff = self.amp("matched_difference", {"vplus": quantity(2500, "mV"), "vminus": quantity(1, "V"),
                                               "vref": quantity(1, "V"), "ratio": quantity(2, "1", None)})
        self.assertEqual(diff.values["vout"].value, 4)
        self.assertIsNone(diff.values["vout"].min_value)
        self.assertEqual(diff.applicability, "unknown")
        result = self.run_model("comparator_inverting_thresholds", {"vref": quantity(2, "V"), "vout_low": quantity(0, "V"),
                                "vout_high": quantity(4, "V"), "r_ref": quantity(10, "kohm"),
                                "r_feedback": quantity(30, "kohm")})
        self.assertEqual(tuple(result.values[key].value for key in ("falling_threshold", "rising_threshold", "hysteresis")),
                         (1.5, 2.5, 1))

    def test_resistor_rc_and_loaded_divider(self):
        power = self.run_model("resistor_power", {"i": quantity(-2, "mA", 5), "r": quantity(1, "kohm", 10)})
        self.assertAlmostEqual(power.values["power"].value, .004)
        self.assertAlmostEqual(power.values["power"].max_value, .0021**2 * 1100)
        voltage = self.run_model("ohm_voltage", {"i": quantity(0, "A"), "r": quantity(1, "ohm")}, conditions={"ohmic_element": True})
        self.assertEqual(voltage.values["vout"].value, 0)
        rc = self.run_model("rc_lowpass", {"r": quantity(10, "kohm"), "c": quantity(100, "nF")})
        self.assertAlmostEqual(rc.values["tau"].value, .001)
        self.assertAlmostEqual(rc.values["cutoff"].value, 1 / (2 * math.pi * .001))
        parts = {"vin": quantity(5, "V"), "vref": quantity(1, "V"), "r_top": quantity(10, "kohm"), "r_bottom": quantity(10, "kohm")}
        divider = self.run_model("loaded_divider", parts | {"r_load": quantity(10, "kohm")})
        self.assertAlmostEqual(divider.values["vout"].value, 1 + 4 / 3)
        missing = self.run_model("loaded_divider", parts | {"r_load": quantity(None, "kohm")})
        self.assertEqual(missing.status, "missing_input")

    def test_invalid_units_boundaries_and_unregistered_calculator(self):
        for resistor in (quantity(0, "ohm"), quantity(5, "V"), quantity(5, "ohm", 100)):
            result = self.run_model("ohm_voltage", {"i": quantity(1, "mA"), "r": resistor})
            self.assertEqual(result.status, "invalid_input")
        overflow = self.run_model("ohm_voltage", {"i": quantity(1e300, "A"), "r": quantity(1e300, "ohm")})
        self.assertEqual(overflow.status, "invalid_input")
        for raw in ("1", True, math.inf):
            with self.assertRaises(ValidationError):
                self.run_model("ohm_voltage", {"i": quantity(raw, "A")})
        with self.assertRaises(ValidationError):
            self.run_model("arbitrary_formula", {})
