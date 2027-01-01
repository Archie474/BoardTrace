from html import escape
import json
import re

from ..domain.constraints import VERSION, canonical, digest, new_id, utc
from ..persistence.repository import Repository
from ..schemas.api import ReportResult
from ..schemas.eda import Artifact
from .context import design_references, history_at, knowledge_references


def text(value: str) -> str:
    flattened = " ".join(value.split())
    return re.sub(r"([\\`*_{}\[\]()#+!|~.\-])", r"\\\1", escape(flattened, quote=True))


def evidence_lines(evidence, plans):
    feedback = evidence["submitted"]
    plan_version = feedback["plan_version"]
    tasks = plans.get(plan_version, {})
    lines = [f"- 证据 {evidence['evidence_snapshot_id']} · {feedback['event_type']} · 计划 {plan_version or '无'}"]
    for key in ("question", "notes"):
        if feedback.get(key):
            lines.append(f"  - {text(feedback[key])}")
    for result in feedback["results"]:
        task = tasks.get(result["task_id"], {})
        lines.append(f"  - {text(task.get('title', result['task_id']))} · {result['status']} · "
                     f"仪器 {result['instrument'] or '未知'} · 供电 {result['power_state']}")
        point = task.get("test_point")
        if point:
            locator = "/".join(item for item in (point.get("refdes"), point.get("pin"), point.get("net")) if item)
            lines.append(f"    - 设计测点 {text(locator or '未知')} · {point['mapping_status']} · "
                         f"参考端 {text(point.get('reference_net') or '未知')}")
        conditions = result.get("conditions") or {}
        if any(conditions.values()):
            for key, label in (("observed_at", "观察时间"), ("description", "实际工况"),
                               ("instrument_setting", "仪器设置"), ("reference_net", "实际参考端")):
                value = conditions.get(key)
                if value:
                    lines.append(f"    - {label} {text(value if isinstance(value, str) else canonical(value))}")
        else:
            lines.append("    - 实际工况 未记录")
        if result.get("reason"):
            lines.append(f"    - 原因 {text(result['reason'])}")
        for field, value in result["values"].items():
            if isinstance(value, dict) and "raw_text" in value:
                reading = f"{value['value']} {value['unit']}" if value["state"] == "measured" else "未知"
                line = f"    - {text(field)} · {text(reading)} · 原始输入 {text(value['raw_text'])}"
                if value.get("reason"):
                    line += f" · {text(value['reason'])}"
                lines.append(line)
            elif value is not None:
                lines.append(f"    - {text(field)} · {text(value if isinstance(value, str) else canonical(value))}")
    return lines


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
        if review:
            finish_review = json.loads(review["payload"])["reason"]
    records = history_at(repo, sid, revision)
    design = design_references(repo, session, records)
    knowledge = knowledge_references(session.data_mode, records)
    known = [item.label for item in session.candidate_summary if item.state == "confirmed"]
    open_items = [item.label for item in session.candidate_summary if item.state not in {"confirmed", "excluded"}]
    excluded = [item.label for item in session.candidate_summary if item.state == "excluded"]
    data = {
        **VERSION, "session": session.model_dump(mode="json"), "data_mode": session.data_mode,
        "reported_revision": revision, "confirmed_faults": known, "unresolved_candidates": open_items,
        "user_request": user_request, "finish_reason": session.finish_reason,
        "finish_review_reason": finish_review, "records": records, "excluded_candidates": excluded,
        "project_revision": session.project.project_revision if session.project else None, "design_references": design,
        "knowledge_references": knowledge,
    }
    lines = [
        "# BoardTrace 诊断报告", "", f"- 资料模式 {session.data_mode}",
        f"- 会话 {sid} · 修订 {revision}", f"- 业务阶段 {session.phase}",
        f"- 当前工程修订 {data['project_revision'] or '未知'}",
        f"- 结束原因 {session.finish_reason or '尚未结束'}", f"- 用户描述 {text(user_request)}",
    ]
    if finish_review:
        lines.append(f"- 用户确认 {text(finish_review)}")
    lines.extend(["", "## 已经确认的故障", ""])
    lines.extend([f"- {text(label)}" for label in known] or ["- 无已确认故障"])
    lines.extend(["", "## 尚未排除的候选", ""])
    lines.extend([f"- {text(label)}" for label in open_items] or ["- 当前无未排除的候选记录"])
    lines.extend(["", "## 已排除的候选", ""])
    lines.extend([f"- {text(label)}" for label in excluded] or ["- 无已排除记录"])
    lines.extend(["", "## 设计与知识来源", ""])
    if not design:
        lines.append("- 无已绑定设计快照")
    for item in design:
        lines.append(f"- 工程 {item['project_revision']} · 快照 {item['snapshot_id']} · {item['source']}"
                     f" · 实板版次 {text(item['board_revision'] or '未知')} · {item['completeness']}")
        lines.extend(f"  - {text(warning)}" for warning in item["warnings"])
        lines.extend(f"  - {text(source['source_ref'])} · {source['kind']}"
                     + (f" · 资源 {source['artifact_id']}" if source["artifact_id"] else "")
                     for source in item["provenance"])
    for rule in knowledge["rules"]:
        lines.append(f"- 规则 {text(rule['rule_id'])} · {text(rule['version'])} · {rule['review_state']}"
                     f" · 来源 {', '.join(text(key) for key in rule['source_ids']) or '未知'}")
    for source in knowledge["sources"]:
        lines.append(f"- {text(source['source_id'])} · {text(source['title'])} · {text(source['revision'])}"
                     f" · {text(source['locator'])}")
    unresolved_refs = knowledge["unresolved_rule_ids"] + knowledge["unresolved_source_ids"]
    if unresolved_refs:
        lines.append("- 未解析来源 " + ", ".join(text(key) for key in unresolved_refs))
    lines.extend(["", "## 证据与分析记录", ""])
    plans = {record["payload"]["plan_version"]: {task["task_id"]: task for task in record["payload"]["tasks"]}
             for record in records if record["kind"] == "plan"}
    for record in records:
        item = record["payload"]
        if record["kind"] == "plan":
            lines.append(f"- 计划 {item['plan_version']} · {item['phase']} · {text(item['title'])}")
        elif record["kind"] == "evidence":
            lines.extend(evidence_lines(item, plans))
        elif record["kind"] == "analysis":
            lines.append(f"- 分析 {item['analysis_id']} · 反馈 {item['event_id']} · {item['outcome']}"
                         f" · {text(item['advice'])}")
            for update in item["candidate_updates"]:
                lines.append(f"  - 候选 {update['candidate_id']} · {update['state']} · {text(update['reason'])}")
                for key, label in (("supports", "支持"), ("contradicts", "反证")):
                    if update[key]:
                        lines.append(f"    - {label} " + ", ".join(update[key]))
            lines.extend(f"  - {text(note)}" for note in item["report_updates"])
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
