import type {
  AnalysisResult, Artifact, Candidate, CandidateUpdate, CircuitSnapshot, Claim, ClaimGrant,
  CreatedSession, Draft, Expected, FeedbackEvent, Field, GraphView, ImportProject, KnowledgeContextResult, KnowledgeResult,
  LocationResult, Measurement, PcbLocation, PendingFeedback, PublishedPlan, Receipt, SessionView,
  SourceCitation, StagePlan, Task, TaskResult, TestPoint, VisualReference, WaitRequest, WaitResult, WaitState,
} from "./generated/boardtrace.ts";

const disconnected = ["DISCONNECTED", "STORED_ENERGY_SAFE"];
const powered = [
  "BOARD_LIMITS_CONFIRMED", "CURRENT_LIMIT_SET", "REFERENCE_GROUND_CONFIRMED",
  "INSTRUMENT_RATED", "USER_CONFIRMED_SAFE",
];
const unresolved = new Set(["unknown", "unavailable", "skipped", "blocked"]);
const present = <T>(value: T | null | undefined): value is T => value !== null && value !== undefined;
const distinct = (values: readonly unknown[]): boolean => new Set(values).size === values.length;
const includesAll = (target: readonly string[], required: readonly string[]): boolean =>
  required.every((value) => target.includes(value));

function utcKey(value: string): string {
  const [seconds, micros = ""] = value.slice(0, -1).split(".");
  return seconds + "." + micros.padEnd(6, "0");
}

function fieldOptions(field: Field): boolean {
  const select = field.type === "single_select" || field.type === "multi_select";
  return (select ? !!field.options?.length && distinct(field.options) : !present(field.options))
    && (field.type === "measurement") === present(field.unit)
    && (!field.required || (field.type !== "readonly" && field.type !== "visual_reference"));
}

function expectedRange(expected: Expected): boolean {
  const { minimum, maximum, unit, source_ids } = expected;
  if (expected.type === "range") {
    return present(minimum) && present(maximum) && minimum <= maximum && present(unit) && source_ids.length > 0;
  }
  return !present(minimum) && !present(maximum) && !present(unit);
}

function taskGates(task: Task): boolean {
  if (!distinct(task.input_fields.map((field) => field.field_id))
      || (task.status === "BLOCKED") !== present(task.block_reason)
      || (task.kind === "measurement") !== present(task.measurement_kind)) return false;
  if (task.status === "BLOCKED") return true;
  if (["HIGH", "UNKNOWN"].includes(task.risk_level) || task.power_state === "UNKNOWN") return false;
  if (task.kind === "questionnaire") return task.power_state === "NOT_APPLICABLE";
  if (task.capability_status !== "available" || !task.instrument.length) return false;
  if (task.power_state === "NOT_APPLICABLE") return false;
  if (!includesAll(task.safety_prerequisites, task.power_state === "OFF_AND_SAFE" ? disconnected : powered)) {
    return false;
  }
  if (task.measurement_kind === "resistance" || task.measurement_kind === "continuity") {
    if (task.power_state !== "OFF_AND_SAFE") return false;
  }
  if (task.kind !== "measurement") return true;
  if (task.power_state === "ON_CURRENT_LIMITED" && task.expected.type === "unknown") return false;
  return task.test_point?.mapping_status === "confirmed" && present(task.test_point.reference_net)
    && task.conditions.length > 0 && present(task.instrument_setting)
    && (task.expected.type === "unknown" || task.expected.source_ids.length > 0);
}

function planReferences(plan: StagePlan): boolean {
  const tasks = new Map(plan.tasks.map((task) => [task.task_id, task]));
  const candidates = new Set(plan.candidates.map((candidate) => candidate.candidate_id));
  if (tasks.size !== plan.tasks.length || candidates.size !== plan.candidates.length) return false;
  const dependents = new Map<string, string[]>();
  const remaining = new Map<string, number>();
  for (const task of plan.tasks) {
    if (!distinct(task.depends_on) || task.depends_on.some((id) => !tasks.has(id))
        || task.candidate_ids.some((id) => !candidates.has(id))
        || (task.kind !== "questionnaire" && task.status === "READY" && !plan.project_revision)
        || task.visual_refs.some((ref) => ref.project_revision !== plan.project_revision)) return false;
    remaining.set(task.task_id, task.depends_on.length);
    for (const before of task.depends_on) {
      const after = dependents.get(before) ?? [];
      after.push(task.task_id);
      dependents.set(before, after);
    }
  }
  const queue = [...remaining].filter(([, count]) => count === 0).map(([id]) => id);
  for (let index = 0; index < queue.length; index++) {
    for (const dependent of dependents.get(queue[index]) ?? []) {
      const count = (remaining.get(dependent) ?? 0) - 1;
      remaining.set(dependent, count);
      if (count === 0) queue.push(dependent);
    }
  }
  return queue.length === tasks.size;
}

