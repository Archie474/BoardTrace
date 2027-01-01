# BoardTrace 数据与通信契约 1.0

适用于本地 FastAPI、Python MCP 和 Vue。字段权威源是 [Pydantic 模型](../backend/boardtrace/schemas/)。[JSON Schema](schemas/bundle.json) 使用 Draft 2020-12。每个公共模型有独立入口，与 `bundle.json` 一起分发，引用 ID 是本地标识。前端从 schema 生成 TypeScript，并在运行时用 Ajv 和语义校验验证原始 JSON。Schema 的 `x-boardtrace-model` 标注跨字段校验，如任务 DAG、测量前提、关联 ID 与来源一致性。

## 传输与版本

- REST 前缀 `/api/v1`，JSON 使用 UTF-8 和命名字段。请求通过 `X-BoardTrace-Schema-Version: 1.0` 声明版本，JSON 正文或 multipart 的 JSON 元数据也须携带同值。浏览器 EventSource 用 `schema_version=1.0` 查询参数。每个独立 JSON 响应、错误和 SSE data 都有 `schema_version`。列表嵌套对象保留自己的版本。Task、Field 等内嵌对象继承消息的版本。
- 当前只支持已知 wire profile `1.0`。不支持的版本回 HTTP 409 `VERSION_MISMATCH`，details 提供支持的版本。未来同 major 兼容时，服务须能按双方选定的旧 profile 序列化、验证字段。新 profile 可扩展可选字段，旧 profile 继续拒绝未知字段。破坏性变更需要新 major、ADR 和迁移方案。
- 外部 UUID 用小写标准文本。EDA 器件/引脚/网名和 KB 规则 ID 用各自的结构化业务标识。服务时间使用 UTC `Z` ISO 8601。等待使用服务真实开始时刻和 monotonic 截止。
- `session_revision` 是会话持久修订，`plan_version` 在会话内递增，`draft_revision` 按当前计划独立递增。未发布计划时 stage 和 plan_version 为 null。计划绑定 `(session_id, stage_id, plan_version, project_revision, data_mode)`。工程 revision 是 `sha256:<64位小写hex>`，无工程为 null。重新确认并导入工程后，旧计划退出当前视图，历史不覆盖。测点、工况、预期变化时分配新任务 UUID。
- 数字接受有限 JSON number，包括 0 和负值。数值栏位不会自动解析字符串、布尔值或缺失值。Measurement 保留 `raw_text`、单位和测量状态。`unknown` 使用 null 并附原因。仪器、工况、参考点和证据关联随任务结果保存。
- 原型及夹具使用 `data_mode=mock`。真实会话只能关联 `real` 工程/计划/证据，任何 mock 输出必须保持来源标签。
- 浏览器使用本机 Cookie 对单会话授权，写请求验证 Origin 和 CSRF。MCP 用服务签发的本机凭据访问 REST。Agent 的文字不能替代用户对工程、供电或物理操作的授权。服务检查资源归属。MCP 和 UI 通过 REST 访问本地文件元数据、证据与状态。

## REST 路由

`{s}` 表示 `/sessions/{sid}`，`{id}` 为资源 UUID。角色 `A` 是具备本机授权的 MCP/Agent，`U` 是具备该会话权限的网页用户。表内列出路由特有的错误，通用错误在下方。请求和响应模型可在 [schema 目录](schemas/) 按名称查阅。

