# BoardTrace HTTP 与 MCP 接口

T02 服务运行在 `http://127.0.0.1:8765`，端口可配置。JSON 请求和响应使用契约 1.0，发送 `X-BoardTrace-Schema-Version: 1.0`。EventSource 通过 `?schema_version=1.0` 声明版本。所有业务路由见 [REST 路由表](../contracts/protocol.md#rest-路由)，启动和探活见 [README](../README.md#启动本地服务)。

## 本地授权

1. Agent 从本地凭据文件取 token，用 `Authorization: Bearer <token>` 创建会话并调用 `POST /api/v1/sessions/{sid}/browser-access`，取得有效期 120 秒的一次性票据。
2. 在服务同源页面中，将票据作为 JSON 的 `ticket` 提交给 `POST /api/v1/browser/exchange`。服务校验 Origin、消费票据，设置有效期 8 小时的 HttpOnly、SameSite=Strict 会话 Cookie。票据与 Agent token 都应保留在本地，避免放入 URL 查询参数。
3. 浏览器写请求发送正确的 Origin 和 `X-BoardTrace-CSRF`，后者取自 BrowserContext。刷新后通过 `GET /api/v1/sessions/{sid}/browser-context` 恢复 CSRF。SSE 同样使用 Cookie。
4. 安全停止复核和结束确认必须由获授权的浏览器提交。复核须包含当前会话修订、`confirmed: true` 与理由。结束确认还要携带 `finish_reason`，并在当前 analysis claim 有效期间提交。

Vue 首页提供会话 ID 和授权票据输入。浏览器只展示当前浏览器已访问的会话。访问其他会话需要它自己的票据或已有 Cookie。报告页自动查找最新已保存修订，支持预览 Markdown、下载完整文件和导出脱敏摘要。历史报告可凭同会话的 ReportResult 回执打开。开发及手工联调见 [T03 交接](handoffs/T03.md)。

通过原生 Codex 调用时，用 `issue_workspace_ticket(sid)` 换取同样的一次性票据，交给申请访问该会话的本机用户。MCP 接入、工具检查与实机联调见 [T04 交接](handoffs/T04.md)。

服务接受精确的配置 Host 和同源 Origin。即使在本机也应使用 `127.0.0.1` 访问。常规 JSON 请求上限为 512 KiB，附件上限为 4 MiB。上传使用 multipart 字段 `file` 与 `meta`，后者为 AttachmentRequest 的 JSON。接收 PNG、JPEG、WebP、JSON、UTF-8 纯文本和 CSV。以 artifact UUID 查询内容。报告 Markdown 和 JSON 下载使用同一接口。

## 消费数据

| 消费方 | 工作流 |
| --- | --- |
| Vue | GET SessionView 和当前 StagePlan，读取或 PATCH Draft。通过明确提交 POST FeedbackEvent，持久保存 Receipt。订阅 SSE 后重新 GET。 |
| Codex MCP | 调用计划发布和等待接口。取得事件和 evidence 后 begin，当前 claim 有效才 commit。超时或重开通过 pending 和 claim 恢复。 |
| EDA 与图 | 导入已授权资源，捕获同 revision 的 CircuitSnapshot。拓扑和位置结果都携带该 revision。 |
| KB | 用 KnowledgeQuery 检索，检查 KnowledgeResult 中 source_ids、来源审核和适用条件。 |

### UI 与 Agent 示例

1. UI 把 [模拟电源计划](../contracts/fixtures/valid/plan-power.json) 作为 GET plans/current 的样例响应，用 `schema_version`、`stage_id`、`plan_version`、`project_revision` 和 `data_mode` 绑定草稿。revision 基于当前会话，结果与版本都保留。
2. 咨询发送 `FeedbackEvent`，问题必填，可以只附一条零值结果。服务器保存证据后回 Receipt，未开始分析时可用回执指令恢复。见 [反馈样例](../contracts/fixtures/valid/feedback-workflow.json) 中的 `events.consultation` 和 `receipt`。
3. Agent 收到 ClaimGrant 后调用 begin，等待结果本身不代表分析开始。commit 前校验同一 event、owner、claim、plan 和 project。旧计划页面遇到 409 保留用户输入，经刷新和确认后重新提交。
4. SSE 的 `snapshot_changed` 只带版本、会话 ID 和 revision。UI 收到新 revision、重连或收到 `resync_required` 后拉取快照。GET 返回权威状态。

### 运行模拟闭环

从仓库根目录运行下列命令。测试使用临时数据库和 T01 合成夹具，覆盖 HTTP 授权、计划、草稿、事件、领取、开始与提交，以及真实 loopback 下的 SSE、断线与服务重启。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests/integration -v
```

对接时以 [HTTP 工作流测试](../tests/integration/test_local_service.py) 中的 `Scenario` 查看实际请求顺序和绑定字段。可向 mock 会话上传 [设计夹具](../contracts/fixtures/valid/design-knowledge.json) 的 `circuit` 对象。用返回的 artifact ID 调用 `project/import` 并确认模拟板卡版次。成功后重新 GET 会话，再为新 project revision 发布计划。

### 授权的 EDA 工程

在 real 会话中，`project/import` 以 `authorized_copy` 和本地 `authorization_id` 导入来源，或以 `uploaded_export` 和会话自己的真实 JLCEDA JSON 附件导入。两种方式均需 `confirmed_board_revision`。在线工程先在原理图页导入，随后在同板 PCB 标签页调用 `eda/capture`，传 `capabilities: ["pcb", "locations"]`、同一授权 ID 和最新会话 revision。

`circuit` 可按快照 ID 读取已保存快照。拓扑查询携带 `snapshot_id` 和 `project_revision`，`neighborhood` 模式附加 `focus` 和有限深度，`modules` 模式接受模块 ID。工作台按当前快照查询位号、脚号或网络 ID，浏览器通过同会话附件权限加载结果图像。网表和图超过 MCP 单次返回预算时可分页。具体配置、降级及已验证版本见 [EDA 兼容性](eda-compatibility.md)。

### 知识检索与计算

三个端点使用 Agent 本机凭据和契约版本头。读取规则、计算预期值、发布会话计划分别通过各自的端点。

1. 用 `POST /api/v1/knowledge/search` 或 MCP `lookup_knowledge` 提供 `schema_version`、`query`、`tags`、`available_instruments` 与会话 `data_mode`，可选 `module` 和 `max_risk`。列表为空时继续核对型号、症状与未知条件。
2. 需要器件、工作区或反馈拓扑筛选时用 `POST /api/v1/knowledge/search/context` 或 `lookup_knowledge_context`。兼容基础查询字段，另外接受 `part_number`、`net`、`pin_role`、`power_state`、`operating_mode`、`topology` 和 `limit`。返回 `matched_on`、`unresolved`、FMEA 和模板状态。每次上下文查询最多 12 条，`truncated` 表示可缩小筛选项以查看剩余条目。
3. 规则给出经核实的 `calculator_id` 时，用 `POST /api/v1/knowledge/calculate` 或 `calculate_circuit` 输入对应参数。以下模拟示例得到理想输出 2 V。供电条件缺失使状态为 `missing_input`，模型适用性为 `unknown`。详细条件和量纲见 [注册计算器](../knowledge-base/explanations/circuit-models.md#注册计算器)。

```json
{
  "schema_version": "1.0",
  "data_mode": "mock",
  "calculator_id": "noninv_gain_with_reference",
  "inputs": {
    "vin": { "value": 1500, "unit": "mV" },
    "vref": { "value": 1, "unit": "V" },
    "rf": { "value": 10, "unit": "kohm" },
    "rg": { "value": 10, "unit": "kohm" }
  }
}
```

### 恢复与导出

未知宿主预算时最多等待 20 秒。已确认的宿主预算扣除 10 秒余量，并受 45 秒服务上限约束。无有效预算时返回 `manual_required`。客户端断开或服务重启后，用原 session_id 与 event_id 查询 pending，再领取可用的原事件。旧 claim 在重启后失效。

MCP 等待在服务预算外预留 4 秒 HTTP 传输余量，宿主预算过短时使用更短的 HTTP 截止时间。服务的 `timeout` 和 `manual_required` 都是正常的结构化结果。若工具返回 `MCP_TIMEOUT` 或连接错误，先读取会话等待状态及精确的 pending 事件，再决定是否重新发起等待。网页保存的恢复指令进入新的 Codex turn 后才能执行。

首次 claim 默认 30 秒，begin 后默认 120 秒，续租距离首次 claim 最长 300 秒。领取只表示服务暂时锁定处理权。从 begin ACK 开始才展示 ANALYZING。历史报告按 session_revision 生成，结束提交会自动保存该修订的 Markdown 和 JSON。重复生成同一修订会返回相同的 artifact ID。

`GET /api/v1/sessions/{sid}/reports/latest` 或 `get_latest_report` 读取已经保存的回执。通过 REST 添加 `?session_revision=27` 可查询该修订的回执。完整文件通过同会话 artifacts 路由读取。`GET /api/v1/sessions/{sid}/reports/{report_id}/share?format=json` 导出该修订的脱敏摘要。可改用 `format=markdown`。摘要的授权与完整报告一致，导出的字段限于版本、模式、阶段、结束原因和计数。完整文件保留原始读数、用户备注和工程来源。

`GET /api/v1/capabilities` 和 `get_service_capabilities` 返回串口采集及固件项目的禁用状态。会话级预留路由返回 `501 NOT_SUPPORTED`。

### 容器与分发

- 每个公共接口模型可通过 [schemas](../contracts/schemas/) 对应的入口解析，随 bundle 用本地解析器发布。
- TS 前端在 `frontend/src/contracts/validate.ts` 暴露 `validateContract(name, value)` 和 `feedbackMatchesPlan(plan, event)`。未知或非法值先显示可理解的加载/校验错误，待重新拉取。
- Python 服务和 MCP 直接导入 `boardtrace.schemas` 的具体模块。服务业务仍需验证持久当前版本、权限、租约、幂等和可操作性。
- [模拟设计与知识样例](../contracts/fixtures/valid/design-knowledge.json)可用于开发 UI 或 MCP 的 mock 响应。请查阅来源标记和缺失字段。
