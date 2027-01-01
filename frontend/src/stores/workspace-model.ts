import type { Draft, FeedbackEvent, Receipt, SessionView, StagePlan, Task, TaskResult } from "../contracts/generated/boardtrace.ts";
import { version } from "../api/workspace.ts";

export const phaseText: Record<SessionView["phase"], string> = {
  INTAKE: "初始问询", DESIGN_REVIEW: "设计核查", PHYSICAL_TEST: "实物检查", REPAIR: "维修记录",
  VERIFY: "复测验证", REPORT: "报告整理", DONE: "会话结束",
};

export const resultText: Record<TaskResult["status"], string> = {
  unanswered: "待填写", normal: "正常 / 已填写", abnormal: "异常", unknown: "情况不明",
  unavailable: "无法测量", skipped: "跳过", blocked: "已阻塞",
};

export const safetyText: Record<string, string> = {
  DISCONNECTED: "已断开供电", STORED_ENERGY_SAFE: "已核实储能安全", BOARD_LIMITS_CONFIRMED: "已核实板卡限制",
  CURRENT_LIMIT_SET: "已设置限流", REFERENCE_GROUND_CONFIRMED: "已核实参考地", INSTRUMENT_RATED: "仪器额定值适用",
  USER_CONFIRMED_SAFE: "已自行确认操作安全",
};

export const powerText: Record<Task["power_state"], string> = {
  NOT_APPLICABLE: "不涉及供电", OFF_AND_SAFE: "断电且储能安全", ON_CURRENT_LIMITED: "限流下供电", UNKNOWN: "未知",
};

export function emptyDraft(plan: StagePlan): Draft {
  const { session_id, stage_id, plan_version, project_revision, data_mode } = plan;
  return { schema_version: version, session_id, stage_id, plan_version, project_revision, data_mode, draft_revision: 0, results: [] };
}

export function emptyResult(task: Task): TaskResult {
  return {
    task_id: task.task_id, status: "unanswered", values: {}, power_state: task.power_state,
    attachment_ids: [], confirmed_safety: [], conditions: task.test_point?.reference_net
      ? { reference_net: task.test_point.reference_net } : null,
  };
}

export function matchesPlan(draft: Draft, plan: StagePlan) {
  return draft.session_id === plan.session_id && draft.plan_version === plan.plan_version
    && draft.stage_id === plan.stage_id && draft.project_revision === plan.project_revision && draft.data_mode === plan.data_mode;
}

function signature(task: Task) {
  const { kind, status, power_state, risk_level, test_point, conditions, expected, input_fields,
    instrument, instrument_setting, measurement_kind, safety_prerequisites, depends_on } = task;
  return JSON.stringify({ kind, status, power_state, risk_level, test_point, conditions, expected, input_fields,
    instrument, instrument_setting, measurement_kind, safety_prerequisites, depends_on });
}

export function unchangedTasks(before: StagePlan, after: StagePlan): Set<string> {
  if (before.project_revision !== after.project_revision || before.data_mode !== after.data_mode) return new Set();
  const known = new Map(before.tasks.map((task) => [task.task_id, signature(task)]));
  return new Set(after.tasks.filter((task) => known.get(task.task_id) === signature(task)).map((task) => task.task_id));
}

export function completeEventType(plan: StagePlan): FeedbackEvent["event_type"] {
  if (plan.phase === "INTAKE") return "intake_submission";
  if (plan.phase === "REPAIR") return "repair_feedback";
  if (plan.phase === "VERIFY") return "verification_feedback";
  return "stage_submission";
}

export function numericValue(raw: string): number | null {
  const number = Number(raw.trim());
  return /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(raw.trim()) && Number.isFinite(number) ? number : null;
}

export function recoveryText(sid: string, eventId: string) {
  return `$pcb-diagnosis 继续诊断会话 ${sid}，处理反馈事件 ${eventId}，先检查是否正在处理或已完成。`;
}

export function waitDisplay(view: SessionView, online: boolean, serverNow: number, receipt?: Receipt) {
  const wait = view.wait;
  const remaining = online && wait.state === "WAIT_ACTIVE" && wait.deadline_at
    ? Math.max(0, Math.ceil((Date.parse(wait.deadline_at) - serverNow) / 1000)) : null;
  const pending = view.pending_event_id;
  if (view.run_state === "SAFETY_STOPPED" && online) {
    return { label: "已安全停止", hint: "操作保持阻塞，等待用户复核。", remaining, level: "danger" };
  }
  if (!online) {
    return { label: "连接状态未知", hint: pending || receipt
      ? "先确认 Codex 是否已开始；需要恢复时使用同一反馈编号。"
      : "重新连接后刷新会话。当前没有可靠的等待截止时间。", remaining, level: "warning" };
  }
  if (view.run_state === "ANALYZING" && view.begin_ack_at) {
    return { label: "AI 已接收，分析中", hint: "服务已确认开始，无需手动重复提交。", remaining, level: "active" };
  }
  if (remaining !== null && remaining > 0) {
    return { label: pending ? "反馈已保存，等待确认" : "正在等待反馈", hint: "暂不需要手动恢复。服务截止后仍可提交。",
      remaining, level: "active" };
  }
  if (pending && view.manual_resume_required === "unknown" && wait.state !== "WAIT_ACTIVE") {
    return { label: "已领取，等待分析确认", hint: "暂勿重复发送。若领取失效，请使用同一反馈编号恢复。", remaining, level: "active" };
  }
  if (pending) return { label: "反馈已保存，待恢复", hint: "请在 Codex 手动继续，先核对该反馈是否已被处理。", remaining, level: "warning" };
  if (wait.state === "WAIT_EXPIRED" || remaining === 0) {
    return { label: "等待已截止", hint: "仍可提交，保存后可在 Codex 手动继续。", remaining, level: "warning" };
  }
  if (view.analysis_status === "DONE") {
    return { label: "分析结果已保存", hint: "无需手动恢复。查看最新建议或当前计划。", remaining, level: "ready" };
  }
  return { label: "未启用自动等待", hint: "提交成功后，请按回执在 Codex 手动继续。", remaining, level: "neutral" };
}
