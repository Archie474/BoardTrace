"""Exercise checked-in fixtures through Pydantic and verify schema exports."""

import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator
from pydantic import ValidationError
from referencing import Registry, Resource

from boardtrace.schemas.workflow import FeedbackEvent, validate_feedback_against_plan
from boardtrace.schemas.planning import StagePlan
from scripts.export_contracts import PUBLIC_MODELS, outputs

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
FIXTURES = CONTRACTS / "fixtures"
CASES = json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))
MODELS = {model.__name__: model for model in PUBLIC_MODELS}


def sample(name, path=()):
    value = json.loads((FIXTURES / "valid" / f"{name}.json").read_text(encoding="utf-8"))
    for key in path:
        value = value[key]
    return value


def parent_at(value, path):
    for key in path[:-1]:
        value = value[key]
    return value


def variant(value, case):
    for path, replacement in case.get("set", []):
        parent_at(value, path)[path[-1]] = replacement
    for path in case.get("remove", []):
        del parent_at(value, path)[path[-1]]
    return value


class FixtureTests(unittest.TestCase):
    def test_generated_schema_is_reproducible(self):
        generated = outputs()
        for path, expected in generated.items():
            with self.subTest(file=path.name):
                self.assertEqual(path.read_text(encoding="utf-8"), expected)
                if path.suffix == ".json":
                    Draft202012Validator.check_schema(json.loads(expected))
        self.assertEqual(set((CONTRACTS / "schemas").glob("*.json")), {
            path for path in generated if path.parent == CONTRACTS / "schemas"
        })

    def test_packaged_knowledge_data_matches_catalog_schemas(self):
        root = CONTRACTS.parent / "knowledge-base"
        schemas = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in (root / "schema").glob("*.json")}
        registry = Registry().with_resources((schema["$id"], Resource.from_contents(schema)) for schema in schemas.values())
        for key, path in {"sources": "sources/index.json", "fmea": "rules/fmea.json",
                          "fta": "rules/fta.json", "templates": "templates/tests.json"}.items():
            with self.subTest(file=path):
                validator = Draft202012Validator(schemas[key], registry=registry)
                validator.validate(json.loads((root / path).read_text(encoding="utf-8")))

    def test_public_payload_shapes(self):
        for case in CASES["shapes"]:
            with self.subTest(case=case["id"]):
                data = variant(sample(case["file"], case.get("path", ())), case)
                model = MODELS[case["schema"]]
                if case["accept"]:
                    parsed = model.model_validate(data)
                    self.assertEqual(model.model_validate_json(parsed.model_dump_json()), parsed)
                else:
                    with self.assertRaises(ValidationError):
                        model.model_validate(data)

    def test_feedback_with_bound_plan(self):
        for case in CASES["bindings"]:
            with self.subTest(case=case["id"]):
                plan = StagePlan.model_validate(sample(case["plan"]))
                data = variant(sample("feedback-workflow", ("events", case["feedback"])), case)
                feedback = FeedbackEvent.model_validate(data)
                if case["accept"]:
                    validate_feedback_against_plan(plan, feedback)
                else:
                    with self.assertRaises(ValueError):
                        validate_feedback_against_plan(plan, feedback)

    def test_nonfinite_and_signed_values(self):
        original = sample("feedback-workflow", ("events", "consultation"))
        parsed = FeedbackEvent.model_validate(original)
        self.assertEqual(parsed.results[0].values["reading"].value, 0)
        negative = FeedbackEvent.model_validate(sample("feedback-workflow", ("events", "stage")))
        self.assertEqual(negative.results[0].values["reading"].value, -0.125)
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                original["results"][0]["values"]["reading"]["value"] = value
                FeedbackEvent.model_validate(original)