| 方法和路径 | 角色 / MCP 工具 | 请求 → 响应 | 特有错误与幂等 |
| --- | --- | --- | --- |
| GET `/health` | loopback / get_service_status | 版本头 → Health | 200。只读。探活不区分具体会话。 |
| POST `/sessions` | A / create_session | CreateSession → CreatedSession 201 | 按 request_id 返回原会话。复用 ID 且内容不同回 409。 |
| GET `/sessions` | A / list_sessions | cursor、limit → SessionPage | 200。授权范围内分页，只读。 |
| GET `{s}` | A、U / get_session | sid → SessionView | 200 或 404，只读。 |
| GET `{s}/history` | A、U / get_history | cursor、limit → HistoryPage | 200 或 404，只读。包含历史计划、证据、反馈和分析，保留原版本。 |
| POST `{s}/browser-access` | A / issue_workspace_ticket | 空正文 → BrowserTicket 201 | 一次性短期票据。仅交给需要访问该会话的本机用户。 |
| POST `/browser/exchange` | 同源浏览器 | BrowserExchange → BrowserContext 200 | 消费票据并设置该会话路径下的 HttpOnly Cookie。过期或使用过的票据回 401。 |
| GET `{s}/browser-context` | U | sid → BrowserContext 200 | 页面刷新后凭 Cookie 取得 CSRF token。 |
| POST `{s}/reviews` | U | UserReviewRequest → UserReview 201 | 409 STALE_SESSION/INVALID_TRANSITION。记录显式用户复核，凭 Cookie、Origin 和 CSRF 授权。 |
| POST `{s}/project/import` | A / import_project | ImportProject → ImportedProject 200 | 409 STALE_SESSION。412 SAFETY_BLOCKED。501 NOT_SUPPORTED。request_id 幂等。输入为授权 UUID 或上传 artifact_id，要求用户确认板卡版次。 |
| POST `{s}/eda/capture` | A / capture_eda_snapshot | CaptureRequest → CircuitSnapshot 200 | 409 STALE_SESSION。503 EDA_NOT_AVAILABLE。422 EDA_PARTIAL_DATA。501 NOT_SUPPORTED。request_id 同请求复用已保存快照。可消费的缺失数据按 partial 返回 200。 |
| GET `{s}/circuit` | A / read_eda_project | 可选 snapshot_id，缺省当前 → CircuitSnapshot | 200 或 404。无当前快照时 501。只读已保存快照。 |
| GET `{s}/eda/locations` | A、U / get_test_point | snapshot_id、refdes/pin_number/net_id 中至少一项 → LocationResult | 200 或 404。只读。已知引脚缺少验证坐标时返回 unknown。 |
| POST `{s}/graph/analyze` | A / analyze_topology | GraphQuery → GraphView 200 | 409 STALE_PROJECT。只读计算、可重试，按请求限制深度与结果体积。 |
| POST `/knowledge/search` | A / lookup_knowledge | KnowledgeQuery → KnowledgeResult 200 | 只读，可重试。无命中时返回空集合。 |
| POST `/knowledge/search/context` | A / lookup_knowledge_context | KnowledgeContextQuery → KnowledgeContextResult 200 | 只读，可重试。返回命中原因、未确认条件、FMEA 和模板状态。 |
| POST `/knowledge/calculate` | A / calculate_circuit | CalculationRequest → CalculationResult 200 | 只读，可重试。参数缺失或不适用可用结构化结果表达。非法消息或未注册 ID 返回 422。 |
| POST `{s}/plans` | A / publish_stage | PublishPlan → PublishedPlan 201 | 409 STALE_SESSION/STALE_PLAN/STALE_PROJECT/INVALID_TRANSITION。412 SAFETY_BLOCKED。request_id 幂等，发布时检查版本绑定。 |
| GET `{s}/plans/current` | A、U / get_current_plan | sid → StagePlan | 200 或 404。只读，缺少已发布计划时 404。 |
| GET `{s}/drafts` | U | 当前计划 → Draft | 200 或 404。还未保存时返回 revision 0 和空结果。 |
| PATCH `{s}/drafts` | U | Draft，draft_revision 作为期望值 → Draft 200 | 409 STALE_PLAN/STALE_DRAFT。当前 revision 下整体写入一个草稿，重复请求先读取确认，永不静默覆盖。 |
| POST `{s}/attachments` | U | multipart，file + AttachmentRequest JSON meta → Artifact 201 | 409 STALE_PROJECT。413 PAYLOAD_TOO_LARGE。415 UNSUPPORTED_MEDIA_TYPE。request_id 与 Blob 摘要共同参与去重。 |
| GET `{s}/artifacts/{id}` | A、U / get_artifact_metadata | artifact UUID，默认元数据 → Artifact | 200 或 404。`content=1` 返回已授权字节，类型按白名单。不接受文件名、路径或远程 URL。只读。 |
| POST `{s}/events` | U | FeedbackEvent → Receipt 201 | 409 STALE_PLAN/STALE_DRAFT/STALE_PROJECT/FEEDBACK_IN_PROGRESS/SUBMISSION_CONFLICT。412 SAFETY_BLOCKED。submission_id 同内容重试 200 返回同一事件。 |
| GET `{s}/pending` | A / get_pending_feedback | cursor、limit。可选 event_id 精确查找 → PendingFeedback | 200 或 404。只读，返回待处理状态。精确指定时可读已处理状态。 |
| POST `{s}/wait` | A / wait_for_feedback | WaitRequest → WaitResult 200 | 409 WAIT_ALREADY_ACTIVE。wait_id 不能启动第二个等待。已有同请求通过服务记录返回同一最终结果或明确仍活动。到期为结构化 200 outcome timeout。 |
| POST `{s}/claims` | A / claim_feedback | ClaimRequest → ClaimGrant 201 | 409 EVENT_ALREADY_CLAIMED/CLAIM_EXPIRED/INVALID_TRANSITION。412 SAFETY_BLOCKED。request_id 同请求只返回原领取，失效后需读当前状态并用新 ID。 |
| POST `{s}/analysis/begin` | A / begin_analysis | ClaimAction → Claim 200 | 409 CLAIM_EXPIRED/STALE_PLAN/STALE_PROJECT/INVALID_TRANSITION。412 SAFETY_BLOCKED。重复 begin 返回原 ack，开始时刻只写一次。 |
| POST `{s}/analysis/commit` | A / commit_analysis | AnalysisResult → CommittedAnalysis 200 | 409 CLAIM_EXPIRED/STALE_PLAN/STALE_PROJECT/ANALYSIS_ALREADY_COMMITTED/INVALID_TRANSITION。412 SAFETY_BLOCKED。analysis_id 同内容返回原 commit。 |
| POST `{s}/analysis/renew` | A / renew_analysis_claim | ClaimAction → Claim 200 | 409 CLAIM_EXPIRED/INVALID_TRANSITION。412 SAFETY_BLOCKED。需当前 lease_revision，request_id 去重。服务限制总租约。 |
| POST `{s}/analysis/release` | A / release_analysis_claim | ReleaseClaim → Claim 200 | 409 CLAIM_EXPIRED/INVALID_TRANSITION。需 owner 和 lease_revision。请求重放返回原释放回执，事件按规则可重新排队。 |
| GET `{s}/stream` | U | schema_version、可选 Last-Event-ID → text/event-stream | 200。授权过期重新建立会话连接。GET 不修改 FSM。 |
| POST `{s}/reports` | A / generate_report | ReportRequest → ReportResult 201 | 404 NOT_FOUND。409 IDEMPOTENCY_CONFLICT。用 request_id 固定目标 revision，重试复用 Markdown/JSON artifact ID。 |
| GET `{s}/reports/latest` | A、U / get_latest_report | 可选 session_revision（REST）→ ReportResult 200 | 按最大已报告修订读取。指定修订时精确匹配，404 表示该范围没有已保存的报告。 |
| GET `{s}/reports/{id}/share` | A、U | format=markdown 或 json → 脱敏摘要文件 | 绑定已保存报告的修订，跨会话报告 ID 返回 404。默认 Markdown。 |
| GET `/capabilities` | A / get_service_capabilities | 版本头 → Capabilities 200 | serial_capture 和 firmware_project 均为 false。 |
| GET `{s}/serial-capture`、`{s}/firmware-project` | A、U | 预留 | 授权后返回 501 NOT_SUPPORTED。SignalCapture 和 FirmwareProjectRef 为预留模型。 |
| POST `{s}/pause` | A、U / pause_session | PauseRequest → SessionView 200 | 409 STALE_SESSION/INVALID_TRANSITION。412 SAFETY_BLOCKED。支持 pause 和显式 resume。按 request_id 去重。 |

