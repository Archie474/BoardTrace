"""Export Pydantic validation schemas. Run from the repository with BoardTrace installed."""

import argparse
import json
from pathlib import Path

from pydantic.json_schema import models_json_schema

from boardtrace.knowledge.catalog import FaultTree, RuleEntry, SourceEntry, TemplateEntry
from boardtrace.schemas import api, capabilities, eda, knowledge, local, planning, workflow
from boardtrace.schemas.common import SCHEMA_VERSION

ROOT = Path(__file__).resolve().parents[1] / "contracts"
BASE = f"https://boardtrace.invalid/contracts/{SCHEMA_VERSION}/"
DRAFT = "https://json-schema.org/draft/2020-12/schema"
PUBLIC_MODELS = (
    api.AnalysisResult, api.AttachmentRequest, api.CaptureRequest, api.ClaimAction, api.ClaimGrant,
    api.ClaimRequest, api.CommittedAnalysis, api.CreatedSession, api.CreateSession, api.Error,
    api.GraphQuery, api.Health, api.HistoryPage, api.ImportedProject, api.ImportProject,
    api.KnowledgeQuery, api.KnowledgeResult, api.LocationResult, api.PauseRequest, api.PendingFeedback,
    api.PublishedPlan, api.PublishPlan, api.ReleaseClaim, api.ReportRequest, api.ReportResult,
    api.SessionPage, api.SnapshotChanged, api.WaitRequest, api.WaitResult,
    eda.Artifact, eda.CircuitSnapshot, eda.GraphView, eda.Rule, eda.SourceCitation,
    knowledge.CalculationRequest, knowledge.CalculationResult, knowledge.KnowledgeContextQuery,
    knowledge.KnowledgeContextResult,
    capabilities.Capabilities, capabilities.SignalCapture, capabilities.FirmwareProjectRef,
    local.BrowserContext, local.BrowserExchange, local.BrowserTicket, local.UserReview, local.UserReviewRequest,
    planning.Candidate, planning.Field, planning.StagePlan, planning.Task,
    workflow.Claim, workflow.Draft, workflow.EvidenceSnapshot, workflow.FeedbackEvent,
    workflow.Receipt, workflow.SessionView, workflow.StoredEvent, workflow.WaitState,
)
SEMANTIC_MODELS = {
    "AnalysisResult", "Artifact", "Candidate", "CandidateUpdate", "CircuitSnapshot", "Claim",
    "ClaimGrant", "CreatedSession", "Draft", "Expected", "FeedbackEvent", "Field", "GraphView",
    "ImportProject", "KnowledgeContextResult", "KnowledgeResult", "LocationResult", "Measurement", "PcbLocation",
    "PendingFeedback", "PublishedPlan", "Receipt",
    "SessionView", "SourceCitation", "StagePlan", "Task", "TaskResult", "TestPoint", "WaitRequest",
    "VisualReference", "WaitResult", "WaitState",
}


def json_text(data: dict) -> str:
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"


def outputs() -> dict[Path, str]:
    models = [(model, "validation") for model in PUBLIC_MODELS]
    refs, generated = models_json_schema(models, title="BoardTraceContracts")
    for name in SEMANTIC_MODELS:
        generated["$defs"][name]["x-boardtrace-model"] = name
    properties = {model.__name__: refs[(model, "validation")] for model in PUBLIC_MODELS}
    bundle = {
        **generated, "$id": BASE + "bundle.json", "$schema": DRAFT,
        "type": "object", "properties": properties, "required": sorted(properties), "additionalProperties": False,
    }
    schema_dir = ROOT / "schemas"
    files = {
        ROOT / "schema_version.txt": SCHEMA_VERSION + "\n",
        schema_dir / "bundle.json": json_text(bundle),
    }
    for name, ref in properties.items():
        files[schema_dir / f"{name}.json"] = json_text({
            "$id": BASE + f"{name}.json", "$schema": DRAFT,
            "$ref": "bundle.json" + ref["$ref"],
        })
    models = [(model, "validation") for model in (SourceEntry, RuleEntry, TemplateEntry, FaultTree)]
    refs, corpus = models_json_schema(models, title="BoardTraceKnowledgeCorpus")
    corpus["$schema"] = DRAFT
    corpus["$id"] = "https://boardtrace.invalid/knowledge/1.0/catalog.json"
    files[ROOT.parent / "knowledge-base" / "schema" / "catalog.json"] = json_text(corpus)
    for name, model in (("sources", SourceEntry), ("fmea", RuleEntry), ("templates", TemplateEntry), ("fta", FaultTree)):
        files[ROOT.parent / "knowledge-base" / "schema" / f"{name}.json"] = json_text({
            "$id": f"https://boardtrace.invalid/knowledge/1.0/{name}.json", "$schema": DRAFT, "type": "array",
            "items": {"$ref": "catalog.json" + refs[(model, "validation")]["$ref"]},
        })
    return files


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    check = parser.parse_args().check
    files = outputs()
    obsolete = set((ROOT / "schemas").glob("*.json")) - files.keys()
    if obsolete:
        raise SystemExit("Remove obsolete schema files after reviewing the change: " + ", ".join(
            path.name for path in sorted(obsolete)
        ))
    for path, content in files.items():
        if check:
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                raise SystemExit(f"Schema drift: {path.relative_to(ROOT.parent)}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
    print(f"{len(PUBLIC_MODELS)} public contract schemas {'checked' if check else 'exported'}")


if __name__ == "__main__":
    main()