function eventShape(event: FeedbackEvent): boolean {
  if (!distinct(event.results.map((result) => result.task_id))) return false;
  const binding = [event.stage_id, event.plan_version, event.draft_revision];
  const scoped = binding.every(present);
  if (!scoped && binding.some(present)) return false;
  if (event.event_type === "safety_stop") return present(event.notes) && event.results.length === 0;
  return scoped && (event.event_type !== "interim_consultation" || present(event.question));
}

function waitClock(wait: WaitState): boolean {
  const fields = [wait.wait_id, wait.started_at, wait.deadline_at, wait.effective_wait_sec];
  if (wait.state !== "WAIT_ACTIVE" && wait.state !== "WAIT_EXPIRED") return !fields.some(present);
  return present(wait.wait_id) && present(wait.started_at) && present(wait.deadline_at)
    && !!wait.effective_wait_sec && utcKey(wait.started_at) < utcKey(wait.deadline_at)
    && wait.timeout_source !== "unknown";
}

function claimClock(claim: Claim): boolean {
  const start = utcKey(claim.claimed_at);
  const end = utcKey(claim.expires_at);
  const ack = present(claim.begin_ack_at) ? utcKey(claim.begin_ack_at) : null;
  return start < end && (claim.status !== "CLAIMED" || !ack)
    && (!["PROCESSING", "COMMITTED"].includes(claim.status) || !!ack)
    && (!ack || (start <= ack && ack < end));
}

function sessionStatus(session: SessionView): boolean {
  const analyzing = session.run_state === "ANALYZING";
  const finished = session.run_state === "FINISHED";
  return present(session.stage_id) === present(session.plan_version)
    && (!session.project || (session.project.mode === "mock") === (session.data_mode === "mock"))
    && analyzing === (session.analysis_status === "ANALYZING")
    && (!analyzing || (present(session.begin_ack_at) && present(session.pending_event_id)))
    && finished === (session.phase === "DONE") && finished === present(session.finish_reason)
    && (session.manual_resume_required !== "yes" || present(session.resume_hint));
}

function nextPlan(result: AnalysisResult): boolean {
  if (!distinct(result.candidate_updates.map((item) => item.candidate_id))) return false;
  if ((result.proposed_phase === "DONE") !== present(result.finish_reason)) return false;
  const plan = result.next_plan;
  return !plan || (result.outcome !== "safety_blocked" && plan.session_id === result.session_id
    && plan.data_mode === result.data_mode && plan.project_revision === result.based_on_project_revision
    && plan.plan_version === (result.based_on_plan_version ?? 0) + 1 && plan.phase === result.proposed_phase);
}

function locationMapping(location: PcbLocation): boolean {
  const coordinates = [location.x, location.y, location.unit, location.coordinate_frame];
  if (location.mapping_status !== "confirmed") return !coordinates.some(present);
  return [...coordinates, location.pad_id, location.layer].every(present) && location.side !== "unknown";
}

function circuitIntegrity(circuit: CircuitSnapshot): boolean {
  const components = new Map(circuit.components.map((item) => [item.refdes, item]));
  const pins = new Map(circuit.pins.map((item) => [item.id, item]));
  const nets = new Map(circuit.nets.map((item) => [item.id, item]));
  const pinLocators = new Set(circuit.pins.map((pin) => JSON.stringify([pin.refdes, pin.pin_number])));
  return (circuit.source === "mock") === (circuit.data_mode === "mock")
    && components.size === circuit.components.length && pins.size === circuit.pins.length
    && nets.size === circuit.nets.length
    && circuit.components.every((item) => distinct(item.pin_ids)
      && item.pin_ids.every((id) => pins.get(id)?.refdes === item.refdes))
    && circuit.nets.every((item) => distinct(item.pin_ids)
      && item.pin_ids.every((id) => pins.get(id)?.net_id === item.id))
    && circuit.pins.every((pin) => components.get(pin.refdes)?.pin_ids.includes(pin.id)
      && (!pin.net_id || nets.get(pin.net_id)?.pin_ids.includes(pin.id)))
    && circuit.pcb_locations.every((item) => pinLocators.has(JSON.stringify([item.refdes, item.pin_number])))
    && circuit.visual_refs.every((ref) => ref.project_revision === circuit.project_revision);
}