REST 列表 limit 默认 50、最大 100。cursor 是服务生成并限制于当前会话/查询的标记。Graph depth 默认 1、最大 8。读取快照及查询响应体积限制由 T02/T06 实测，并在超限时回 413。MCP 通过 `structuredContent` 和等值的 JSON 文本输出表中模型或下述集合结果。业务失败用 `isError: true` 输出 Error，保留 code、retryable、current_revision 和通过脱敏校验的 details。服务内部堆栈、Agent 凭据和文件路径留在本机。

MCP 的 `capture_eda_snapshot`、`read_eda_project` 和 `analyze_topology` 对大于 40 KiB 的已验证结果输出集合摘要，包含 `session_id`、`snapshot_id`、`project_revision`、`data_mode`、各集合计数和有限条告警。需要具体条目时，在 `read_eda_project` 或 `analyze_topology` 中绑定同一快照并传 `section`、`offset` 和 `limit`，按 `next_offset` 继续。`next_offset: null` 表示该集合已读完。`limit` 默认 20、最大 100，条目总字节数达到上限时页面可能提前结束。MCP 的 REST 响应读取上限为 8 MiB，REST 数据模型仍使用契约 1.0。

| HTTP | 通用错误语义 |
| --- | --- |
| 401 / 403 / 404 | UNAUTHENTICATED / FORBIDDEN / NOT_FOUND。会话或附件跨授权访问返回不泄露存在性的 404。 |
| 409 | VERSION_MISMATCH、STALE_*、IDEMPOTENCY_CONFLICT、SUBMISSION_CONFLICT、INVALID_TRANSITION 或当前等待/分析冲突。资源已变更时返回当前修订用于刷新。 |
| 412 | SAFETY_BLOCKED。继续前需要可追溯的用户安全复核。 |
| 413 / 415 / 422 | PAYLOAD_TOO_LARGE / UNSUPPORTED_MEDIA_TYPE / INVALID_REQUEST。可修正的字段问题列在 details。EDA_PARTIAL_DATA 可在缺失数据无法完成请求时返回 422。 |
| 500 / 501 / 503 / 504 | INTERNAL_ERROR / NOT_SUPPORTED / SERVICE_UNAVAILABLE 或 EDA_NOT_AVAILABLE / MCP_TIMEOUT。正常服务等待超时仍为 200 WaitResult。MCP 自身执行超时也可合成 MCP_TIMEOUT。 |

