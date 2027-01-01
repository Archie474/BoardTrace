import json
from pathlib import Path
import unittest

from boardtrace.domain.constraints import Problem, apply_plan_guards, check_analysis_transition, new_id, wait_budget
from boardtrace.schemas.api import WaitRequest
from boardtrace.schemas.planning import StagePlan
from boardtrace.schemas.workflow import AnalysisResult, FeedbackEvent


FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures" / "valid"


class ConstraintTests(unittest.TestCase):
    def test_wait_budget_respects_measured_host_and_conservative_cap(self):
        body = dict(schema_version="1.0", wait_id=new_id(), owner_instance=new_id(), desired_wait_sec=60)
        for host, source, budget in ((None, "unknown", 20), (4, "measured", 0), (12, "measured", 2),
                                     (90, "project_verified", 45)):
            with self.subTest(host=host):
                request = WaitRequest(**body, host_timeout_sec=host, host_timeout_source=source)
                self.assertEqual(wait_budget(request, 20, 45, 10), (budget, "conservative" if host is None else source))

    def test_unavailable_measurement_blocks_dependencies_and_real_mode_stays_locked(self):
        data = json.loads((FIXTURES / "plan-power.json").read_text(encoding="utf-8"))
        task = next(item for item in data["tasks"] if "multimeter" in item["instrument"] and item["status"] == "READY")
        questionnaire = json.loads((FIXTURES / "plan-intake.json").read_text(encoding="utf-8"))["tasks"][0]
        questionnaire.update(task_id=new_id(), depends_on=[task["task_id"]])
        data["tasks"] = [task, questionnaire]
        task["depends_on"] = []
        mock = StagePlan.model_validate(data)
        self.assertEqual([task.status for task in apply_plan_guards(mock, set()).tasks], ["BLOCKED", "BLOCKED"])
        self.assertEqual([task.status for task in apply_plan_guards(mock, set(task["instrument"])).tasks], ["READY", "READY"])
        real = mock.model_copy(update={"data_mode": "real"})
        self.assertEqual([task.status for task in apply_plan_guards(real, set(task["instrument"])).tasks],
                         ["BLOCKED", "BLOCKED"])

    def test_transition_can_return_to_design_but_cannot_resolve_on_abnormal_feedback(self):
        data = json.loads((FIXTURES / "feedback-workflow.json").read_text(encoding="utf-8"))
        feedback = FeedbackEvent.model_validate(data["events"]["verification"])
        result = AnalysisResult.model_validate(data["analysis"]).model_copy(
            update={"proposed_phase": "DESIGN_REVIEW", "next_plan": None},
        )
        check_analysis_transition("VERIFY", feedback, result)
        abnormal = feedback.model_copy(update={"results": [feedback.results[0].model_copy(update={"status": "abnormal"})]})
        resolved = result.model_copy(update={"proposed_phase": "DONE", "outcome": "verified", "finish_reason": "RESOLVED"})
        with self.assertRaises(Problem) as error:
            check_analysis_transition("VERIFY", abnormal, resolved)
        self.assertEqual(error.exception.error.code, "INVALID_TRANSITION")