function graphIntegrity(graph: GraphView): boolean {
  const nodes = new Map(graph.nodes.map((node) => [node.id, node.kind]));
  const modules = new Set(graph.modules.map((item) => item.module_id));
  return nodes.size === graph.nodes.length && modules.size === graph.modules.length
    && graph.edges.every((edge) => nodes.get(edge.source) === "pin"
      && nodes.get(edge.target) === (edge.kind === "belongs_to" ? "component" : "net"))
    && graph.modules.every((item) => item.members.every((member) => nodes.has(member)))
    && graph.dependencies.every((edge) => modules.has(edge.source_module) && modules.has(edge.target_module));
}

function knowledgeSources(result: KnowledgeResult): boolean {
  const sources = new Map(result.sources.map((source) => [source.source_id, source]));
  return sources.size === result.sources.length && distinct(result.rules.map((rule) => rule.rule_id))
    && result.rules.every((rule) => rule.source_ids.every((id) => {
      const source = sources.get(id);
      return source && (rule.review_state !== "verified_source" || source.review_state === "verified_source");
    }));
}

function normalizedFeedback(feedback: FeedbackEvent): string {
  const copy = {
    ...feedback, notes: feedback.notes ?? null, question: feedback.question ?? null,
    results: feedback.results.map((result) => ({
      ...result,
      reason: result.reason ?? null,
      instrument: result.instrument ?? null,
      confirmed_safety: result.confirmed_safety ?? [],
      conditions: result.conditions ? {
        observed_at: null, description: null, reference_net: null, instrument_setting: null,
        ...result.conditions,
      } : null,
      values: Object.fromEntries(Object.entries(result.values).map(([key, value]) => [
        key, isMeasurement(value) ? { reason: null, ...value } : value,
      ])),
    })),
  };
  return JSON.stringify(copy, (_key, value: unknown) =>
    value && typeof value === "object" && !Array.isArray(value)
      ? Object.fromEntries(Object.entries(value).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0))
      : value);
}

function claimBinding(grant: ClaimGrant): boolean {
  return grant.claim.event_id === grant.event.event_id && grant.evidence.event_id === grant.event.event_id
    && grant.evidence.evidence_snapshot_id === grant.event.evidence_snapshot_id
    && grant.claim.session_id === grant.event.feedback.session_id
    && normalizedFeedback(grant.evidence.submitted) === normalizedFeedback(grant.event.feedback);
}

type Guard = (value: unknown) => boolean;
// Ajv calls these guards after it has validated the JSON shape of a model.
const typed = <T>(check: (value: T) => boolean): Guard => (value) => check(value as T);

export const semanticChecks = new Map<string, Guard>(Object.entries({
  AnalysisResult: typed(nextPlan),
  Artifact: typed((item: Artifact) => item.source !== "mock" || item.data_mode === "mock"),
  Candidate: typed((item: Candidate) => item.state !== "confirmed" || item.evidence_ids.length > 0),
  CandidateUpdate: typed((item: CandidateUpdate) => item.state !== "confirmed" || item.supports.length > 0),
  CircuitSnapshot: typed(circuitIntegrity),
  Claim: typed(claimClock),
  ClaimGrant: typed(claimBinding),
  CreatedSession: typed((item: CreatedSession) => item.workspace_url === "/workspace/" + item.session.session_id),
  Draft: typed((item: Draft) => distinct(item.results.map((result) => result.task_id))),
  Expected: typed(expectedRange),
  FeedbackEvent: typed(eventShape),
  Field: typed(fieldOptions),
  GraphView: typed(graphIntegrity),
  ImportProject: typed((item: ImportProject) => item.source === "authorized_copy"
    ? present(item.authorization_id) && !present(item.artifact_id)
    : present(item.artifact_id) && !present(item.authorization_id)),
  KnowledgeResult: typed(knowledgeSources),
  KnowledgeContextResult: typed((item: KnowledgeContextResult) => knowledgeSources(item)
    && item.matches.length === item.rules.length
    && item.matches.every((match, index) => match.rule_id === item.rules[index].rule_id)),
  LocationResult: typed((item: LocationResult) => item.visuals.every((ref) => ref.project_revision === item.project_revision)),
  Measurement: typed((item: Measurement) => item.state === "measured"
    ? item.value !== null : item.value === null && present(item.reason)),
  PcbLocation: typed(locationMapping),
  PendingFeedback: typed((item: PendingFeedback) => item.manual_resume_required !== "yes" || present(item.resume_hint)),
  PublishedPlan: typed((item: PublishedPlan) => item.workspace_url === "/workspace/" + item.plan.session_id),
  Receipt: typed((item: Receipt) => (item.event_status === "PROCESSING") === (item.analysis_status === "ANALYZING")
    && (item.event_status === "DONE") === (item.analysis_status === "DONE")
    && (item.manual_resume_required !== "yes" || present(item.resume_hint))),
  SessionView: typed(sessionStatus),
  SourceCitation: typed((item: SourceCitation) => present(item.url) || present(item.artifact_id)),
  StagePlan: typed(planReferences),
  Task: typed(taskGates),
  TaskResult: typed((item: TaskResult) => (!unresolved.has(item.status) || present(item.reason))
    && distinct(item.attachment_ids) && distinct(item.confirmed_safety ?? [])),
  TestPoint: typed((item: TestPoint) => item.mapping_status !== "confirmed" || !!(item.refdes || item.net)),
  VisualReference: typed((item: VisualReference) => !present(item.overlay) || item.mapping_status === "confirmed"),
  WaitRequest: typed((item: WaitRequest) => (item.host_timeout_sec === null) === (item.host_timeout_source === "unknown")),
  WaitResult: typed((item: WaitResult) => (item.outcome === "event") === present(item.grant)
    && (item.outcome !== "timeout" || item.wait.state === "WAIT_EXPIRED")
    && (item.manual_resume_required !== "yes" || present(item.resume_hint))),
  WaitState: typed(waitClock),
}));

