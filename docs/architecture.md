# BoardTrace 工程结构

Windows 上的原生 Codex 持有登录与模型设置。MCP 通过 stdio 给 Codex 提供工具，通过本机 REST 读写 FastAPI。Vue 用 REST 提交数据，SSE 负责通知它重新拉取。SQLite 的写入和状态转换属于后端。

```mermaid
flowchart LR
  Codex -->|stdio| MCP
  MCP -->|REST| API[FastAPI]
  Vue -->|REST| API
  API -->|SSE| Vue
  API --> Workflow
  Workflow --> SQLite
  API --> EDA[只读 EDA adapter]
  API --> Graph[拓扑与知识库]
```

| 路径 | 责任 |
| --- | --- |
| `backend/boardtrace/schemas`、`contracts` | 权威模型、协议、可生成 Schema 和虚构 fixture |
| `backend/boardtrace/{api,domain,workflow,persistence,reports}` | T02 的 HTTP 层、状态与持久化、报告边界 |
| `frontend/src/{api,contracts,stores,components,renderer,pages}` | T01 的契约工具及 T03 的工作台入口 |
| `mcp_server`、`skills/pcb-diagnosis` | T04/T05 的 stdio 边界与诊断 Skill |
| `backend/boardtrace/{adapters,graph,knowledge}`、`knowledge-base` | T06/T07 的只读 EDA、图和来源化知识。串口为预留 |
| `examples`、`tests`、`plugins/boardtrace` | 后续实板样例、分层验证、T09 发布包 |
| `poc` | T00 的独立通信实测，开发阶段仍可单独运行 |

结构决策和延后实现记录在 [契约 ADR](decisions/0001-contract-authority.md) 及各阶段交接。
