"""Privacy-preserving projection of a generated historical report."""

from collections import Counter
from typing import get_args

from ..domain.constraints import VERSION, canonical, not_found
from ..schemas.api import ReportResult
from ..schemas.common import CandidateState, EventType
from ..schemas.workflow import ResultStatus
from .context import history_at


def stored_report(repo, sid, *, revision=None, report_id=None):
    if report_id is not None:
        row = repo.db.execute("SELECT payload FROM report_versions WHERE session_id=? AND report_id=?", (sid, report_id)).fetchone()
    elif revision is not None:
        row = repo.db.execute("SELECT payload FROM report_versions WHERE session_id=? AND revision=?", (sid, revision)).fetchone()
    else:
        row = repo.db.execute("SELECT payload FROM report_versions WHERE session_id=? ORDER BY revision DESC LIMIT 1", (sid,)).fetchone()
    if row is None:
        raise not_found()
    return ReportResult.model_validate_json(row["payload"])


def share_report(repo, sid, report_id, format):
    report = stored_report(repo, sid, report_id=report_id)
    session = repo.snapshot(sid, report.session_revision)
    records = history_at(repo, sid, report.session_revision)
    events = [item["payload"]["submitted"] for item in records if item["kind"] == "evidence"]
    event_counts = Counter(feedback["event_type"] for feedback in events)
    result_counts = Counter(result["status"] for feedback in events for result in feedback["results"])
    candidate_counts = Counter(item.state for item in session.candidate_summary)
    # Share output uses an allowlist of typed enums, numbers and fixed labels.
    payload = {
        **VERSION, "profile": "share_summary", "reported_revision": report.session_revision,
        "data_mode": session.data_mode, "phase": session.phase.value,
        "finish_reason": session.finish_reason, "plans": sum(item["kind"] == "plan" for item in records),
        "events": {key.value: event_counts[key] for key in EventType},
        "results": {key: result_counts[key] for key in get_args(ResultStatus)},
        "candidates": {key: candidate_counts[key] for key in get_args(CandidateState)},
    }
    if format == "json":
        return canonical(payload).encode("utf-8")
    lines = [
        "# BoardTrace 脱敏诊断摘要", "", f"- 资料模式 {payload['data_mode']}",
        f"- 报告修订 {payload['reported_revision']}", f"- 业务阶段 {payload['phase']}",
        f"- 结束状态 {payload['finish_reason'] or '尚未结束'}", f"- 计划数 {payload['plans']}",
    ]
    for heading, key in (("反馈类型", "events"), ("任务结果", "results"), ("候选状态", "candidates")):
        lines.extend(["", f"## {heading}", *(f"- {name} · {count}" for name, count in payload[key].items())])
    return ("\n".join(lines) + "\n").encode("utf-8")