type Value = TaskResult["values"][string];
const isMeasurement = (value: Value): value is Measurement =>
  value !== null && typeof value === "object" && !Array.isArray(value);

function fieldValue(field: Field, value: Value, attachments: string[]): boolean {
  switch (field.type) {
    case "single_select": return typeof value === "string" && !!field.options?.includes(value);
    case "multi_select": return Array.isArray(value) && distinct(value) && includesAll(field.options ?? [], value);
    case "number": return typeof value === "number" && Number.isFinite(value);
    case "measurement": return isMeasurement(value) && value.unit === field.unit;
    case "text":
    case "textarea": return typeof value === "string";
    case "checkbox": return typeof value === "boolean";
    case "attachment": return Array.isArray(value) && includesAll(attachments, value);
    default: return false;
  }
}

export function feedbackMatchesPlan(plan: StagePlan, event: FeedbackEvent): boolean {
  if (event.session_id !== plan.session_id || event.data_mode !== plan.data_mode) return false;
  if (event.event_type === "safety_stop") return true;
  if (event.stage_id !== plan.stage_id || event.plan_version !== plan.plan_version
      || event.project_revision !== plan.project_revision) return false;
  const eventPhase = { intake_submission: "INTAKE", repair_feedback: "REPAIR", verification_feedback: "VERIFY" };
  const phase = eventPhase[event.event_type as keyof typeof eventPhase];
  if (phase && plan.phase !== phase) return false;
  const interim = event.event_type === "interim_consultation";
  if (interim && !plan.submit_policy.allow_interim) return false;
  const results = new Map(event.results.map((result) => [result.task_id, result]));
  const tasks = new Map(plan.tasks.map((task) => [task.task_id, task]));
  if (!interim && plan.tasks.some((task) => {
    const result = results.get(task.task_id);
    return task.required && (!result || result.status === "unanswered");
  })) return false;
  return event.results.every((result) => {
    const task = tasks.get(result.task_id);
    if (!task) return false;
    const measured = result.status === "normal" || result.status === "abnormal";
    if (measured && task.status !== "READY") return false;
    if (measured && task.kind !== "questionnaire" && (!result.instrument || !task.instrument.includes(result.instrument)
        || task.power_state !== result.power_state || !includesAll(result.confirmed_safety ?? [], task.safety_prerequisites))) {
      return false;
    }
    const fields = new Map(task.input_fields.map((field) => [field.field_id, field]));
    if (Object.entries(result.values).some(([key, value]) => {
      const field = fields.get(key);
      return !field || !fieldValue(field, value, result.attachment_ids);
    })) return false;
    return !measured || task.input_fields.every((field) => {
      if (!field.required) return true;
      const value = result.values[field.field_id];
      return present(value) && (typeof value !== "string" || !!value.trim())
        && (!Array.isArray(value) || value.length > 0) && (!isMeasurement(value) || value.state === "measured");
    });
  });
}