## 状态、证据与恢复

- 业务 phase 为 INTAKE、DESIGN_REVIEW、PHYSICAL_TEST、REPAIR、VERIFY、REPORT、DONE。运行 run_state 为 PLANNING、AWAITING_USER、FEEDBACK_QUEUED、ANALYZING、PAUSED、SAFETY_STOPPED、FINISHED。等待 state 独立为 WAIT_ACTIVE、WAIT_EXPIRED、WAIT_UNKNOWN、WAIT_INACTIVE。EventStatus 为 QUEUED、CLAIMED、PROCESSING、DONE、CANCELLED。
- 创建为 INTAKE/PLANNING。发布计划进入 AWAITING_USER。草稿只更新草稿 revision，不触发 Agent。用户显式提交事件时，服务校验 path、会话、当前计划和工程版本、草稿 revision、任务字段和附件归属。在事务中冻结 EvidenceSnapshot、写入 Event 及通知，再返回 durable Receipt。普通提交在已有在途分析时被拒绝。
- 六种事件是 intake_submission、interim_consultation、stage_submission、repair_feedback、verification_feedback、safety_stop。咨询允许部分结果，必须含问题，commit 保持原 phase，可原子发布同阶段新版计划。其他完整提交要求每项必做任务有结果。unknown、unavailable、skipped、blocked 必填原因。已提交证据只能通过新事件修正。
- 安全停止可在无当前计划、旧页面或分析活动时优先记录。按当前会话身份验证、保存说明与不可变证据。立即进入 SAFETY_STOPPED，锁定危险任务和旧 claim。退出必须引用有效的用户安全复核 ID，由服务校验后回 PLANNING。Agent 不能用普通 begin、commit 或 resume 绕过安全锁。
- 相同 `(session_id, submission_id)` 使用原事务的规范化请求内容检测重试，先查已提交重放再做当前版本检查。内容相同返回原事件。内容不同回 409。提交过程中断先查 pending 或重放原 ID。新操作、修正和重新基于新计划确认均用新 ID。其它 request_id 的作用域为路由、会话及授权主体。相同内容才允许重放。
- 一次会话最多一个 active wait。显式领取成功时结束同会话的 active wait。领取检查持久队列、owner_instance 与服务租约。领取 ACK 只表示 CLAIMED。只有成功 `begin` 才进入 PROCESSING/ANALYZING，并保存真实 begin_ack_at。renew 检查当前 owner、lease_revision 和总上限。未提交的 claim 释放/过期后可重领，旧 claim 不能 commit。
- `commit` 事务校验当前 claim、owner、版本、证据、阶段和安全门控。一次合法 event 最多一次最终 commit。相同 analysis_id 与相同规范化内容返回原回执。变化或第二个分析 ID 返回冲突。候选、建议、事件 DONE、计划与 SSE 通知同一事务保存。允许经核实回到设计或加测阶段。完成由服务校验所需用户确认并保存报告与 RESOLVED、UNRESOLVED 或 USER_STOPPED。
- 完整报告产物固定在生成时的会话修订。新版 JSON 包含该修订前冻结的历史、设计快照来源、生成时解析的规则与引用，以及未解析的来源 ID。已保存报告沿用原始字节和 artifact ID。脱敏摘要包含 schema_version、profile、reported_revision、data_mode、phase、finish_reason、plans 及 events、results 和 candidates 的枚举计数。
- 有效预算用 T00 的 20 秒保守初值及已知 host_timeout 留余量。wait 只是等待队列，页面读取服务的 deadline 和 server_now。正常到期保留证据。CLAIMED 显示待确认。只有 begin ACK 表示已开始。页面失联显示 UNKNOWN，重新 GET。未自动接收时回 Codex 使用同一 session_id/event_id 按 pending、claim、begin 恢复。所有保存回执使用 `manual_resume_required=yes|no|unknown` 并给出适用提示。UI 只负责复制命令。
- `reviews.kind=safety` 绑定最新安全锁事件，返回 ID 用于 `pause.action=resume` 的 `safety_review_id`。`reviews.kind=finish` 绑定当前分析的 event、claim 和 finish_reason，commit 查验一致的授权。续租保留该复核，重新领取后需要再次确认。两个动作都由浏览器显式确认并填写 reason。

