# BoardTrace HTTP 与 MCP 接口

T01 冻结 `/api/v1` 的输入、输出和状态语义。[路由表](../contracts/protocol.md#rest-路由)列出方法、角色、HTTP 错误、幂等约束与 MCP 工具名。真实 REST 服务与认证由 T02 实现。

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

### 容器与分发

- 每个公共接口模型可通过 [schemas](../contracts/schemas/) 对应的入口解析，随 bundle 用本地解析器发布。
- TS 前端在 `frontend/src/contracts/validate.ts` 暴露 `validateContract(name, value)` 和 `feedbackMatchesPlan(plan, event)`。未知或非法值先显示可理解的加载/校验错误，待重新拉取。
- Python 服务和 MCP 直接导入 `boardtrace.schemas` 的具体模块。服务业务仍需验证持久当前版本、权限、租约、幂等和可操作性。
- [模拟设计与知识样例](../contracts/fixtures/valid/design-knowledge.json)可用于开发 UI 或 MCP 的 mock 响应。请查阅来源标记和缺失字段。
