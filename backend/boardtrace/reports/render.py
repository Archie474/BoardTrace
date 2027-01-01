from html import escape
import json
import re

from ..domain.constraints import VERSION, canonical, digest, new_id, utc
from ..persistence.repository import Repository
from ..schemas.api import ReportResult
from ..schemas.eda import Artifact


def text(value: str) -> str:
    flattened = " ".join(value.split())
    return re.sub(r"([\\`*_{}\[\]()#+!|~.\-])", r"\\\1", escape(flattened, quote=True))


def report_for(repo: Repository, sid: str, revision: int) -> ReportResult:
    cached = repo.db.execute("SELECT payload FROM report_versions WHERE session_id=? AND revision=?",
                             (sid, revision)).fetchone()
    if cached:
        return ReportResult.model_validate_json(cached["payload"])
    session = repo.snapshot(sid, revision)
    user_request = repo.session(sid)["user_request"]
    finish_review = None
    if session.finish_reason:
        review = repo.db.execute(
            "SELECT payload FROM user_reviews WHERE session_id=? AND kind='finish' AND used=1", (sid,),
        ).fetchone()
        finish_review = json.loads(review["payload"])["reason"]
    rows = repo.db.execute(
        "SELECT kind,payload FROM history_entries WHERE session_id=? AND revision<=? ORDER BY sequence", (sid, revision),
    )
    records = [{"kind": row["kind"], "payload": json.loads(row["payload"])} for row in rows]
    known = [item.label for item in session.candidate_summary if item.state == "confirmed"]
    open_items = [item.label for item in session.candidate_summary if item.state not in {"confirmed", "excluded"}]
    data = {
        **VERSION, "session": session.model_dump(mode="json"), "data_mode": session.data_mode,
        "reported_revision": revision, "confirmed_faults": known, "unresolved_candidates": open_items,
        "user_request": user_request, "finish_reason": session.finish_reason,
        "finish_review_reason": finish_review, "records": records,
    }
    lines = [
        "# BoardTrace 诊断报告", "", f"- 资料模式 {session.data_mode}",
        f"- 会话修订 {revision}", f"- 业务阶段 {session.phase}",
        f"- 结束原因 {session.finish_reason or '尚未结束'}", f"- 用户描述 {text(user_request)}",
    ]
    if finish_review:
        lines.append(f"- 用户确认 {text(finish_review)}")
    lines.extend(["", "## 已经确认的故障", ""])
    lines.extend([f"- {text(label)}" for label in known] or ["- 无已确认故障"])
    lines.extend(["", "## 尚未排除的候选", ""])
    lines.extend([f"- {text(label)}" for label in open_items] or ["- 当前无未排除的候选记录"])
    lines.extend(["", "## 证据与分析记录", ""])
    for record in records:
        item = record["payload"]
        if record["kind"] == "evidence":
            feedback = item["submitted"]
            lines.append(f"- 证据 {item['evidence_snapshot_id']} · {feedback['event_type']}。包含 {len(feedback['results'])} 项表单结果。")
            for key in ("question", "notes"):
                if feedback.get(key):
                    lines.append(f"  - {text(feedback[key])}")
        elif record["kind"] == "analysis":
            lines.append(f"- 分析 {item['analysis_id']} · {text(item['advice'])}")
    lines.extend(["", "结构化原始证据保存在对应的 JSON 报告中。", ""])
    artifact_ids = []
    for media, filename, content in (
        ("text/markdown", "boardtrace-report.md", "\n".join(lines).encode()),
        ("application/json", "boardtrace-report.json", canonical(data).encode()),
    ):
        artifact = Artifact(
            **VERSION, artifact_id=new_id(), session_id=sid, mime=media, size_bytes=len(content), sha256=digest(content),
            project_revision=session.project.project_revision if session.project else None, data_mode=session.data_mode,
            source="report", created_at=utc(repo.now), display_name=filename,
        )
        repo.save_artifact(artifact, content)
        artifact_ids.append(artifact.artifact_id)
    result = ReportResult(
        **VERSION, report_id=new_id(), session_id=sid, session_revision=revision, data_mode=session.data_mode,
        markdown_artifact_id=artifact_ids[0], json_artifact_id=artifact_ids[1],
    )
    repo.db.execute("INSERT INTO report_versions VALUES (?,?,?,?,?,?)",
                    (result.report_id, sid, revision, *artifact_ids, canonical(result)))
    return result