## SSE 通知与重新同步

事件名 `snapshot_changed`，SSE `id` 是持久、单调的通知序号，data 是 SnapshotChanged，仅含版本、session_id 和 session_revision。后端事务提交后发送。连接由同源浏览器 Cookie 授权，心跳使用 SSE 注释。浏览器用 Last-Event-ID 重连后按序重放可用范围内的通知。通知序号可能因作用域过滤而跳号，服务在可确定无法重放时发送 `resync_required`，data 仍为 SnapshotChanged，再关闭旧订阅。无游标、重连、可见性恢复、通知新于本地 revision 或 resync 时，重新 GET SessionView，随后按需拉取 plan/history。忽略旧 revision，GET 是状态来源。

## EDA、图与知识引用

- CircuitSnapshot 保存 revision、来源、完整度、器件/引脚/网络、PCB 定位、视觉引用、warning 和 provenance。缺失数据为 null/unknown。精确定位必须为 confirmed，具有可核实的 pad、side、层、单位与坐标系。视觉引用同 revision，只有 UUID 授权资源。
- 本机授权清单把不透明 ID 绑定到在线编辑器或用户提供的本地文件。在线 PCB 采集复用同一板卡已保存的原理图数据。新快照换绑时，先读取最新会话 revision，再发布适用的计划。通过 [EDA 兼容性](../docs/eda-compatibility.md) 查看来源及采集顺序。
- GraphView 电路边是 pin → component（belongs_to）和 pin → net（connects）。功能依赖用单独 module/边集合，保留反馈环。不依据设计连通推断实物导通或器件内部短接。
- Rule 引用 source_ids。KnowledgeResult 附完整 SourceCitation 映射，含文档名、发布方、版次与页/小节索引，再用 HTTPS 来源或已授权 artifact 作为定位。verified_source 规则只引用已验证来源。needs_review/deprecated 和 mock 规则不可直接驱动真实安全关键任务。`calculator_id` 指向本地固定注册表，公式字段仅作展示。
- 保留 `/knowledge/search` 的原 1.0 请求和响应。扩展检索及计算使用各自的 1.0 模型。计算回传理想值和区间，适用性单列为 `conditions_met`、`unknown` 或 `outside_model`。参数来源和物理任务授权继续由诊断会话核验。 [T07 接口决策](../docs/decisions/0003-knowledge-and-calculation.md)
