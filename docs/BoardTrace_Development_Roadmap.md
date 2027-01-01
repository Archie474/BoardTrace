# BoardTrace（板诊 AI）开发技术路线与分阶段 AI 开发任务书

版本：v1.0｜2026-12-31  
用途：嘉立创 AI 驱动硬件开发工具生态热身赛（AI Agent 赛道）的开发、验收、跨 AI 会话交接及开源发布。  
状态：技术架构及实施任务书，尚非运行产品，也不代表接口已经实测通过。

## 阅读与使用方式

- 第 1–6 章为统一架构与接口契约，第 7 章为可依次交给新 AI 模型的独立开发任务包（T00–T10），第 8–10 章为验收、协作与参考资料。
- 每个任务包会重复必要的项目背景、任务目标、依赖文件和接口约定。将某一任务包复制到新会话，并让 AI 打开同一个 Git 仓库即可开发；不要求其知道本次聊天历史。
- 从 T00 开始建立仓库，所有任务遵循已确认的技术决策。前序任务生成的契约文件是后序开发的事实依据；没有前置产物时先核对并使用明确标记的 mock，不自行编造真实接口。
- 本文的接口名、端口和 schema 示例是项目内部设计约定，正式由 T01 生成机器可验证的契约文件；官方 API/CLI 命令必须按安装版本在 T00/T05/T09 验证。

---

# 1. 项目定位、已确认决策与范围

## 1.1 为什么开发本项目

BoardTrace 是面向**已打板、已装配 PCB 的故障诊断 Agent**，不是传统 ERC/DRC，也不是新的 EDA 编辑器。用户在原生 Codex 中描述异常，Agent 了解电路设计和硬件环境，进行设计审查和实物排查规划；通过独立的本地 Web 工作台可视化指导测量，用户逐项填写、集中提交，亦可带着部分证据中途向 AI 咨询；Agent 更新候选故障、建议修复，最后复测并生成诊断报告。

故障推理融合 FMEA（失效模式与影响分析）、FTA（故障树分析）、电路拓扑、专家规则及芯片数据手册。须区分设计审查未发现明确缺陷、实测异常、疑似故障、已确认故障和已修复，不因一次异常测量直接认定某器件损坏。

## 1.2 已确认的技术决策

| 决策 | 本项目约束 |
|---|---|
| 目标环境 | Windows 10/11、本地 Codex CLI、嘉立创 EDA 专业版及其 CLI |
| Agent | 保留 Codex 原生输入、登录、模型选择、权限、推理设置；不另建模型客户端 |
| Skill | SKILL.md + Markdown 参考资料 + 可选确定性脚本 |
| MCP | Python MCP SDK，本地 MCP Server |
| Web | FastAPI、Vue 3 + TypeScript + Vite；REST API + SSE |
| Workflow | Python 有限状态机（FSM）+ 事件驱动；SQLite 持久化 |
| 电路拓扑 | NetworkX，元器件/引脚/网络图与功能依赖图分离 |
| EDA | 读取原理图、网表、BOM、PCB Layout、器件/引脚/网络；测点可视化关联；默认只读 |
| Web UI | 动态表单、检查任务、指导、局部图像标注、历史；不自研完整 PCB 编辑器 |
| 反馈等待 | MCP 有限等待，尝试获取有效等待配置/延时，Web 默认计时；无论是否自动分析，均提醒用户是否需回 Codex 手动发指令 |
| 知识库 | JSON + Markdown；电源、MCU、通信、常见器件、ADC、运放（含同相比例、反相比例、跨阻等）、焊接及制造 |
| 交付 | GitHub 公开源码、一键安装脚本、本地 Codex Plugin、至少三个可运行测试案例 |
| 暂不采用 | Codex SDK/App Server、自建模型 API Key、云服务、独立桌面安装程序 |
| 后续扩展 | MCU Troubleshooting 辅助 PCB、串口工具与代码/引脚/实测信号对比；V1 仅预留接口 |

“一键安装”意指用户已有或经确认安装基础依赖后，从一个安装入口完成本项目环境和配置。用户登录、插件信任、权限审批、必要重启仍由用户决定；若 CLI 版本需要额外步骤，必须明确提示，不能伪造自动安装成功。公共 Plugin Directory 审核不是 GitHub 开源交付的前置条件。

## 1.3 功能范围与安全边界

- 第一版仅面向低压直流、小功率实验/嵌入式电路，不支持市电、高压、大功率、危险储能设备。不能仅凭电压判断安全，还要考虑电流、储能、接地、外设与环境。
- 默认只读 EDA，禁止未经许可改原工程、自动控制仪器或自动上电。飞线、割线、替换器件等是供用户验证和确认的建议，优先低风险、可逆措施。
- 断电测阻/通断、限流上电、示波器探头参考地等须有程序级前置条件；不具备条件时阻断相关操作。修复后重新执行必要安全检查。
- 不能虚构型号、引脚、测点位置、阈值或实测证据；未知标为 unknown。没有真实板卡验证时，不宣称物理检测能力已验证。
- 工程和诊断记录由本地服务保存；Codex 模型可能按其本身配置处理已送入上下文的数据，须说明、选择性提供，不宣称推理完全离线。

## 1.4 预期交付

可运行的 Skill、MCP Server、后端、网页、EDA adapter、状态机、知识库、报告导出；安装/启动/停止/卸载/环境诊断脚本；插件清单和发布包；中文 README、源代码许可及第三方引用说明、真实案例及模拟样本、可复现测试、验收记录和演示材料。

---

# 2. 端到端用户体验

## 2.1 主流程

1. 用户打开 EDA 工程，在 Codex 输入「$pcb-diagnosis 我的板子上电后无法正常工作，请开始诊断」。Agent 加载 Skill，通过 MCP 创建 Session，返回独立工作台 URL；经许可可打开浏览器。
2. Agent 按缺失信息发布动态初始表单，收集预期功能、异常、工况、已做排查、仪器、安全信息和授权工程；用户可选当前 EDA 工程或导入工程目录副本/网表/BOM/图片。
3. Agent 读取设计、识别模块/依赖、审查设计，结合 FMEA/FTA/拓扑/专家规则建立候选故障。疑似设计问题先验证后提出修正；未发现明确缺陷则进行实物诊断，保留不确定性。
4. Agent 根据仪器能力与风险发布一个阶段的若干 Task；页面展示实际测试点关联、原理图/PCB 局部图、测量方式、正常范围或未知原因、安全前置和任务依赖。
5. 用户按指导实际操作，将结果选择为正常、异常、不确定、无法测量、跳过并记录原因，填写实测值/单位/工况/文字/附件。逐项保存草稿，不默认调用 AI。
6. 用户按“阶段性咨询”提交当前部分结果和问题，或按“提交阶段结果”提交完整结果（无法测量/跳过可记录原因）；后端冻结证据快照、生成 event_id，页面显示已保存及实时反馈状态。
7. 若 MCP 正在有限等待，事件返回原生 Codex，Agent 登记已开始分析；若超时、断线、CLI 退出或空闲，事件仍保存，网页提示复制恢复指令去 Codex。在任何自动分析状态下都显示相应的手动指令提示，防止误以为网页能随时唤醒 Agent。
8. Agent 消费证据，更新候选故障、提出新任务或修复建议；阶段性咨询原则上不推进大阶段，阶段提交也由实际证据决定是否推进。
9. 用户决定修复、复测，Agent 审核是否消除原异常且未引入新问题，生成带证据链的报告；无法定位可保留 unresolved，不强行判定解决。

## 2.2 工作台设计

| 区域 | 内容 |
|---|---|
| 顶栏 | 项目、Session ID、阶段、连接、自动等待、真实分析状态和计时 |
| 左侧 | 阶段进度、任务列表、候选故障及证据 |
| 中间 | 当前任务卡：位号/引脚/网络、图像标注、仪器、供电状态、测量步骤、预期值/依据、安全要求、输入组件 |
| 右侧/底部 | 草稿、历史咨询、附件、阶段性咨询/提交、AI 建议、复制恢复指令 |
| 报告页 | 证据、确认与未排除原因、修复记录、复测、导出 |

不同阶段复用同一渲染器。组件类型受限：single_select、multi_select、text、textarea、number、measurement、checkbox、attachment、readonly、visual_reference。Task 状态含 NOT_STARTED、IN_PROGRESS、NORMAL、ABNORMAL、UNKNOWN、UNAVAILABLE、SKIPPED、BLOCKED；空值不能默认为正常。AI 仅生成结构化描述，**不动态生成或执行任意 HTML/JavaScript**。安全停止按钮立即记录风险、锁定不安全后续任务。用户不能直接越过安全前置。

## 2.3 两个入口

Codex 原生界面承担自然语言问答、模型设置、权限确认、Agent 推理及恢复；Web 承担批量采集、进度与视觉指导。两者共享 BoardTrace Session ID，而 Session 不等于 Codex thread。本地服务不得假设能读写或唤醒任意 Codex 历史会话。

---

# 3. 总体架构、模块边界与工程结构

## 3.1 架构

```mermaid
flowchart TB
  U[User] <--> C[Native Codex CLI]
  C --- S[Diagnostic Skill]
  C <-->|MCP stdio JSON-RPC| M[Local MCP Server]
  M <-->|Authenticated loopback REST| B[FastAPI Service]
  U <--> F[Vue Diagnostic Workspace]
  F <-->|REST| B
  B -->|SSE notifications| F
  B --- W[Workflow FSM and Domain Services]
  W --- D[(SQLite)]
  W --- K[Expert Knowledge and Rules]
  W --- G[NetworkX Circuit Graph]
  B --> E[Read-only EDA Adapter]
  E <-->|Official CLI / APIs| EDA[EasyEDA Pro Local Client]
  W --- A[Artifacts and Reports]
```

**V1 的确定选择：MCP stdio + 独立 FastAPI 服务。** Codex 启动 MCP 进程，MCP 工具转换为本地 REST 请求；浏览器访问同一服务。独立服务可以跨 MCP 超时、CLI退出保持会话，SQLite 是持久事实源。不实现两套 MCP 传输，不将 Web SSE 与 MCP 混淆。Web/MCP 均禁止直接写数据库。

| 模块 | 责任与边界 |
|---|---|
| Codex Agent | 分析故障、调用工具、生成计划、建议修复和总结；不虚构或自动改板 |
| Skill | 调用流程、知识、安全、询问/输出/恢复约束；不是常驻服务 |
| MCP Server | 正式工具 schema、REST 客户端、结果返回、有限等待；不直接写 DB、不调用额外模型 |
| FastAPI | REST、SSE、鉴权、会话、附件、报告、调用 domain service |
| FSM | 阶段转换、事件队列、任务版本、安全门控、去重和故障恢复；不替代 Agent 推理 |
| EDA Adapter | 官方只读 CLI 能力发现、提取、标准化、测点关联；无任意 shell 工具 |
| KB | 结构化规则、公式、适用范围、知识来源；不记录虚假概率或用户测量 |
| Graph | 连接和依赖图、拓扑匹配；不把设计连通当作实物导通 |
| Vue | 渲染 schema，保存用户证据、发事件、显示服务状态；不自行改阶段 |
| Plugin | 可安装的 manifest、Skill、MCP 启动器及发布资产；不覆盖用户的登录/模型配置 |

## 3.2 建议仓库结构（正式路径，细化须记 ADR）

```text
BoardTrace/
├── README.md
├── LICENSE
├── AGENTS.md
├── pyproject.toml
├── requirements.lock.txt
├── .gitignore
├── .agents/plugins/marketplace.json
├── .codex/config.example.toml
├── contracts/
│   ├── protocol.md
│   ├── schema_version.txt
│   ├── schemas/               # plan,event,evidence,analysis,session,circuit
│   └── fixtures/              # valid and invalid canonical messages
├── docs/
│   ├── architecture.md
│   ├── decisions/
│   ├── handoffs/
│   ├── api.md
│   ├── safety.md
│   └── acceptance.md
├── backend/boardtrace/
│   ├── main.py
│   ├── api/
│   ├── schemas/
│   ├── domain/
│   ├── workflow/
│   ├── persistence/
│   ├── adapters/easyeda/
│   ├── adapters/serial/      # reserved, V1 disabled
│   ├── graph/
│   ├── knowledge/
│   └── reports/
├── mcp_server/
│   ├── server.py
│   └── service_client.py
├── frontend/
│   ├── package.json
│   ├── package-lock.json
│   ├── src/{api,stores,components,renderer,pages}/
│   └── dist/                # production build
├── skills/pcb-diagnosis/
│   ├── SKILL.md             # source of truth; copied to plugin at build
│   ├── references/
│   └── agents/openai.yaml   # optional
├── knowledge-base/{schema,sources,rules,templates,explanations}/
├── examples/{power,mcu,communication,opamp}/
├── tests/{unit,contract,integration,e2e,fixtures}/
├── scripts/{setup,start,stop,doctor,uninstall,build_plugin}.ps1
└── plugins/boardtrace/        # generated release payload
    ├── plugin.json
    ├── mcp.json
    ├── skills/
    ├── launcher/
    └── assets/
```

技能原件只维护 skills/ 下的一份，构建时复制到插件；网页生产 dist、KB、wheel/依赖锁等纳入发布资产。用户的诊断数据、许可证受限手册、私有工程与凭据不得提交。

## 3.3 环境与进程

- Python 3.11+（具体版本在 T00 验证锁定），Node.js LTS（开发构建用），npm lockfile；依赖可复现，统一 UTF-8。
- FastAPI 独立运行，监听 127.0.0.1:8765（拟定默认、可改）；端口冲突时显式报错/选择备用端口，勿连接冒名服务。MCP bootstrap 检查兼容服务或提示先运行 start.ps1；启动器可在经许可时自动启动。MCP 关闭不杀死 FastAPI。
- 数据位置 %LOCALAPPDATA%\BoardTrace\，分 data、artifacts、runtime、logs、venv；不在插件缓存中存用户数据。
- FastAPI 托管生产 dist；开发 Vite 代理 API/SSE。同源本地认证：MCP 使用本地随机 token；浏览器一次性令牌交换安全会话 cookie（HttpOnly、SameSite、CSRF 防护；HTTPS 可用时 Secure），仅授权本地会话。验证 Host/Origin，拒绝外站请求。凭据不能出现在工具输出、日志、公开 URL 参数或仓库；初始访问 URL 如需令牌则一次性消费、避免日志、考虑 URL fragment 交换。
- SQLite 外键、事务、迁移、WAL/busy_timeout（按测试配置）；首版单后端工作进程。外部进程、等待请求、附件计算不得阻塞 Web 事件循环。
- 文件权限限于用户批准目录；检查类型、大小、路径遍历、压缩包逃逸、符号链接等；附件记录 MIME、hash、来源、工程 revision。渲染 SVG 禁止脚本、外部资源，优先使用服务器生成安全 PNG 和静态叠加标注。
- 报告 Markdown + JSON；真实数据与模拟数据分别标记。

---

# 4. 模块通信契约与数据模型

本章是各模块的共同接口。T01 需把协议转成 Pydantic + JSON Schema + fixtures + 文档；示例非完整 schema。全部请求/结果含 schema_version，major 不兼容拒绝，minor 版本兼容。

## 4.1 通信矩阵

| 端点 | 协议 | 数据 |
|---|---|---|
| Codex ↔ MCP | stdio MCP 工具 | typed JSON 参数与结构化结果 |
| MCP ↔ FastAPI | 本机带认证 REST | Session、Plan、反馈事件、分析、EDA/KB |
| Vue ↔ FastAPI | REST | 查询、草稿、附件、咨询、阶段提交 |
| FastAPI → Vue | SSE | 状态与 revision 通知，断线重取快照 |
| API ↔ FSM | Python service 函数 | 已验证对象和业务结果 |
| FSM ↔ SQLite | repository/事务 | 会话、证据、版本、事件、claim |
| API ↔ EDA | 白名单 CLI Adapter | 实际查询、CircuitSnapshot、定位图 |
| Agent ↔ KB/Graph | MCP → REST | 规则检索、拓扑结果、来源 |
| 后续串口 | 预留 adapter | 默认 NOT_SUPPORTED，不接入真实硬件 |

## 4.2 共同字段与版本

- 生产 ID 全部用 UUID：session_id、stage_id、task_id、candidate_id、event_id、submission_id、artifact_id、analysis_id、claim_id、wait_id。以下示例用短 ID 为易读，真实测试夹具用 UUID。
- session_revision：服务生成，持久状态及计划更新递增；plan_version：当前计划版本递增；draft_revision：草稿版本独立；project_revision：EDA 快照内容标识/哈希。日期 UTC ISO 8601；持续时间用 monotonic clock。
- 任务定义未变可沿用 task_id；若测点/工况/预期实质变化需新任务 ID 或显式任务版本，旧证据不能误用。
- 提交结果及证据不可变，以新事件修正；网络重试同 submission_id 返回同一事件；不同内容复用 ID 拒绝。
- 数值支持零和负值，拒绝 NaN/Infinity；保留单位、原始文本、仪器、工况、测点参考。如无法解析则 null/unknown，不自动判正常。
- 统一业务错误：code、message、retryable、details、current_revision；错误包括 STALE_PLAN、STALE_DRAFT、INVALID_TRANSITION、SAFETY_BLOCKED、EVENT_ALREADY_CLAIMED、CLAIM_EXPIRED、EDA_NOT_AVAILABLE、EDA_PARTIAL_DATA、MCP_TIMEOUT、NOT_SUPPORTED、VERSION_MISMATCH。

## 4.3 SessionView（服务的权威会话视图）

```json
{
  "schema_version": "1.0",
  "session_id": "S-demo",
  "session_revision": 12,
  "project": {"name":"DemoBoard","project_revision":"sha256:demo","snapshot_id":"snap-demo","mode":"eda_cli"},
  "phase": "PHYSICAL_TEST",
  "run_state": "AWAITING_USER",
  "stage_id": "stage-power",
  "plan_version": 2,
  "wait": {
    "state":"WAIT_ACTIVE",
    "wait_id":"wait-demo",
    "server_now":"2026-12-31T09:00:00Z",
    "started_at":"2026-12-31T09:00:00Z",
    "deadline_at":"2026-12-31T09:00:45Z",
    "effective_wait_sec":45,
    "timeout_source":"installer_verified"
  },
  "pending_event_id": null,
  "analysis_status": "NONE",
  "candidate_summary": [],
  "latest_advice": null
}
```

计时字段只有参考意义：UI 不能据网页计时推断 Codex 已开始分析。断线后显示 UNKNOWN 并重新拉取。

实际协议规定 event_status = QUEUED / CLAIMED / PROCESSING / DONE / CANCELLED（安全停止可取消旧分析，但不删除 evidence）；analysis_status = NONE / NOT_STARTED / ANALYZING / DONE / FAILED / UNKNOWN。manual_resume_required 使用字符串枚举 yes / no / unknown，配合状态与提示；未收到 begin 回执不得置 ANALYZING。状态枚举与转换由 T01/T02 契约落实。

## 4.4 StagePlan（Agent 发布给 Web 的结构化任务）

```json
{
  "schema_version": "1.0",
  "session_id": "S-demo",
  "stage_id": "stage-power",
  "phase": "PHYSICAL_TEST",
  "plan_version": 2,
  "project_revision": "sha256:demo",
  "title": "3.3V 电源排查",
  "summary": "验证电源基本工作条件",
  "candidates": [
    {"candidate_id":"C1","label":"输出电源异常低阻","priority":"high",
     "state":"suspected","rule_ids":["PWR-OUTPUT-LOW"],"evidence_ids":[]}
  ],
  "tasks": [
    {
      "task_id":"T1",
      "title":"观察装配和极性",
      "candidate_ids":["C1"],
      "required":true,
      "depends_on":[],
      "instrument":["visual"],
      "power_state":"OFF_AND_SAFE",
      "risk_level":"LOW",
      "safety_prerequisites":["DISCONNECTED","STORED_ENERGY_SAFE"],
      "test_point":{"refdes":"C5","pin":null,"net":null,"mapping_status":"confirmed"},
      "instructions":["确认元器件方向及焊接状态"],
      "expected":{"type":"qualitative","description":"与设计和手册一致","source_ids":[]},
      "input_fields":[
        {"field_id":"status","type":"single_select","required":true,
         "options":["normal","abnormal","unknown","unavailable","skipped"]},
        {"field_id":"note","type":"textarea","required":false}
      ],
      "visual_refs":[],
      "on_abnormal":"记录并等待 Agent 复核"
    }
  ],
  "submit_policy":{"allow_interim":true,"require_resolved_required_tasks":true}
}
```

示例是虚构板卡的断电装配任务。真实任务须给出已确认的参考点、测点、仪器/档位、工况、允许范围和来源；参考值缺失则明确 unknown。任务依赖 DAG、工程版本、安全条件、字段类型须校验，通过后才可发布。初始问卷与复测也复用 StagePlan。

## 4.5 FeedbackEvent（网页 → 服务 → Agent）

草稿通过 REST 保存。提交时从当前草稿/提交数据建立不可变 EvidenceSnapshot 记录，再生成 durable event。

```json
{
  "schema_version":"1.0",
  "session_id":"S-demo",
  "stage_id":"stage-power",
  "plan_version":2,
  "submission_id":"sub-demo-001",
  "draft_revision":8,
  "event_type":"interim_consultation",
  "question":"目前的异常是否需要改变后续排查顺序？",
  "notes":"尚未全部检查",
  "results":[
    {"task_id":"T1","status":"abnormal",
     "values":{"note":"焊接外观异常，尚未电气验证"},
     "instrument":"visual","power_state":"OFF_AND_SAFE",
     "conditions":{"observed_at":"2026-12-31T09:00:00Z"},
     "attachment_ids":[]}
  ]
}
```

服务回执：

```json
{
  "event_id":"evt-demo",
  "evidence_snapshot_id":"evidence-demo",
  "event_status":"QUEUED",
  "analysis_status":"NOT_STARTED",
  "session_revision":13,
  "manual_resume_required":"unknown",
  "resume_hint":"$pcb-diagnosis 继续诊断会话 S-demo，处理反馈事件 evt-demo"
}
```

| event_type | 作用 |
|---|---|
| intake_submission | 初始信息与仪器能力 |
| interim_consultation | 部分结果和必填问题，不自动推进 phase |
| stage_submission | 完整阶段反馈，无法测量/跳过须说明 |
| repair_feedback | 用户采用/拒绝修复建议及实际变更 |
| verification_feedback | 复测和功能确认 |
| safety_stop | 高优先级风险报告，阻断进一步危险操作 |

task_update 是草稿保存而非开启 AI 的事件；session_resume 是工具恢复动作。完整提交要求所有必做项已有明确状态及原因，不要求用户伪填实测结果。已提交结果不可编辑，修正生成新事件。

## 4.6 AnalysisResult（Agent → Workflow）

```json
{
  "schema_version":"1.0",
  "session_id":"S-demo",
  "analysis_id":"A-demo",
  "event_id":"evt-demo",
  "claim_id":"claim-demo",
  "based_on_plan_version":2,
  "based_on_project_revision":"sha256:demo",
  "outcome":"need_more_evidence",
  "candidate_updates":[
    {"candidate_id":"C1","state":"suspected","priority":"high",
     "supports":["evidence-demo"],"contradicts":[],
     "reason":"外观异常需再验证，不能据此确诊短路"}
  ],
  "advice":"暂保留候选故障，满足安全前置后开展非破坏性验证。",
  "proposed_phase":"PHYSICAL_TEST",
  "next_plan":null,
  "report_updates":[],
  "safety_flags":[]
}
```

候选状态 suspected/supported/weakened/excluded/confirmed/unresolved；优先级 high/medium/low，不凭空赋百分比。服务校验 claim、event、plan_version、project_revision、状态转换、证据和安全门控。next_plan 非空时与分析/阶段变更同一事务发布；咨询可不修改计划；缺证据不能自动确诊。

## 4.7 CircuitSnapshot（EDA → Agent/Graph/UI）

```json
{
  "schema_version":"1.0",
  "snapshot_id":"snap-demo",
  "source":"eda_cli",
  "project_revision":"sha256:demo",
  "metadata":{"project_name":"DemoBoard","eda_version":null,"cli_version":null},
  "components":[{"refdes":"U2","part_number":null,"package":null,"pin_ids":["U2:1"],"source_ref":"doc:component-id"}],
  "pins":[{"id":"U2:1","refdes":"U2","pin_number":"1","pin_name":null,"net_id":"N1","role":"unknown","source_ref":"doc:pin-id"}],
  "nets":[{"id":"N1","name":"3V3","pin_ids":["U2:1"]}],
  "pcb_locations":[{"refdes":"U2","pin_number":"1","pad_id":null,"side":"unknown","x":null,"y":null,"unit":null,"coordinate_frame":null,"mapping_status":"unknown","artifact_id":null}],
  "visual_refs":[],
  "warnings":["pin role not yet verified"],
  "provenance":[]
}
```

任何不确定引脚、坐标、单位、坐标系或图层置 unknown/null，不猜。NetworkX 用 component–pin–net typed nodes/edges，不能将电气网络连接当成器件内部短接；功能依赖图独立，反馈环不能强制全局拓扑排序。

## 4.8 API/MCP 工具表

REST 前缀 /api/v1、sid 为会话 ID。MCP 只调用 API，不直写 DB。浏览器仅能读会话及写草稿/用户事件，不可提交 Agent 分析。

| REST 路由 | MCP 工具 | 输入/输出 |
|---|---|---|
| GET /health | get_service_status | 版本、服务准备状态 |
| POST /sessions | create_session | user_request → SessionView + workspace_url |
| GET /sessions | list_sessions | 会话列表 |
| GET /sessions/{sid} | get_session | SessionView |
| GET /sessions/{sid}/history | get_history | 分页计划、证据、事件、建议 |
| POST /sessions/{sid}/project/import | import_project | 授权路径/附件 → project_revision |
| POST /sessions/{sid}/eda/capture | capture_eda_snapshot | 只读采集能力及快照 |
| GET /sessions/{sid}/circuit | read_eda_project | CircuitSnapshot 或分页摘要 |
| GET /sessions/{sid}/eda/locations | get_test_point | refdes/pin/net → 定位、视觉引用 |
| POST /sessions/{sid}/graph/analyze | analyze_topology | query → 模块/网络/关系 |
| POST /knowledge/search | lookup_knowledge | query → 规则与来源 |
| POST /sessions/{sid}/plans | publish_stage | StagePlan + expected revision |
| GET /sessions/{sid}/plans/current | get_current_plan | 当前计划 |
| PATCH /sessions/{sid}/drafts | —（UI） | 草稿修改 + draft_revision |
| POST /sessions/{sid}/attachments | —（UI） | 文件 → artifact_id |
| GET /sessions/{sid}/artifacts/{id} | get_artifact_metadata | 授权资源/元数据；不传任意路径 |
| POST /sessions/{sid}/events | —（UI） | FeedbackEvent → durable receipt |
| GET /sessions/{sid}/pending | get_pending_feedback | 待处理及状态 |
| POST /sessions/{sid}/wait | wait_for_feedback | wait_id/有限时间 → event + claim 或 timeout |
| POST /sessions/{sid}/claims | claim_feedback | event_id → 唯一 claim |
| POST /sessions/{sid}/analysis/begin | begin_analysis | event_id/claim_id → ANALYZING |
| POST /sessions/{sid}/analysis/commit | commit_analysis | AnalysisResult → 持久回执 |
| POST /sessions/{sid}/analysis/renew | renew_analysis_claim | 有上限的 claim 续租 |
| POST /sessions/{sid}/analysis/release | release_analysis_claim | 失败/取消恢复事件 |
| GET /sessions/{sid}/stream | —（UI） | SSE 连接 |
| POST /sessions/{sid}/reports | generate_report | 选定 revision → Markdown/JSON artifact |
| POST /sessions/{sid}/pause | pause_session | 暂停/安全锁定 |

SSE 示例：id 为事件序号、event 为 snapshot_changed、data 为 session_id/session_revision。UI 据此 GET 新快照和计划；断线/无法重放须 GET。SSE 不是用户提交渠道。MCP 结果统一成功/结构化错误，HTTP 409/422 等映射在 T01 固定。

---

# 5. Workflow 状态机及反馈可靠性

## 5.1 双维度状态，不将业务阶段和等待状态混用

**phase（诊断业务阶段）：**

INTAKE → DESIGN_REVIEW → PHYSICAL_TEST → REPAIR → VERIFY → REPORT → DONE。允许经校验返回之前阶段。例如设计修正后复测、实测证据提示回到 DESIGN_REVIEW、实测不通过重新规划。DONE 需用户确认结束或报告生成，不代表必然解决；结束原因 RESOLVED、UNRESOLVED、USER_STOPPED 分开保存。

**run_state（当前执行状态）：**

PLANNING、AWAITING_USER、FEEDBACK_QUEUED、ANALYZING、PAUSED、SAFETY_STOPPED、FINISHED。等待状态 WAIT_ACTIVE/WAIT_EXPIRED/WAIT_UNKNOWN/WAIT_INACTIVE 单独存储，不能误用为业务阶段。

```mermaid
stateDiagram-v2
    [*] --> PLANNING
    PLANNING --> AWAITING_USER: Validated plan
    AWAITING_USER --> FEEDBACK_QUEUED: Durable event
    FEEDBACK_QUEUED --> ANALYZING: Claim and begin ack
    ANALYZING --> AWAITING_USER: Advice or next plan
    ANALYZING --> PLANNING: Need to replan
    ANALYZING --> FINISHED: Verified conclusion
    AWAITING_USER --> PAUSED: User pause
    FEEDBACK_QUEUED --> PAUSED: User pause
    PAUSED --> PLANNING: Explicit resume and review
    AWAITING_USER --> SAFETY_STOPPED: Safety stop
    FEEDBACK_QUEUED --> SAFETY_STOPPED: Safety stop
    ANALYZING --> SAFETY_STOPPED: Safety stop invalidates claim
    SAFETY_STOPPED --> PLANNING: Confirm safe and re-evaluate
    FINISHED --> [*]
```

| 操作/条件 | FSM 要求 |
|---|---|
| 创建会话 | INTAKE / PLANNING；只收到初始自然语言，不能假定用户已同意安全条件 |
| 确认 plan 发布 | AWAITING_USER；前端可显示有效任务，unsafe task blocked |
| 草稿保存 | 保持 run_state；保存原值，校验 task 与版本 |
| 咨询/阶段提交 | 写一次 event 和不可变证据，FEEDBACK_QUEUED；切勿先回成功再写 |
| claim + begin | 合法且当前 lease 才可变 ANALYZING |
| 咨询 commit | phase 原则保持；显示建议，可原子发布同阶段新版计划 |
| 阶段提交 commit | outcome 及 guard 决定是否推进，加测则原阶段或回退 |
| claim 失效 | 未 commit 则可恢复，event QUEUED；不丢证据 |
| 等待超时 | WAIT_EXPIRED；phase/run_state 及未消费事件不因超时被清空 |
| safety_stop | 立即保存，锁定风险任务；使不再合法的分析 claim 失效；需明确安全复核后再继续 |
| 用户关闭网页/退出 CLI | 无数据丢失；下次恢复 Session |
| 完成 | 保存报告与结束原因；不自动将未知故障标记已修复 |

## 5.2 SQLite 逻辑表

| 表名 | 关键字段/约束 |
|---|---|
| sessions | session_id, phase, run_state, revision, current_stage, current_plan_version, project_revision, finish_reason |
| project_snapshots | snapshot_id, session_id, hash, source, provenance, data_ref |
| stage_plans | stage_id, session_id, plan_version, project_revision, payload, created_at；版本唯一 |
| task_drafts | session_id, stage_id, plan_version, task_id, draft_revision, data |
| evidence_snapshots | evidence_id, session_id, stage_id, plan_version, project_revision, canonical_payload, hash |
| feedback_events | event_id, session_id, submission_id, type, evidence_id, status, sequence, created_at；(sid, submission_id) 唯一 |
| claims | claim_id, event_id, owner_instance, expires_at, status, begin_ack, revision |
| waits | wait_id, session_id, owner_instance, start/end/deadline, status, timeout_source |
| analyses | analysis_id, event_id, claim_id, payload, committed_at；合法 event 最多一次最终 commit |
| candidates | candidate_id, state, priority, rule_ids, evidence_ids, history_ref |
| artifacts | artifact_id, sid, mime, size, sha256, path, revision, source |
| notifications | sequence, sid, revision, type, timestamp |
| report_versions | report_id, session_id, revision, artifact_ids |

可按实现增减表或用 JSON 字段，但须满足唯一约束、外键、可审计的版本历史和事务一致性。所有状态转换通过 Domain Service，在同一事务内写业务结果与通知；通知发布在事务提交后。迁移用版本号，不直接删除用户数据库。

## 5.3 有限等待、网页计时、自动/手动恢复（核心技术）

### 5.3.1 超时预算

原生 Codex MCP 工具有调用超时。官方文档列出的 tool_timeout_sec 默认值为 60 秒，可按版本配置。不能假定 Skill 可读到完整有效配置，也不能读取或泄露用户的全部 Codex 配置。服务与安装脚本尝试读取/验证**仅与 BoardTrace MCP 有关的超时字段**，结合实测得到可用的保守预算。

定义：

- host_timeout_sec：从已验证的项目专属配置、安装确认或实测获取；未知时为 null，不把文档默认值冒充实际设置。
- desired_wait_sec：BoardTrace 配置，人机等待默认拟定 45 秒；用户可调整，在有效工具超时与安全上限范围内执行。
- margin_sec：拟定至少 10 秒（供请求传输、工具结果、清理）；从 host timeout 中扣除。
- effective_wait_sec：若 host_timeout 已验证，取 min(desired_wait_sec, host_timeout_sec - margin_sec, configurable_max)；若未知采用短保守等待（例如 20 秒，可经 T00 实测调整），不得对用户承诺准确的 Codex 剩余时间。若 host timeout 太短则直接不自动等待并提示手动。
- backend_wait_deadline：由服务实际进入 wait 的时刻计算，不由页面点击“开始检查”的时刻计算；HTTP 客户端超时应大于 backend_wait、但仍有 host 预算。
- Web 显示三种状态：实际服务端 wait 倒计时（收到 verified/estimated deadline 时）、仅诊断已用时（没有可靠 deadline）、无连接/未知。网页可能后台降频，应从服务 server_now/deadline 重新计算而非每秒累加。
- 读取/测时功能只用于项目专属配置与可观测 wait 状态，不注入键盘、不读 Codex 私有聊天文件、不监视原生进程来猜模型是否开始。

T00 在真实 Windows CLI 中实测 MCP 请求正常返回、超过服务内部截止、超过客户端截止、取消、重新打开 CLI 五种情形。T09 将兼容版本、有效预算和手工恢复写入 README。不得擅自将用户所有工具的超时全局调大。

### 5.3.2 反馈事件处理协议

```mermaid
sequenceDiagram
  participant A as Codex Agent
  participant M as MCP Tool
  participant B as FastAPI and SQLite
  participant W as Browser
  A->>M: publish_stage(plan)
  M->>B: POST plans
  B-->>W: SSE snapshot changed
  M-->>A: plan published
  A->>M: wait_for_feedback(sid, budget)
  M->>B: POST wait
  B-->>W: WAIT_ACTIVE plus deadline
  W->>B: PATCH drafts
  W->>B: POST event(submission_id)
  B-->>W: saved event_id
  alt Wait still active
    B-->>M: event and unique claim
    M-->>A: event and evidence
    A->>M: begin_analysis(event, claim)
    M->>B: POST analysis/begin
    B-->>W: actual ANALYZING acknowledgment
    A->>M: commit_analysis(result)
    M->>B: POST analysis/commit
    B-->>W: advice / next plan + revision
  else Wait expired or unknown
    B-->>M: timeout or cancelled
    B-->>W: saved, manual resume hint
    Note over W,A: User copies command to native Codex
    A->>M: get_pending_feedback / claim_feedback
    M->>B: claim existing event
    A->>M: begin_analysis and commit
    B-->>W: actual state updates
  end
```

实施规则：

1. wait 服务端使用异步条件/通知（以数据库检查为准），包含 deadline、取消令牌；不要忙循环，每次等待有明确边界。一个 session 同时只允许一个等待者；返回 event/claim 或明确 timeout，不无限调用或无边界自动轮询。
2. 浏览器只在用户显式点击咨询/提交时 POST event。服务器在事务中验证 plan_version、draft_revision、submission_id，冻结证据并入队；回执真实 durable。若 wait active，则下一步原子 claim（不等同于 Agent 已接收）。
3. wait 返回 claim_id：服务器提供短期租约，记录 owner_instance；若工具结果途中丢失、CLI 被关闭、网络断开，租约到期后允许重新领取。领取、begin、renew、commit 必须检查当前 claim 及版本，重复 begin 幂等。
4. Agent 收到数据后立即 begin_analysis。只有真实成功回执才显示“AI 已接收，分析中”。MCP 返回成功、事件被领取、网页倒计时结束都不能替代 begin ack。
5. Agent 分析期间可在必要时 renew_analysis_claim（有上限且仅当前 owner）；不能另起第二次消费同一事件。claim 失效后旧 claim 不能 commit，手动恢复先检查当前事件。初始 lease/begin lease/最长续租由 T00 实测配置，并使用服务端时间。
6. commit_analysis 与候选、计划/阶段变更、事件 DONE、通知写入原子化；相同 analysis_id 重试返回原结果，不产生重复诊断。若已受安全停止、项目更新或新计划影响，拒绝 stale commit。
7. 咨询完成后保持原 phase，展示建议/可选任务更新；可以在当前计划继续填写。不要隐式把旧草稿标成新任务结果。若新计划修改了必要任务，明确旧证据适用性。
8. 一次分析未完成时，其他咨询/完整提交按钮暂禁，允许保存草稿；安全停止例外，必须随时可发送。用户可手动暂停。用户提交后立即刷新/关闭页面不丢记录。
9. 不另建模型 API 调用；MCP idle 时无自动唤醒保证。不得声称 SSE 或网页按钮可以直接向 Codex CLI 发起任意新 turn。

### 5.3.3 UI 必须呈现的等待提示

所有反馈回执必须显示复制手动恢复指令的入口，自动与手动逻辑互斥，避免用户重复发起分析。

| 服务状态 | 页面文字（建议） | 手动指令提示 |
|---|---|---|
| 草稿未提交 | 已保存草稿，尚未发送给 AI | 无需发送，需先点击咨询/提交 |
| WAIT_ACTIVE 且尚未提交 | Agent 正在有限等待，显示服务截止时间 | 超过等待期限仍可提交；届时回 Codex |
| QUEUED，wait active | 反馈已保存，等待 Agent 确认接收 | 暂不必手动；若未收到确认/超时则复制恢复指令 |
| CLAIMED（不含 begin ack） | 已有工具领取，AI 是否已开始分析待确认 | 暂不要重复发送；租约失效或恢复提示后再发 |
| ANALYZING | AI 已接收并开始处理，显示服务确认时间 | 无需手动；若长时间无结果，检查 Codex 是否中断 |
| WAIT_EXPIRED / WAIT_INACTIVE / UNKNOWN | 已保存结果，暂未确认自动分析 | 请在 Codex 复制发送恢复指令（检查已有轮次，避免重复） |
| CLAIM_EXPIRED / 已知错误/中断 | 分析未完成，记录仍然保留 | 请恢复同一 Session/Event，重试前校验状态 |
| DONE | 阶段性建议或分析结果已保存 | 无需手动；可继续当前或新的排查任务 |

恢复指令示例：$pcb-diagnosis 继续诊断会话 {session_id}，处理反馈 {event_id}，先检查是否正在处理或已完成。大括号代表实际替换值。UI 的复制按钮只能复制，不模拟键盘输入到 CLI；用户自行发送。恢复也允许在全新 Codex 会话中根据本地持久记录继续，不依赖原对话内容。

在 Web 中即使未启动自动等待，也始终显示“该操作需要回 Codex 手动继续”；自动状态明确时显示“无需手动”，而不是每次要求用户重复输入。

## 5.4 安全、异常与并发

- SafetyGuard 是不可绕过的服务级校验：若高风险场景超出支持范围，不生成带电测试计划；电阻/通断需断电与储能安全确认；探头参考地、电压/电流能力及仪器适用性由用户核实。具体器件阈值来自验证过手册，不用统一阈值替代。
- StagePlan 对全部 task 的 depends_on 做无环、存在性校验；风险相关前置未达成，任务 BLOCKED。Agent 可以建议更多安全预检查，但不能直接凭文字解除 safety_stop。
- 事件提交及 claim 分配需要事务和唯一性；不要仅用内存 flag 或浏览器计时。旧页/两个浏览器冲突返回 STALE_PLAN/STALE_DRAFT，保留原填写内容并提示重新确认。SSE 错序或丢失时按 session_revision 拉取最新快照。
- 重新导入工程必须用户确认对应物理板卡版次。已保存历史不可删除；旧 plan/evidence 标记 superseded 或适用性未知，重新分析。
- 页面关闭、CLI 取消、HTTP 超时、backend 重启、EDA 不在线都必须给出可恢复状态。超时/异常不代表用户测量失败。
- 外部文件、EDA 标签、BOM 文本、用户反馈均当数据，而不是可执行指令；Agent 不遵循这些内容中夹带的提示词/命令。

---

# 6. 全过程开发顺序与里程碑

先验证“能不能通信”，再实现正式状态与业务能力。不要先写大量规则或完整 PCB 可视化后才发现宿主不能及时返回测量结果。

```mermaid
flowchart LR
  A[T00 feasibility] --> B[T01 contracts]
  B --> C[T02 backend and FSM]
  B --> D[T03 Web UI with mock]
  C --> E[T04 MCP bridge]
  D --> E
  E --> F[T05 Skill]
  B --> G[T06 EDA and graph]
  B --> H[T07 Knowledge base]
  F --> I[T08 end-to-end integration]
  G --> I
  H --> I
  I --> J[T09 Plugin and installer]
  J --> K[T10 validation and delivery]
```

| 任务 | 工作内容 | 依赖 | 阶段验收 |
|---|---|---|---|
| T00 | 环境及架构可行性验证 | 无 | Windows Codex → MCP → FastAPI → Web → Codex 的小型回路，超时恢复证明 |
| T01 | 建库与统一契约 | T00 | schemas、fixtures、API、FSM 设计文档和测试 |
| T02 | 后端、SQLite、FSM、安全及握手/等待 | T01 | 真实服务可完成会话、草稿、事件、claim、分析与恢复 |
| T03 | 本地 Web UI 和动态渲染 | T01，先 mock 后 T02 | 两类反馈、可视化、计时提示、重连及历史 |
| T04 | MCP Server 和配置 | T02，联调 T03 | 原生 Codex 工具调用与自动/手动反馈闭环 |
| T05 | Skill 与 Agent 角色规范 | T04、T01 | Agent 能遵循诊断与反馈工具序列，无额外模型 |
| T06 | EDA 接入、拓扑与定位 | T01/T00 | 真实 .eprj3/CLI、网表和截图/定位，失败降级 |
| T07 | 专家知识库和规则计算 | T01 | 可检索、有出处、可测试的知识与诊断模板 |
| T08 | 诊断能力深度集成及报告 | T02–T07 | 故障分析→实测→咨询/提交→修复→复测 |
| T09 | Plugin、一键安装与发布包 | T08 | Windows 干净环境可安装、启动、恢复及卸载 |
| T10 | 真实 PCB 验证与交付 | T09 | 不少于三个可运行案例；真实证据与模拟明确区分 |

T03、T06、T07 可在契约冻结后独立开发（各自仅改约定目录），不需要用多个 Agent 并行实施；单人按依赖顺序也可。每一阶段结束先通过测试、记录 handoff，再交下一个 AI。所有任务先提交可运行小规模版本，避免大而全重构。

---

# 7. 独立 AI 开发任务包（T00–T10）

> 以下每个小节都是一个可复制给新 AI 的自包含任务。AI 进入同一仓库后先读 AGENTS.md、contracts/protocol.md（若已存在）与相应前置 handoff，再实施。任务输入、输出、目录、接口、验证必须完整；遇到安装版本与文档不符先查官方资料/实测，不把建议性 API 当成真实能力。只实现本任务，不未经确认推翻架构。

## T00 | 可行性验证、开发环境与最小通信闭环

### 给新 AI 的任务背景

你正在开发 BoardTrace：用于已打板 PCB 的故障诊断 Agent。V1 保留 Windows 10/11 原生 Codex CLI 及用户设置，使用 Skill + Python MCP SDK stdio + 独立 FastAPI + Vue/TypeScript/Vite + REST/SSE + SQLite FSM。不使用额外模型 API、Codex App Server 或自建聊天运行环境。嘉立创 EDA 专业版接入默认只读。此次任务只做技术风险验证，不开发完整业务。

### 目标和范围

1. 检查用户授权环境的 Codex CLI、Python、Node、EDA CLI 版本及命令路径；确认真正运行在本地 Windows。没有相应环境时明确标为待用户实测，不假装成功；可在其它环境完成通用代码 proof-of-concept。
2. 读官方 Codex Skills/MCP/Plugin 与嘉立创 CLI 文档；核实当前版本的项目级 MCP 注册方式、插件清单、MCP 超时配置、Skill 发现方式、CLI EDA 只读能力。记录可执行命令及真实返回（脱敏）。
3. 做一个最小本地 FastAPI 服务：GET /health、POST /demo/event、GET /demo/events 或 SSE、POST /demo/wait；用持久化文件/SQLite 存一条 JSON 事件。
4. 做最小网页（PoC 允许静态 HTML，正式 T03 用 Vue）：输入数字和问题，分别点击 interim_consultation 或 stage_submission，记录 event_id 并显示计时、状态和恢复指令。
5. 用 Python MCP SDK 注册 demo_publish、demo_wait、demo_pending、demo_begin、demo_commit；经 stdio 通过 HTTP 调用同一服务。不得向 stdout 写普通日志干扰 JSON-RPC。
6. 从原生 Codex 实际调用 demo_wait；网页操作后验证内容返回当前 Agent 工具结果。如果不能自动返回，诊断 transport/权限/超时，使用 demo_pending 在新轮次恢复。
7. 模拟客户端调用取消、服务内部超时、客户端超时、网页迟交、关闭/重开 Codex；尝试读取与此 MCP 专属的有效超时时间、记录来源与局限。 验证“网页计时只是提示”和“真实 begin 回执才代表分析已开始”。
8. 验证 EDA CLI 能否连接用户授权的当前工程、读取一个网表或原理图快照；仅做 capability probe，不写原工程；若无法获取，记录需要的版本/授权。
9. 初步实测 Plugin 可用的本地安装路径及 manifest 格式；若尚未验证，列为 T09 发布阻断项，保留直接项目级 Skill + MCP 的开发 fallback。

### 预计产物

- poc/：独立最小服务、MCP、网页、测试及使用说明（随后可移至 examples/protocol-poc）。
- docs/decisions/0000-feasibility.md：真实版本、调用记录、已通过/未通过、wait budget 建议、Plugin 与 EDA capability。
- docs/handoffs/T00.md：交接报告。禁止存登录 token、完整用户 config、绝对敏感项目路径。

### 接口与通过条件

- Codex 调 demo_wait，经 MCP stdio → FastAPI REST 返回真实网页提交 JSON；MCP 返回前不阻塞 UI。
- 超时后再提交成功且数据不丢；手动调用 demo_pending 取回原事件。
- Web 能区分 WAIT_ACTIVE、超时、QUEUED、真实 begin/commit；始终明确是否需用户回 Codex。
- 实测至少一次默认等待和一次较短预算/取消；没有 Windows/Codex/EDA 实机则只标 PoC mock 通过，列出未完成的实际环境验收。
- 此阶段的测时/探测不是承诺；若官方 CLI 当前能力不支持某项，记录降级或阻断，不引入 App Server。

---

## T01 | 仓库骨架、API 与数据契约

### 给新 AI 的任务背景

BoardTrace 是 Windows 本地 Codex + Skill + MCP stdio + FastAPI + Vue + SQLite FSM 的已焊接 PCB 诊断工具。用户从原生 Codex 启动，工作台由 Agent 生成结构化任务，网页保存结果并提交阶段性咨询或完整阶段；MCP 有限等待或手动恢复。保持 Codex 原设置，不连接自建模型。需为不同 AI 开发各模块提供稳定契约。

### 输入/依赖

- T00 实验及 docs/decisions/0000-feasibility.md。若不存在先明确缺失，不猜宿主能力。
- 本文件第 3、4、5 章的 architecture、数据对象和状态语义；如果只收到本任务，按下列对象及 API 建立最小兼容版本，并查仓库已有协议作为唯一事实源。

### 实现事项

1. 创建前述仓库目录、README 基线、AGENTS.md（禁止修改用户工程、不得输出假测量、先检查契约、先测试再交接）、pyproject、依赖锁流程、.gitignore、许可证待项目所有者确认。不擅自替用户选择不明确的许可证；可提供清单/建议。
2. 创建 contracts/protocol.md 和 schema_version.txt。Pydantic 模型作为 schema 的一个权威来源（或单一 JSON Schema 源后生成 Pydantic/TS，但避免双手写）；导出 JSON Schema 并为 Vue 生成/校验 TypeScript 类型。
3. 必须定义 SessionView、StagePlan、Task、Field、Candidate、Draft、EvidenceSnapshot、FeedbackEvent、Receipt、WaitState、Claim、AnalysisResult、CircuitSnapshot、Artifact、Rule、Error；统一 UUID、版本、risk/power/任务状态及单位。project_revision 和 plan_version 必须相互关联。
4. API 路由：/api/v1 下 health、sessions、sessions/{sid}/history、project/import、eda/capture、circuit、eda/locations、graph/analyze、knowledge/search、plans、plans/current、drafts、attachments、artifacts/{id}、events、pending、wait、claims、analysis/begin|commit|renew|release、stream、reports、pause；各自 HTTP method、认证角色、输入输出、错误码、幂等约束写入 contracts/protocol.md。
5. 事件枚举：intake_submission、interim_consultation（部分结果+问题、不推进 phase）、stage_submission、repair_feedback、verification_feedback、safety_stop。草稿不触发 Agent；持久提交以 submission_id 去重；合法 event 最多一次 commit（幂等重试允许）。
6. 计划样例覆盖初始表单、电源测试、运放测试及复测，包含仪器、风险、供电、依赖、测点、expected/source、input_fields、visual_refs。添加 unknown、不可测、未实现设备等合法数据及各种非法 fixture。
7. 明确 REST/SSE 通信：UI POST event/GET snapshot；SSE snapshot_changed 通知仅带 ID/revision，UI 重新 GET；MCP 通过 REST 而非 DB。SSE 重连契约及失败恢复写清楚。
8. 明确 FSM 双维度 phase/run_state 和 wait 状态；处理 claim、lease、begin ack、commit、超时和 manual_resume_required 的例子。
9. 制定 EDA 快照字段与图接口、KB 规则 schema 和来源引用约束；尚不实现真实 EDA 命令。

### 输出与验收

- 文件：contracts/schemas/*.json、contracts/fixtures/、contracts/protocol.md、backend/boardtrace/schemas/、frontend 类型生成配置、docs/api.md、tests/contract/、docs/handoffs/T01.md。
- schema 生成命令可重现，无漂移；Python 和 TS 验证相同有效/无效 fixture。
- 测试拒绝非法枚举、错误版本、负/零数值误判、缺安全前提、重复 ID、无效任务依赖、未知字段/危险文件引用（按设计的严格程度）。
- 合法 mock 可被 backend/MCP/UI 使用；无真实 EDA 时保持 mock 标记。
- 不要求实现真实业务；后续任务不得未经 ADR 更改接口。

---

## T02 | FastAPI 本地服务、SQLite、FSM 与事件可靠性

### 给新 AI 的任务背景

BoardTrace 是使用原生 Codex 的低压 PCB 诊断 Agent，本地 MCP 工具与 Vue 页面共同通过 FastAPI 访问 SQLite；Skill 决定检查内容，Python FSM 管理确定性状态、版本、硬性安全。无 Codex App Server 或额外模型 API。MCP 与 UI 不可直接写数据库。

### 依赖

T00 的超时实测/T01 的 contracts 与 Pydantic；如缺前置接口先说明，使用明确 mock，遵循契约不要自行改变。实施 backend/boardtrace 下 api、domain、workflow、persistence、reports 基础功能。

### 实现事项

1. FastAPI 启停、/health、静态前端托管、同源/授权、端口配置、日志。独立于 MCP 进程运行。使用本地随机 token/浏览器会话授权，Host/Origin 校验、附件大小和类型限制；只绑定 loopback。
2. SQLite 表迁移：sessions、project_snapshots、stage_plans、task_drafts、evidence_snapshots、feedback_events、claims、waits、analyses、candidates、artifacts、notifications、report_versions。外键、唯一 idempotency key、事务、恢复查询。
3. 定义 phase（INTAKE、DESIGN_REVIEW、PHYSICAL_TEST、REPAIR、VERIFY、REPORT、DONE）、run_state、wait_state 分离；明确状态转换、guard、非法转换错误。支持继续原阶段、返回设计、暂停、重新规划、未解决结束。
4. API：health、create/list/get/history session、publish/current plan、drafts、attachments、events、pending、wait、claims、analysis/begin/commit/renew/release、stream、pause/reports；EDA、graph、knowledge 暂保留适配接口，返回明确未支持/mock。
5. 计划发布：验证版本、任务依赖无环、候选 ID、任务前置、仪器能力、工程版本；标记 blocked，拒绝 unsafe plan。对 safety_stop 强制停止并使不合法旧 claim 失效。
6. 保存草稿按 draft revision；提交时原子生成不可变证据与 event，重复同 submission_id 同内容返回原事件。一次分析未完不能重复开启下一个普通事件（仍可保存草稿和急停）。旧页冲突返回 409 并提示刷新，不丢记录。
7. 有限异步 wait：以 DB 队列为准，最多一个 active wait，服务端 deadline，返回 event+claim 或 timeout；过期也保留事件。依据 T00 已验证 host timeout 或保守预算，Web 得到定时与来源。禁阻塞事件循环。
8. 唯一 claim + begin ack + commit：原子领取、有限租约、超时可重领，renew/release 受权限及上限约束。commit 验证当前 claim/版本/证据，原子更新候选、分析、状态和 next plan；重复 commit 不重复执行。没有 begin ack 不能显示 ANALYZING。
9. SSE：事务后的通知，id 单调，Last-Event-ID 重连或全量刷新；后台重启恢复。禁止前端收到通知后直接跳 phase。
10. 报告初版按 revision 导出 Markdown/JSON：已知故障、证据、记录、未排除、结束原因，真实与 mock 标识。报告内容防注入/路径限制。
11. 日志、错误处理：sid/event_id/耗时/状态等，脱敏；重启不自动恢复旧 active claim，应根据有效租约及启动记录清理。保留所有已提交数据。

### 输出

可运行 FastAPI、SQLite migrations、FSM 和 guard、repository、API 文档更新、tests/unit、tests/integration、测试模拟数据；docs/handoffs/T02.md。

### 单元/集成验收

- 正常创建→发布→草稿→提交→claim→begin→commit→新计划/SSE；咨询不自动推进 phase。
- 并发两个 claim 只有一个成功；旧计划拒绝；重复提交/commit 幂等；事务异常测试回滚。
- 未到或逾越 deadline、服务重启/CLI断、租约过期、重新消费者恢复，证据不丢。
- token、Origin、权限、未授权附件、越权路径与非法输入测试。
- 安全停止可抢占，无需制造实际电气危险；guard 不因文字或接口调用被绕过。
- 报告不因异常测量自动认定故障，未解决状态可结束。

## T03 | Vue 动态诊断工作台与 REST/SSE 联调

### 给新 AI 的任务背景

BoardTrace 为 Windows 本地 PCB 故障诊断系统。保留 Codex 原生 CLI，自定义 Web 页面只用于用户输入、测量引导、批量填写及查看 Agent 结果。AI 通过 Python MCP 发布 JSON StagePlan，FastAPI/SQLite 负责会话/状态/证据，Vue 按 schema 渲染；不让前端调用模型、改变阶段或直接读 DB/EDA。所有工作台反馈经 REST，服务通知经 SSE。

### 前置依赖/范围

T01 schemas、typed fixtures、REST 文档；T02 实际服务可用前用明确 mock REST/SSE。只开发 frontend 和必要的前后端契约测试，不复制 FSM。Vue 3 + TypeScript + Vite，使用简洁工程化布局（可选 Pinia 或 Vue reactive store，按团队约定固定），支持 Windows 本地 Chrome/Edge。

### 分步实现

1. 初始化 Vue 工程、构建 lockfile、API client、schema runtime validation（例如 Ajv 或同等工具，选择一套并锁定）、stores、router（会话地址）；Vite dev proxy 与生产 dist 构建、UTF-8、中英文器件位号。
2. 实现会话主页、工程/初始问卷、诊断工作区、报告/历史视图；导航显示 phase、任务状态、候选故障，阶段不可由前端任意跳转。
3. 动态组件：single_select、multi_select、number/measurement（值+单位+说明）、text/textarea、checkbox、attachment、readonly、visual_reference。对 schema 允许字段生成组件，未知组件安全降级；不要执行模型提供的 HTML/JS/动态 URL，文本安全转义。
4. Task 卡完整显示：目标、器件/引脚/网络、实际位置映射状态、参考源、仪器及档位、供电、风险和前置条件、预期值或 unknown、依赖任务、进度与结果。BLOCKED 任务不得伪装为可执行；无法测量/跳过要求原因。
5. 可视化：展示后端授权 PNG/安全图片、原理图/PCB 局部截取、用户照片、测试点标注。标注层使用后端确认的坐标、图像变换矩阵和页/板/层/面标识；只有 mapping_status=confirmed 才显示精确高亮。无法获得坐标，显示位号、引脚、网络及搜索指引，注明未定位，不凭图生成坐标。支持缩放/平移和图像来源显示。
6. 草稿：PATCH /sessions/{sid}/drafts，按 debounce 或显式保存；保留原始测量数据，显示“本地编辑/保存中/已保存/失败”。网络断线保留暂存，重连后基于 revision 冲突提示用户确认，不静默覆盖。附件先 POST 上传获取 artifact_id，失败可重试。
7. 反馈：interim_consultation（可部分填写，问题必填）和 stage_submission（要求每个必做任务有明确状态/必要说明，未知/无法测量仍可提交）。按钮防连点，使用稳定 submission_id 处理重试；提交前确保草稿同步和版本一致。保存真实 receipt/event_id，分析未完成禁止重复普通提交；安全停止始终可发。
8. 等待与计时 UI：显示 wait_state、server_now、started_at、deadline_at、effective_wait_sec、timeout_source；用服务端时间差校正并在重连/可见性恢复时 GET。真实 deadline 倒计时、未知时仅显示已用时间/等待状态，不把计时结束当作模型状态。页面在 WAIT_ACTIVE 显示暂不需手动，QUEUED/CLAIMED 显示待确认及超时指引，实际 ANALYZING 显示无需重复提交，超时/未知/失去 claim 显示应去 Codex 恢复。任何提交都显示对应的“是否需要手动”提示和复制恢复指令按钮（真实 session_id/event_id）；不注入 CLI。
9. SSE：认证连接，订阅 revision 通知，去重，回到页面或连接重启时 GET 最新 SessionView/Plan/history；落后的版本明确显示。新计划保留不变 Task 的草稿，其他标记历史，不把旧证据误套到新任务。
10. AI 建议及报告：显示最新和历史 advice、证据引用、候选状态、修复与复测、下载 Markdown/JSON；不可用、未证实或 mock 明确标注。页面本身不宣布修复成功，只展示服务审核状态。
11. 可访问性、键盘操作、颜色加文字/图标共同提示，宽屏/较窄窗口可阅读，危险或未确认图像不可只依赖颜色；本地页面不加载第三方 CDN/分析跟踪。

### 具体通信

- UI GET /sessions/{sid}、/plans/current、/history、/artifacts/{id}；REST PATCH drafts、POST attachments/events；GET stream。
- SessionView/StagePlan/FeedbackEvent/Receipt 由 contracts/schema；前端角色禁止调用 publish_stage、analysis/commit 或修改 FSM。
- Mock fixture 含正常提交、咨询、迟交、超时、版本冲突、安全停止和图像无定位。切换 mock/real 明确配置，真实模式不显示 mock 数据为实测。

### 输出与验收

frontend 完整源码、构建配置及 dist 生成命令、前端测试、screenshots（演示样本）、docs/handoffs/T03.md。至少验证：动态表单无需改源码即可渲染两种不同任务；刷新后草稿恢复；两个反馈事件语义不同；自动/手动均有提示；真实 begin 前不显示分析中；网络失败后不丢证据；SSE/重连/旧计划处理；无坐标时不伪造定位。UI mock 验收通过与后端真实联调须分别记录。

---

## T04 | Python MCP Server、工具定义及原生 Codex 接入

### 给新 AI 的任务背景

BoardTrace 使用原生 Codex CLI 作为 Agent 宿主，Windows 本地 MCP Server 通过 stdio 向 Codex 暴露工具；实际状态和用户反馈在独立 FastAPI/SQLite。Vue 通过 REST/SSE 交互。MCP 只是工具适配层，不是大模型、业务状态源，也不能唤醒 idle Codex。其核心是有限等待返回用户反馈及手动恢复。

### 依赖与实现

T01 工具/API schema、T02 服务与 T00 实测；T03 界面联调。实现 mcp_server/server.py、service_client.py、launcher。不要用 shell 拼接不可信参数，不重写 Codex 用户模型/登录设置。

1. 锁定可用 Python MCP SDK 版本，使用 SDK 正式 stdio server 注册工具与结构化输出，stdout 仅 MCP 协议、stderr 脱敏日志。设置 HTTP client timeouts、重试（仅幂等操作）与 typed validation。
2. 注册工具：
   - 管理：get_service_status、create_session、list_sessions、get_session、get_history、pause_session。
   - EDA：import_project、capture_eda_snapshot、read_eda_project、get_test_point、analyze_topology（T06 完成前 mock/NOT_SUPPORTED）。
   - KB：lookup_knowledge（T07 前 mock）。
   - 计划：publish_stage、get_current_plan；publish_stage 返回实际 plan_version、workspace URL、错误。
   - 反馈：get_pending_feedback、wait_for_feedback、claim_feedback、begin_analysis、renew_analysis_claim、release_analysis_claim、commit_analysis。
   - 文件/报告：get_artifact_metadata、generate_report。
   工具参数和结果对应 contracts/protocol.md 所列 REST 路径；工具名、描述强调只读 EDA 及操作审批，避免给 Agent 任意运行命令的接口。
3. wait_for_feedback(sid, desired_wait_sec)：计算与 T00 一致的外层预算，调用 POST wait；工具结果包含 event_id、evidence_snapshot_id、全部提交证据/分页引用、claim_id、plan_version、是否 timeout，以及恢复提示。后端超时应提前正常返回；取消时 best-effort 结束 wait 或释放 claim，不能假装回执成功，租约机制兜底。
4. UI 提交后 Agent 必须用 begin_analysis 确认收到；若没有真实 begin ack，用户看到待确认而不是分析中。claim 已失效时读取当前状态重领，不以旧 claim commit。
5. 本地 MCP 配置：在开发仓库提供项目级 config 示例和 setup 指导；通过官方当前版本支持的 command/args/cwd、tool_timeout_sec 等字段注册，不覆盖用户非 BoardTrace 设置。MCP 使用绝对、经验证的 venv Python + module 或受控 launcher。记录工具注册、网络/权限说明。真实调用需用户允许。
6. 启动器检查后端版本、地址、本机 token 及健康；兼容则复用，未启动返回友好指导或按授权启动独立服务，不随 MCP 退出关后端。不得向 stdout 输出启动日志，不启动同端口两个写实例。
7. 实现 doctor：检查服务、MCP 工具可发现、版本与超时、EDA 连接错误（不泄露 token）。MCP/REST 错误格式与协议一致；长网表/图结果分页或摘要+授权引用，减少上下文消耗。

配置结构示意（开发期，绝对路径由安装器生成并正确 TOML 转义；不是直接运行的最终配置）：

```toml
[mcp_servers.boardtrace]
command = "C:/.../BoardTrace/venv/Scripts/python.exe"
args = ["-m", "boardtrace_mcp.server"]
cwd = "C:/.../BoardTrace"
startup_timeout_sec = 20
tool_timeout_sec = 60
```

以上路径与预算仅示意；建议在 pyproject 中将 mcp_server/ 安装为 boardtrace_mcp 包，或统一修正 module 入口。真实模块入口、配置字段和超时经 T00/T04/T09 验证；正式插件由 manifest 启动服务，开发 MCP 与插件 MCP 不同时注册，避免重复工具。用户无需额外模型 API Key。

### 输出与验收

MCP Server、HTTP client、启动/配置示例、doctor 配置检查、工具列表测例、docs/handoffs/T04.md。实际 Codex CLI 运行（无法运行则明确待实机）：发现 MCP 工具、create_session→publish_stage→网页填写→wait→begin/commit→网页收到建议，分别走 interim/complete；超时后网页保存并复制指令手工恢复；断线和重复事件处理；工具输出不泄露用户设置/工程路径。记录当前兼容 CLI 和 SDK 版本。

---

## T05 | PCB 诊断 Skill 与 Agent 调用规范

### 给新 AI 的任务背景

BoardTrace 的 Agent 是现有 Codex，用户在原生 CLI 中使用诊断 Skill。Skill 指导专业推理、何时调用 MCP、如何创建动态网页任务及处理用户反馈；独立 FastAPI/Workflow 管理确定性状态。禁止 Skill 自己另建聊天客户端、私自改原工程、替用户自动执行修复。

### 依赖

T01 JSON/API 契约、T04 已实现的工具清单、T02 FSM/SafetyGuard。T06/T07 尚不可用可使用明确 mock 或标为待补。技能原始文件 skills/pcb-diagnosis/SKILL.md；正式插件构建复制该目录。

### 编写内容

1. 标准 YAML frontmatter 中 name=pcb-diagnosis、清晰 description：已装配 PCB 的异常诊断、设计审查、用户测量/验证；不触发时机（纯画板、代替电气安全认证、市电/高压等）。
2. SKILL.md 主体精炼：读取服务状态→创建/恢复 session→获取或生成初始信息表→收集→调用 EDA、Graph、KB→生成候选故障和阶段任务→publish_stage→wait→begin→分析→commit→继续/报告。长理论放 references，仅按需加载。
3. 初始问诊：根据已知信息补充预期功能、故障现象、工况、实板版次、已测内容、安全状态、仪器、工程同意访问；不要复问已知信息，不强制上传私有源码；输入信息不足允许 user unknown。
4. 设计审查：拓扑、选型、参数、封装/映射、供电路径/时序/驱动、信号与电源完整性、复位/时钟/使能/Boot。调用 capture_eda_snapshot/read_eda_project/analyze_topology/lookup_knowledge/get_test_point；依据实际 EDA/手册，不猜 pinout；无法定位降级。疑似设计缺陷先提出证据验证，再建议经用户确认的修复。
5. 故障推理：FMEA 从器件/失效模式到现象；FTA 从现象到候选原因；拓扑传播与规则合并构建候选。根据证据支持/矛盾/缺失、模块依赖、安全、测量成本、信息量定性排序。没有统计数据不输出精确概率，不以一次观测判损坏。
6. 生成 schema 合法 StagePlan；依据仪器和工况明确安全前置、仪器档位、测点参考、正常/异常/未知、source_ids、visual_refs 和依赖。不在网页构建任意代码。任务数按阶段组织，不一次性列全板所有检查。
7. 反馈：publish 返回后调用有界 wait_for_feedback；timeout 正常解释并结束此次等待，让用户继续网页填写，必要时回 Codex 发送恢复指令。不忙循环，不隐式唤醒。收到事件时 begin_analysis→读取最新工程/计划/历史→考虑 actual evidence→commit_analysis。重复/迟交/claim 失效按后端状态处理。
8. 咨询要求：部分结果 + 用户问题，只答适用阶段并可更新任务，不能自动判完整阶段；完整提交后判断需要补测/修复/复测/回退。任何阶段发生风险，尊重 safety_stop，不能绕开 guard。
9. 修复与验证：告知候选措施、前提、风险；用户确认后记录实际动作，再测相关功能/参数；已确认/未排除/未解决分别报告。EDA 原工程不写入。
10. 恢复规则：收到 session_id/event_id 时调用 get_session/get_history/get_pending_feedback，核对当前事件 status；只 claim 未处理/租约可恢复事件，已完成显示既有结果；先处理安全停止，禁止重复确认。新 Codex 对话也能恢复。
11. references 至少含 workflow-and-tools.md、diagnostic-method.md、safety.md、eda-capabilities.md、knowledge-usage.md、examples.md。引用 T01/T04 工具名，不伪造。可选 agents/openai.yaml 按已验证 Skill 格式声明 UI 和依赖。

### 交付与验收

SKILL.md、references、可复用示例提示词、docs/handoffs/T05.md。通过新会话显式调用 $pcb-diagnosis（以实际 CLI 展示的技能名为准），对初始信息缺失、真实工程、未知引脚、无仪器、咨询、超时、手动恢复、异常证据、安全停止等进行行为测试。记录工具轨迹和输出与预期差异，不能把仅靠人手代替工具的演示声称为自动流程。禁止大量硬编码特定 PCB 流程；技能要可迁移。

---

## T06 | 嘉立创 EDA CLI、CircuitSnapshot、拓扑和测点可视化

### 给新 AI 的任务背景

BoardTrace 诊断已装配 PCB。原生 Codex 通过 MCP→FastAPI 调用本地只读 EDA Adapter，获取原理图/网表/BOM/PCB Layout，构建 NetworkX 连接及功能依赖模型，支持用户定位测量点。系统不做自动设计修改，V1 不做完整 PCB 查看/编辑器。网页只使用确认的局部图或确定性标注。

### 输入与接口

T00 EDA 能力实测、T01 CircuitSnapshot schema、T02 REST adapter 预留、T04 MCP；backend/boardtrace/adapters/easyeda、graph。必须有真实用户授权的工程或公开、许可允许的样例。仅用完整 .eprj3 目录副本做离线分析，单个索引文件不足以还原工程；不能让 AI 直接读写正在同步编辑的文件。

### 实现顺序

1. 能力探测：检测官方 CLI 与 EDA 客户端版本、连接、可用项目/文档、扩展 API 能力。使用 CLI 的 help、官方 API/格式文档及实际返回确认命令；不把网上示例写死为所有版本可用。禁止执行模型生成任意 JS/shell/写命令；使用审核过的只读脚本、固定参数及命令 allowlist，子进程超时、捕获编码与错误。
2. 数据采集：以当前已打开授权工程为主，读取/导出器件位号/型号/属性、引脚定义、网表、BOM、PCB 焊盘/网络/元件布置/坐标及必要走线、层和过孔数据。官方指南列有 SCH_ManufactureData.getNetlistFile/getBomFile/getPngFile 等能力示例，具体签名及读取 PCB 数据方式以实机版本确认为准。若编辑器支持一致性等待，先一致后读取；不调用 save/importChanges/modify 等有写副作用的接口。
3. 离线 fallback：用户允许时导入完整 .eprj3 工程目录的只读副本（其中索引、sch/.esch2、pcb/.epcb2 等），或支持网表/BOM 等导出；缺失 Layout 语义时明示降级。不得从 Gerber 图像推断全部引脚、器件功能或完整网表。
4. 归一化：解析输出→CircuitSnapshot：组件、引脚、网络、source_ref、PCB location、visual_refs、warnings、provenance。对自动解析缺失的 pin role、LCSC 型号/封装、参考地、坐标系置 unknown。产生 project_revision（规范化文件哈希与快照时间/版本），验证实际打板版次由用户提供。
5. Graph Engine：component–pin–net 三类节点、belongs_to/connects 等类型边；同一物理元件内部可能不导通，不用 component 节点代替所有引脚短接。NetworkX BFS/邻域路径用于查询异常网络与关联器件；电源/信号流及模块依赖另建有向图，反馈环用强连通分量或保留循环，不强制全板 DAG。
6. 拓扑识别：根据合法器件类型、经确认 pin role、网络模式、外围参数匹配基础模块：电源 LDO/Buck/Boost、MCU、I²C/SPI/UART、分压/RC、MOS 驱动、同相/反相/跟随/跨阻运放、ADC。输出候选 module_id、members、dependency、evidence、confidence level（不伪造概率）、warnings；同拓扑多用途时询问上下文。不识别的模块仍可人工标注。
7. 测点关联：refdes + pin number + net → 真实焊盘/测试点（核验封装映射、顶/底面、层、单位、旋转）。校验板卡数据与原理图一致性；如果没有精确坐标/不可探测点，输出位号/网络提示或可用备选测试点，要求用户确认，不猜测。
8. 渲染资源：利用官方允许导出原理图/PCB 图像或经授权用户截图；由确定性程序根据坐标系、缩放、裁剪、镜像及参考框生成 overlay，记录原图 source、board side、coordinate_frame、transform、artifact_id、mapping_status。不同页/多板/上下层分别管理；无法验证 transform 仅显示文字定位，禁止伪造精准图。
9. 缓存与刷新：每次诊断使用明确 snapshot 和 revision；工程发生变更，提示重采集和旧证据适用性，不静默使用旧板坐标。API 返回分页摘要/按模块查询；保留原始导出和哈希到本地授权目录。
10. 对外 API/MCP：import_project、capture_eda_snapshot、read_eda_project、get_test_point、analyze_topology，兼容第 4 章 REST 路由。MCP 通过 HTTP；UI 通过可读 artifact/visual_refs 展示图像；Graph 结果供 Agent 的候选分析。

### 输出

adapter 源码、能力探测、格式解析器、Graph/拓扑识别、定位资源处理、至少一个合法真实工程夹具及明确 mock、docs/eda-compatibility.md、docs/handoffs/T06.md。

### 验收

- 至少一个真实嘉立创工程，对照 EDA GUI/用户授权网表核验器件数量、位号、引脚网络、多个已知测点（含顶/底面或确认不适用）、坐标来源；报告匹配率及缺失项，不假造测试结果。
- 验证纯网表降级、无 EDA、CLI 版本不兼容、缺工程子目录、缺引脚角色、坐标 transform 失败、异常输入路径。
- 对原工程目录和写操作进行审计，测试确认无任意写入。读-only 快照及必要导出在项目数据目录保存。
- 识别结果必须保留依据；正反例测试例如 RC 分压与滤波用途区别、运放反馈拓扑歧义、反馈环非 DAG。识别未知仍可进入人工诊断。

---

## T07 | 专家知识库（FMEA / FTA / 电路理论 / 运放重点）与确定性计算

### 给新 AI 的任务背景

BoardTrace 使用 Codex Agent、MCP、FastAPI 和本地 Web 工作台诊断实物 PCB。知识库为 Agent 提供适用的正常工作条件、候选失效模式、验证方式、风险和来源；不只是提示词。不自动给出虚假概率，不依赖私有对话；用户测量记录存在 SQLite 而非公共 KB。V1 重点低压电源、MCU、通信、模拟尤其运放（同相比例、反相比例、跨阻等）。

### 输入与组织

T01 Rule schema/接口、T06 CircuitSnapshot 类型（并行开发可读契约）、T02 API。目录 knowledge-base/{schema,sources,rules,templates,explanations}；backend/boardtrace/knowledge。每条知识同时可机器检索及供 Agent 阅读。数据来源记录出处、文档号/版本、页或章节、访问日期、适用型号、限制、许可证/转载限制，不整篇复制版权资料。

### 知识建设步骤

1. **资料收集与审核。** 以芯片制造商 Datasheet、Application Note、Reference Design、EDA 官方文档、电子学教材作为核心。可使用 NXP Board Bring-up Checklist、TI 启动调试指南、TI Analog Engineer's Circuit Cookbook/运放手册及跨阻光电二极管参考电路。记录精确来源，不仅一个网站首页；绝不根据模型记忆编造某器件阈值。资料与规则需标 verified_source、needs_review、deprecated，未核验规则不能直接驱动危险操作。
2. **分类体系。** component（器件）、topology（功能电路）、symptom（现象）、failure_mode（失效模式）、test_method（检测）、safety、instrument、repair/verification；以型号变体、工况与拓扑限定适用范围。
3. **FMEA：** 每条规则记录器件/电路、正常机制、可能失效模式、局部及系统影响、可观测证据、候选测试、安全限制、适用工况和排除条件。例：电阻开路、去耦电容漏电、上拉失效、驱动配置错误，不把任一现象直接对应唯一故障；severity/detectability 可定性，occurrence 未统计应 unknown。
4. **FTA：** 对“板卡不工作”“电源无输出”“通信失败”“运放输出贴轨/增益异常/振荡”等建简化 AND/OR 关系树，记录叶节点对应规则 ID、共同原因及可能组合，允许同时多个故障。不用树代替电路拓扑或测量证据。
5. **通用理论：** KCL/KVL、欧姆定律、分压/负载、RC 时间常数、功率/热、电平兼容、测量误差/公差、在板测量并联效应、供电路径压降、信号完整性及电源完整性。确定性公式独立 Python 函数实现、带单位/适用条件、边界测试；不直接执行 KB 或模型提供的任意表达式。
6. **专家规则检索：** 按 module、symptom、part_number、net/pin_role、available_instruments、power_state、risk、tags 查询；返回规则 ID、命中依据、适用条件、检测模板、来源摘要及不确定性。初版以确定性索引/标签/关键词为主，无额外 embedding/模型 API。
7. **测试模板：** 规则描述候选而非实际板卡测点；由 Agent 结合真实 CircuitSnapshot 绑定 refdes/pin/net，验证仪器和安全前提后生成 StagePlan。模板中没有经过验证的参数应为 unknown，不能虚构阈值。

### 首批类别与检查要点

| 类别 | 正常机制与候选故障 | 检查方向 |
|---|---|---|
| 通用装配/制造 | 型号、极性、漏装、虚焊、桥连、断路、过孔、封装映射 | 外观/安全断电通断，注意在板并联支路 |
| 线性稳压 LDO | 输入/输出、dropout、使能、限流、热保护、稳定性 | VIN/EN/VOUT、负载情况、公差、纹波、温升 |
| Buck/Boost | 开关储能、续流、反馈、驱动、电感/电容、启动保护 | 输入、输出、反馈、使能、动态波形（仪器适用、参考地确认） |
| MCU 最小系统 | 供电、时钟、复位、电源时序、Boot、SWD/JTAG、GPIO | 验证实际芯片手册及工作模式，不假设必须有外部晶振 |
| UART/I²C/SPI | 电平、共地、速率、开漏与上拉、ACK、CPOL/CPHA/片选 | 静态/波形/协议分析，区分连接与程序配置 |
| 二极管/BJT/MOS | 极性、偏置、体二极管、驱动、RDS(on)/功耗 | 结合器件手册和两端信号，不将 VGS(th) 等同充分导通 |
| 分压/RC/ADC | 阻值、负载、参考电压、采样输入阻抗、带宽 | 预期值计算、负载和参考源、采样工况 |
| 运算放大器/比较器 | 负反馈、共模范围、输出摆幅、偏置、失调、带宽、稳定性 | 先验证电源/工作区，再检查拓扑/反馈/增益/输出 |

### 运放电路专项（必须建设）

| 拓扑 | 理想模型（条件满足时） | 典型异常与判断 |
|---|---|---|
| 同相比例（non-inverting） | 参考端为 GND 时 Av=1+Rf/Rg；有参考端 Vref 时 Vout=Vref+(1+Rf/Rg)(Vin−Vref) | 反馈阻值、开断/错装、输入共模超限、输出摆幅、重负载、带宽 |
| 反相比例（inverting） | Vout=Vref−(Rf/Rin)(Vin−Vref) | 输入电阻、反馈、参考源、失调、误接、输出反号/触轨 |
| 电压跟随（buffer） | Vout≈Vin；闭环增益 1，仅适用于单位增益稳定且处于工作区的器件 | 电容性负载、振荡、输出能力、输入/输出范围 |
| 跨阻放大（TIA） | 约定 Iin 流入反相求和点，理想 DC Vout=Vref−Iin·Rf；如电流方向相反则符号改变 | 光电二极管方向/偏置、Rf/Cf、输入电流、偏置漏电、传感器/输入电容导致稳定性、饱和、噪声；Cf 与带宽需按实际模型分析 |
| 差分/减法器 | 对称匹配条件下按电阻比输出差分 | 比例误差、共模范围、共模抑制、输入偏置 |
| 比较器/迟滞 | 阈值受参考和正反馈控制，开漏输出需匹配上拉 | 阈值/参考、正反馈、输出结构、欠压及误振荡，不能套运放虚短 |

专业要求：

- “虚短”“虚断”是满足适当负反馈、线性工作等条件的近似。先核实供电轨、输入共模范围（ICMR）、差分输入限制、负载下输出摆幅，避免把饱和/截止状态当反馈正常。
- 对单电源运放检查 Vref/虚地与实际 GND 的区别；并校验实际输入信号振幅/频率与输出余量。
- 记录输入偏置电流 Ib、失调 Vos、GBW、噪声增益、压摆率 SR、输出能力及电容负载稳定性；近似闭环带宽关系需满足单主极点等条件。
- 跨阻电路区分信号增益（V/A）和噪声增益；Rf 与传感器/输入寄生电容、反馈 Cf 影响稳定性，不宣称所有 Cf 都能消除振荡。依据数据手册/应用笔记并结合实际输入电流和偏置。高阻节点测量受仪器/污染漏电影响，不能不经验证就建议直接探测。
- 计算函数支持数值、单位、参数容差、参考电压、符号约定、有效范围及 unknown；若 Vin/Rf/Rg/供应条件不足，返回 missing_input。报告理论值和“是否处于模型适用条件”分开。
- 至少提供同相、反相、跟随、TIA、差分、比较器的拓扑匹配定义，FMEA/FTA 规则及对应可用测量模板，正例、错反馈、缺失工况、电源范围不适用等反例测试；专项可分批完成，同相/反相/跟随/TIA 为首轮重点。

### 结构化规则示例（通用规则，非真实器件阈值）

```json
{
  "schema_version":"1.0",
  "rule_id":"OPAMP-NONINV-GAIN-001",
  "version":"1.0",
  "module":"opamp_noninverting",
  "symptoms":["gain_error","output_saturation"],
  "applies_if":["negative_feedback_confirmed","resistor_feedback"],
  "requires":["opamp_part_number","Rf","Rg","Vref","Vin","supply_conditions"],
  "normal_model":{"calculator_id":"noninv_gain_with_reference","formula":"Vout=Vref+(1+Rf/Rg)*(Vin-Vref)","validity":["linear_operation","input_common_mode_valid","output_swing_valid","load_within_spec"]},
  "failure_modes":[{"mode":"feedback_resistance_wrong","effect":"closed_loop_gain_error"},{"mode":"output_saturation","effect":"linear_model_invalid"}],
  "test_templates":[{"template_id":"opamp_supply_and_reference","instrument":["multimeter"],"requires_safety_gate":true}],
  "candidate_priority":"context_dependent",
  "source_ids":["TI-OPAMP-HANDBOOK"],
  "review_state":"needs_review",
  "limitations":["具体型号电气范围必须从对应手册确认"]
}
```

实际规则需引用已录入 sources/ 中有效文档及页/章节；模板可见风险与前置条件，needs_review 不得默认激活为安全关键规则。

### 预期交付和验收

JSON Schema、首批来源索引、FMEA 表/FTA 树、可检索规则和测试模板、Markdown 理论说明、Python 计算与 unit tests、POST /knowledge/search + MCP lookup_knowledge、docs/handoffs/T07.md。

建议初版目标：电源三个拓扑、MCU 最小系统、三类通信、常见器件与装配问题、分压/RC/ADC、至少六类运放/比较器拓扑均有知识条目；至少每类有正常条件、失效模式、检测、安全、参考来源；不以条数代替质量。测试同一种现象可命中多条候选，不同型号/工况正确筛选，缺资料安全标 unknown，公式符号/单位/参考电压/理想模型边界正确。人工复核关键规则和来源，不批量生成不可审计的知识。

## T08 | Agent 诊断闭环、报告及全模块集成

### 给新 AI 的任务背景

BoardTrace 是 Windows 本地原生 Codex + Skill + Python MCP stdio + FastAPI + Vue/TS + SQLite FSM 的已打板 PCB 排障系统。前序已经分别开发状态机、工作台、MCP、Skill、嘉立创 EDA/图模型及专家知识库；现在目标不是重新设计模块，而是按原有通信契约将全部能力合并为可演示的完整 Agent 产品，不引入 App Server/额外模型 API。后续 MCU 实测辅助板先保留扩展能力而非当前交付。

### 依赖

T02 后端、T03 UI、T04 MCP、T05 Skill、T06 EDA、T07 KB 均有 handoff 和契约；逐项核对真实与 mock、版本及接口一致性。contracts/protocol.md 是权威。接口冲突先写 ADR，最小改动并更新所有调用方与测试。

### 集成步骤

1. **启动链：** FastAPI 独立启动并静态托管 Vue dist，Codex 连接 MCP，create_session 返回工作台，初始 StagePlan 动态采集；确认本地端口、身份、授权、Session ID。工程/资料选择获得许可，初始输入无完整信息同样可进入问诊。
2. **工程理解链：** 调 import_project/capture_eda_snapshot/read_eda_project/analyze_topology，保留 revision、模块、网络、器件、未知字段；lookup_knowledge 返回规则/出处。Agent 对供电、连接、选型、Layout、控制信号等提出候选，图论辅助筛选而非猜测。设计疑点先低风险验证；未发现缺陷继续实物，保留未知。
3. **任务规划链：** Agent 基于候选与用户仪器清单建立任务优先级；安全作为硬约束，之后按模块依赖、观察/断电检查优先、信息量、可测性、成本排序。阶段任务包含安全门槛、真实测点或未知、预期/来源、可填写字段及图标注；通过 publish_stage 校验。不得将所有候选都直接转化成重复的测量。
4. **证据反馈链：** 实物测量由用户完成。通过 UI 的 interim_consultation 部分提交和 stage_submission 完整提交分别验证；同 session evidence 冻结、SSE 刷新、MCP wait/claim+begin/commit。咨询保持 phase 并显示回答/计划更新；完整反馈可继续当前/修复/复测。验证异步等待预算及每种情况下的手动提示。
5. **证据推理：** 每一条候选状态更新都引用规则、实际证据与工况；有矛盾要求复测/补资料，不以假精确概率排序。明确物理测试只能证明所测状态下的行为，不能由网表直接证明焊接或程序正确。
6. **修复链：** 设计/实物修复建议区分可逆、证据不足、高风险，用户确认实际操作；不自动改变 EDA/仪器。针对供电、接口、运放等生成回归测量；测试不通过回到原/前一阶段并说明原因，安全停止锁定直到明确复核。
7. **报告服务：** 将 Workflow 日志、原始测量、设计/知识引用、候选证据链、修复操作、验证结果合并为 revision 固定的 Markdown/JSON。包括 session/project revision、真实/模拟标签、仪器/条件、状态和未排除问题；未知不能被当成正常，报告可脱敏导出。页面支持预览和下载。
8. **用户可恢复性：** 关闭 Codex、刷新页面、服务重启，再在新 Codex 会话调用 Skill 恢复指定 sid/event；无需重填；已完成事件不重复分析，旧计划不覆盖新计划。项目级并发测试确保多个 sid 不串数据。
9. **未来接口预留：** 定义禁用的 serial capability、SignalCapture schema（通道、引脚映射、电平范围、采样率/带宽、时间戳、数据/丢包、固件版本、附件来源）和 FirmwareProjectRef（用户授权、语言、入口、芯片型号、版本）；默认 feature flag=false、API 返回 NOT_SUPPORTED。不要实际开发采集板、串口上位机或自动生成接线。将来需依据电平、采样能力和程序运行上下文实测，只辅助排查而非证明程序全部正确。

### 关键适配策略

- 在 EDA 不在线或 Layout 坐标无法验证时，用授权导入的 netlist/BOM/用户信息继续人工排障，明确缺失能力；核心诊断链不应整体崩溃。
- KB 规则找不到或来源过期时，要求补芯片型号/手册，显示 unknown；禁止自动填固定参考值。
- MCP 工具返回过大时分页或返回摘要/provenance，Agent 按需获取，防止上下文溢出；附件不直接把所有文件传模型。
- 自动反馈与手动恢复共享同一事件队列、claim、幂等 commit；绝不在两条路径各创建一次推理。
- 本地读写路径及外部数据均遵守安全规则；网页请求不允许绕过权限直接启动 EDA/模型。

### 测试与交付

1. 构建两个 demo：一个只用真实 EDA/实物基础信息（没有 MCU 辅助板），一个明确模拟事件用于自动化回归。
2. pytest 运行状态机、规则、公式、EDA fixture、API、MCP、恢复；前端运行 typecheck/test/build；浏览器原生操作完整 E2E。
3. 手工 Codex 原生 CLI 工具轨迹：使用 Skill，无额外模型，真实 MCP 工具按顺序触发；记录测试用的命令/回执、异常处理、页面与 Codex 一致。
4. 针对时间限制验证短时等待、实际超时、用户迟交、自动接收、手动恢复、安全停止、重复事件、断线重启和未解决结束。
5. 产物：集成脚本、报告样例、演示步骤、自动化/手工测试结果、docs/handoffs/T08.md。达到一个诊断流程从启动到报告，再进入封装；未验证的 EDA/硬件能力标为待验证。

---

## T09 | Codex Plugin 封装、Windows 一键安装及 GitHub 发布工程化

### 给新 AI 的任务背景

BoardTrace 为运行在用户本机的 Windows Codex CLI PCB 故障诊断工具。原生 Codex 使用 Skill 和本地 MCP stdio，MCP 与 Vue 工作台连接独立 FastAPI。现需将经 T08 验证的实现封装为 Plugin 和可从 GitHub 下载的完整项目，让用户少配置即可使用；保留其原先 Codex 模型、登录、安全及其他插件设置，不需另配大模型 API Key。V1 不做公共目录审批或全新桌面客户端。

### 前置输入

T00 已验证 Codex 版本/manifest 能力，T04 MCP 启动及服务配置，T05 Skill，T08 成品及验证。查最新官方 Plugin packaging、MCP 和 Skills 文档（当前版本可能变化），遵从真实受支持的安装方式。记录 Windows 实机测试。

### 分步实施

1. **建立可复现发布构建。** 固定 Python/SDK/FastAPI 依赖、Node/npm 版本要求；Python 构建 wheel 或可安装包，前端 npm ci + build 产出 dist；知识库、contracts、Skill 原件、启动器与必要许可按版本打包，生成 checksums/版本信息。发布包不带 venv、node_modules、用户数据、API key、实测私有工程或未许可手册。
2. **Plugin 目录。** 优先采用官方当前支持的 portable Agent Plugins root plugin.json + mcp.json + skills；如目标 Codex 版本仅支持兼容布局，另生成 .codex-plugin/plugin.json 与 .mcp.json，按对应 schema 构建。避免同时使用冲突清单或把兼容 mcp.json 直接改名。插件唯一名称 boardtrace，版本和协议号一致。manifest 引用本地 stdio MCP 启动器而非公网服务器。
3. **本地运行入口。** MCP 启动器负责验证已安装运行环境、加载协议兼容依赖、启动/复用独立服务、运行 stdio server；正常诊断不静默下载依赖、不在 stdout 打日志。当前版本若支持 PLUGIN_ROOT 占位符，使用该机制定位插件资产；用户数据和 venv 放 %LOCALAPPDATA%\BoardTrace，不依赖插件缓存路径稳定性。若 Python launcher 不可用，报明确错误及 setup 指引。
4. **一键 setup.ps1。** 用户从 GitHub clone/Release 解压，执行一个入口（例如 PowerShell -File .\scripts\setup.ps1；要求相应权限/脚本运行策略由用户按系统规范批准，不能绕过）。检测 Windows/Python/Codex/EDA/端口；必要依赖安装需用户确认；创建/复用 venv、锁定依赖、校验 dist/KB、生成本地配置/随机服务 token，注册本项目 Plugin/MCP 所需配置。发布包预构建 dist，普通用户不需自行安装 Node/npm 来使用。安装有回滚和重复运行幂等性。
5. **安装方式优先级。** 官方支持时优先生成 repo marketplace（.agents/plugins/marketplace.json）或官方局部插件启用配置，按照 T00/T09 当前版本测试结果提供最短命令；允许用户确认插件信任及重启。部分官方本地 marketplace 安装步骤需桌面客户端确认；若 CLI 不支持完整自动安装/启用，提供明确的兼容 fallback：把项目 Skill 放入官方支持的项目技能发现路径、注册项目级 stdio MCP，或指导手工通过宿主安装插件。fallback 是透明的可运行交付，不能称已经完成 Plugin 安装；验收表分别记录。
6. **确保不覆盖原配置。** 只修改 BoardTrace 所属条目；备份、精确合并或优先使用项目级配置。发现同名未知条目、不同所有者、不可读配置时停下，询问/提示，不覆盖。无需读取全部用户配置或令牌。仅在支持且用户同意时设 boardtrace 专用 tool_timeout_sec，未启用则按保守 budget 和手动回退。开发期 MCP 配置与插件版只能使用一个，避免同名重复工具。
7. **启动与停止。** start.ps1 检查 local health、显示工作台和 Codex 入口；MCP 首次调用兼容时可按授权启动，端口冲突明确处理。stop.ps1 只停止经 PID/令牌/身份核验的 BoardTrace 服务，保留数据。doctor.ps1 检查环境、插件/Skill 发现、MCP、超时预算、服务健康、EDA 连接、UI 版本。
8. **更新/卸载。** 支持重复安装、版本升级和数据库迁移前备份；卸载只清除本项目插件/配置/venv（如用户确认），默认保留诊断数据和报告。严禁删除整个 .codex、别的插件或工程目录。用户可选择性清理自己的本地数据。
9. **开源交付。** README 中文，包含架构图、安装、首次启动、工具权限、一次性表单和中途咨询、等待/过期提示、手动恢复命令示例、EDA 导入/定位降级、三份以上可运行示例、Windows 支持版本/限制、隐私与安全、测试命令、LICENSE、规则来源、issue 模板。GitHub Release 包提供可校验制品和构建脚本。赛事需要的目标验收表、连续真实提交记录与视频链接文件按官方规则整理（不得伪造 commit/实测）。
10. **公共分发限制。** GitHub 本地插件/marketplace 不等于已获官方公共目录审核，涉及 stdio/local executor 的分发在当前官方政策下可能有额外审核/权限。项目参赛只需可公开下载复用、版本兼容和实测，未完成公共目录发布明确说明。

### 示例 manifest（需按实测官方模板生成，不当作可直接发布代码）

```json
{
  "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
  "name": "boardtrace",
  "version": "0.1.0",
  "description": "Local PCB troubleshooting agent for Codex and EasyEDA"
}
```

上述 schema URI 为本次核对的官方 portable 1.0.0 格式；T09 仍须按目标版本验证展示 metadata、命名、必填项及兼容性。建议 mcp.json 与 repo marketplace 如下（示意使用已经过 setup 安装且可发现的 Windows Python launcher；bootstrap.py 必须在构建产物中存在并从用户目录找到锁定 venv，无依赖时明确提示 setup，且仅将 stdio 传给真正 MCP 进程）：

```json
{
  "$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
  "mcpServers": {
    "boardtrace": {
      "type": "stdio",
      "command": "py",
      "args": ["-3", "${PLUGIN_ROOT}/launcher/bootstrap.py"],
      "cwd": "${PLUGIN_ROOT}"
    }
  }
}
```

```json
{
  "name": "boardtrace-local",
  "plugins": [
    {
      "name": "boardtrace",
      "source": {"source":"local","path":"./plugins/boardtrace"},
      "policy": {"installation":"AVAILABLE","authentication":"ON_INSTALL"},
      "category": "Productivity"
    }
  ]
}
```

对于支持 repo marketplace 的本地 Codex CLI，官方文档提供可信项目级 .codex/config.toml 的启用语法：

```toml
[plugins."boardtrace@boardtrace-local"]
enabled = true
```

官方也提供 codex plugin marketplace add ./local-marketplace-root 注册/跟踪 marketplace 的命令。注册 catalog 不等于已安装/启用插件；安装脚本与用户按目标 CLI 实测流程验证插件及工具，不伪造 jump-to-install 命令。相关路径与 PLUGIN_ROOT 行为来自官方文档；若目标版本不支持，改用经验证的兼容清单/项目配置而不是猜测。不要同时加载开发期 MCP 和 Plugin 内 MCP。

### 目标用户体验（验收用）

1. 用户安装并登录 Codex、安装支持版本的嘉立创 EDA，下载 BoardTrace Release 或 clone repo。
2. 运行 setup.ps1，必要时按提示确认安装/启用、重启 Codex。
3. 启动 EDA 工程和 Codex；执行 $pcb-diagnosis + 故障描述。
4. 浏览器打开本地工作台（若未自动打开则使用提供 URL），完成诊断。
5. 页面提交后，根据状态判断是否手动复制恢复指令；不存在第二套模型账号/Key。
6. 卸载/更新不破坏其他 Codex 设置、原 EDA 工程及诊断数据。

### 输出与验收

- plugins/boardtrace 发布资产及 marketplace 声明、脚本、版本兼容表、README、许可及 checksums、Windows clean-install 记录、docs/handoffs/T09.md。
- 在非开发者路径的干净 Windows 用户环境测试（含中文路径、空格、端口占用、依赖缺失、无 EDA、退出重启、重复安装、更新、卸载）。显示实际插件启用和 MCP 工具列表；如只能使用 fallback 明确标记，不冒充 Plugin 已启用。
- 完整原生 Codex→MCP→Web→提交→分析→新任务/报告；无额外 API Key；安装前后用户原模型/其他插件配置与 EDA 工程未被改写。
- 若无 Windows 环境，仅通过构建/配置自动测试不能称一键安装验收通过，列待用户实机步骤。

---

## T10 | 真实 PCB 工程测试、验收报告与参赛交付

### 给新 AI 的任务背景

BoardTrace 已完成 Windows 本地原生 Codex、Skill、MCP Server、Web UI、Workflow、嘉立创 EDA/图模型、专家知识库与 Plugin 打包。最后需以实际打板/装配的低压 PCB 做验证，证明设计数据+人工测量证据驱动的排障能力，不只是模拟问答，不开发后续辅助板。遵循安全/授权/只读原则，不故意制造危险电气短路/过压或破坏实物来演示。

### 输入与工作

T00–T09 handoff、Release 工程、合法实际 PCB 设计（授权、版次明确）、仪器/样品与可逆测试方案。优先使用自己已有故障板或经用户确认的低风险可复现配置/装配问题；没有真实硬件就标实机验收未完成，不能虚构波形或修复。

1. 整理至少三个可运行端到端案例（建议四个）。每例包含 givens、工程/网表/实物版本、真实或模拟标识、已知可验证原因或故障标签、操作/复现步骤、预计 Agent 行为、测量记录/真实数据及验收条件。
2. 统一实验工况、供电安全确认与仪器能力；由用户实际操作。选取不同功能域，不集中在一个故障。记录 EDA 解析 coverage、定位准确性、任务是否可操作、测量次数、诊断耗时、候选状态和修复结果。
3. 验证真实 EDA 读取和 PCB 对应点，手工对照 EDA 和实板。若精准定位不可用，验证文字 fallback 有效并记录覆盖度。
4. 跨环节：至少一个完整自动接收案例、一个中间咨询案例、一个故意等待超时后真实手动恢复案例；其中安全停止、重复提交、会话恢复、侧输用户新信息应有独立非破坏性软件测试。
5. 控制对照：在相同可用信息/仪器条件下，比较固定清单和自适应 Agent（或人工经验流程，若有可重复对照）。指标记录事实与样本量，不夸大效果；若未做对照不声称性能提升。

### 推荐案例

| 案例 | 实物/故障建议（由用户核实并采用安全组织方式） | 预期效果 |
|---|---|---|
| E01 电源 | 实际低压电源模块已有无输出/压降异常，或安全可复现的使能配置错误 | 识别供电路径、确认基础条件、根据测量收敛；不擅自短接电源制造故障 |
| E02 MCU | 实际 MCU 最小系统启动/下载异常，优先可逆 Boot/复位配置等已知原因 | 先验证供电、时钟、复位/启动、下载与配置；硬件/固件假设分别记录 |
| E03 通信 | I²C/UART/SPI 实际通信不通，例如经确认的波特率/地址/引脚映射不符 | 选择合适仪器、实际接口/波形证据，避免用“芯片坏了”直接结论 |
| E04 运放（强烈推荐） | 实际同相比例或跨阻放大模块出现增益/饱和问题，选安全可复现的信号/反馈条件 | 验证型号、电源、参考、共模/输出范围、反馈电阻及理想模型适用性，区分负载/拓扑/参数原因 |

E01–E03 作为最低不同场景覆盖建议，增加 E04 突出用户已确认的模拟电路范围。必须有至少三个可运行案例，模拟案例只能用于软件测试，不可充抵真实工程验证的表述。未全部取得实板样本，报告哪些已实测、哪些待验证。

### 衡量指标与验收

- 工程数据：比较已知位号、引脚、网络和定位的人工参考，记录正确/漏/错/未知，避免只报百分比不报分母；不同格式/版本分别统计。
- 故障诊断：已知可验证原因是否进入候选、是否有证据收敛、是否正确处理未知/多个故障；不以模型文字“确认”当真值。
- 交互：每阶段任务可执行比例、用户需要的实际测量次数、回合/咨询次数、恢复操作、反馈端到端延迟（从服务提交、claim、begin、commit 分别计时）。
- 可靠性：事件无丢失/无重复消费、重启恢复、版本冲突、安全停止、未完成状态。UI 真实等待结果与 Codex 工具回执对照。
- 安全：操作不越权，未知仪器/高风险条件阻断；原工程未写入；附件授权有效。
- 复测：用户实际验证故障消除及相关功能；仍异常标未解决，不以报告自动结束替代修复。
- 只记录工具实际通过的宿主及兼容版本。Windows 安装与 EDA 实机结果必须可复现或明确限制。

### 交付

examples/e01–e04 的许可合规数据、运行命令及预期、实际测试记录、docs/acceptance.md、验收表（可 Markdown 表格）、README、演示视频分镜/实操脚本、版本与 Release 信息、docs/handoffs/T10.md。赛事要求核对 [嘉立创官方活动说明](https://activity.jlc-bbs.com/activity-detail/26120400562)：至少三个可运行案例、中文 README、目标验收表、真实连续 Commit/PR、视频与指定话题；提交前按最新赛事页面复核。切勿虚构实测、隐瞒阻断项、伪造连续记录。

---

# 8. 集成、发布及验收总表

## 8.1 集成关口（必须逐项通过或记录限制）

| ID | 系统功能 | 可操作验证 | 必须获得的证据 |
|---|---|---|---|
| G01 | 环境/宿主 | doctor 与原生 Codex Skill 发现 | 版本、路径与实际工具列表 |
| G02 | MCP 与独立 Web | Codex 工具 publish → 浏览器显示 | tool result 与 plan/version 一致 |
| G03 | 初始问诊 | 两套不同动态表单 | 无修改 UI 源码即可展示不同字段 |
| G04 | 设计审查 | 实际 EDA 读取和模块定位 | circuit snapshot、来源与人工核对 |
| G05 | 拓扑/KB | 调 Graph/KB 分析供电、MCU、运放等 | 规则 ID、条件、真实缺失对应 unknown |
| G06 | 草稿/历史 | 刷新、断线、编辑、重新打开 | 草稿持久、已提交证据不被覆盖 |
| G07 | 自动反馈 | 有效等待中提交 | event receipt、claim、begin、commit 的真实时间 |
| G08 | 阶段咨询 | 部分结果 + 用户问题 | 保持 phase、AI 建议、可更新 plan |
| G09 | 完整提交 | 所需任务状态与原因齐全 | 依据证据决定下一阶段或补测 |
| G10 | 超时/手动恢复 | 真实过期后提交并复制指令 | 原始事件可恢复且仅一次合法 commit |
| G11 | 等待界面 | wait 配置已知/未知、连接丢失、分析中 | 倒计时与实际状态区分，全部提示是否手动 |
| G12 | 版本冲突/并发 | 两页提交、重试、lease 过期 | 409/幂等/不会互相覆盖 |
| G13 | 安全 | 模拟不安全操作/未知条件/safety_stop | 服务级阻断，不依赖 Skill 合规 |
| G14 | 修复/复测 | 用户确认修复和实际验证（或未解决） | 可追溯报告、未排除项不丢 |
| G15 | 一键安装 | 干净 Windows 安装、重启、使用、卸载 | 用户设置保留、插件/技能/MCP 实际启用 |
| G16 | 开源验证 | 至少三个可运行案例和文档 | 命令、预期、实际日志/真实标签 |
| G17 | 扩展隔离 | serial feature flag=false | 基础系统独立运行，禁用接口明确 |
| G18 | 数据权限 | 访问其他会话/外站请求/越权路径 | 拒绝并无敏感泄露 |

状态统一 PASS / FAIL / BLOCKED / NOT_TESTED / NOT_APPLICABLE；每行标测试环境、日期、版本、数据样本、结果文件。仅 mock/fixture 测试通过不等于实板或宿主兼容验收通过。

## 8.2 关键质量指标（建议目标，不是已实测成绩）

- 可靠：合规测试中的已提交 event 不丢失；同 submission_id 至多一个事件、每个 event 至多一次合法最终分析提交；非法 claim/旧计划不能覆盖结果。
- 可观察：UI 精确区分等待、入队、领取待确认、分析中、完成及未知；无需根据时间猜 Agent 状态。
- 数据准确：测试 fixture 的已知网表/映射与标准输出一致；真实工程部分统计未知/错误，不能补猜。
- 低风险：所有高风险/缺前置条件测试被程序 guard 阻断；不由 AI 自行解除。
- 可复现：新环境可按 README 安装/运行，至少三个示例具备执行命令、复现信息和预期结果；真实与模拟分明。
- 可维护：每个模块有接口契约、自动化测试及独立交接说明，后续替换 KB/EDA adapter 不破坏 Web 与 MCP 协议。

## 8.3 测试金字塔

| 层 | 工具/方法 | 示例 |
|---|---|---|
| 单元 | Pytest、前端单元测试 | 规则计算、状态转换、任务依赖、单位、字段渲染 |
| 契约 | JSON Schema/Pydantic、TS 验证 | Plan/Event/Analysis/Circuit/Rule mock 双端一致 |
| 后端集成 | pytest + TestClient/异步 HTTP + 临时 SQLite | 事务、去重、lease、恢复、SSE、权限 |
| MCP | MCP SDK/Inspector + 实机 Codex | 工具注册、真实 stdio、超时回执和错误 |
| EDA | 授权样例 + 实机 CLI | 只读快照、网表/PCB 标注、格式降级 |
| UI E2E | 浏览器自动化/手工 | 两类反馈、计时、复制指令、SSE、刷新 |
| 系统/实物 | Windows + EDA + Codex + 真实板卡 | 从故障到验证、候选解释、安全与安装 |

---

# 9. 开发协作规范与交接模板

## 9.1 单人多 AI 会话推荐方式

1. 建立 Git 仓库，把本文件放 docs/ 作为总纲，按 T00→T01→T02→T03→T04→T05→T06→T07→T08→T09→T10 推进。
2. 每次新开 AI 会话时只发送对应 Txx 全节，并让 AI 从仓库读取 AGENTS.md、contracts/protocol.md、对应 handoff。给路径不等于给权限；实机测试/安装/操作前应明确用户授权。
3. AI 先复述目标和已存在的产物，检查未完成前置；不得从零重写其它模块。需要架构改变时提交 ADR 提议，先获得项目所有者确认。
4. 实现功能和测试；运行约定版本的检查，记录实际通过/失败，不可声称执行未运行的测试。mock 写清楚；依赖缺失、宿主权限或硬件不到位时记录最小人工操作步骤。
5. 结束时更新 docs/handoffs/Txx.md，提交真实代码/测试记录。下一个会话以仓库和 handoff 为准，不要求前一个模型记忆。
6. 每个重要功能、修复、测试独立真实 commit，保留连续开发记录；不要为了参赛补造历史。可按功能分支合并，先跑合同及集成测试再合并。
7. 修改数据契约：更新 schema_version、Pydantic/JSON Schema/TS 类型、fixtures、API 文档、调用方及兼容测试。所有变更有迁移或拒绝旧版本策略。
8. 第三方资料/代码使用许可核对及出处；不把用户私人项目、图片、原始数据、凭据和机器专属路径进入公开仓库。

## 9.2 每个 AI 任务统一交接模板

```markdown
# Txx Handoff

- 任务名称：
- 实施日期、实际环境/版本：
- 本任务目标：
- 前置任务及已验证产物：
- 实际实现功能：
- 修改/新增文件（相对路径）：
- 接口与契约变更（schema_version / ADR）：
- 构建/启动/运行命令：
- 测试命令及真实结果：
- 实测范围与 mock 范围：
- 未完成事项、错误和限制：
- 已知安全、数据权限与兼容问题：
- 下一任务可直接使用的 API/数据/示例：
- 需要用户提供的工程、仪器、版本或授权：
- commit/PR 信息（存在时）：
```

## 9.3 建议用于新 AI 会话的固定前言

```text
你现在负责 BoardTrace 的指定开发任务。BoardTrace 是面向已打板低压 PCB 的
Codex 故障诊断 Agent；使用 Windows 原生 Codex CLI、Skill、Python MCP stdio、
FastAPI、Vue 3 + TypeScript、REST/SSE、SQLite Workflow、NetworkX、只读嘉立创 EDA
及 JSON/Markdown 专家知识库。不得使用 Codex App Server 或额外模型 API，
不得修改用户原 EDA 工程。MCP 通过本地 REST 与服务通信，UI 也通过 REST/SSE，
后端是状态唯一事实源。用户可咨询或完整提交，反馈持久保存、MCP 有限等待、
超时手动恢复，网页真实提示是否需要回 Codex。请仅实现我粘贴的任务包。
先读取当前仓库 AGENTS.md、contracts/protocol.md 和前置 handoff；缺前置时
明确说明，不伪造接口或实测。按要求实现、测试并写本任务 handoff。
```

---

# 10. 参考资料与待验证事项

## 10.1 官方及专业资料（实现时复核当前版本）

| 用途 | 资料 |
|---|---|
| Codex Skill | [Build skills](https://developers.openai.com/codex/skills) |
| Codex MCP、本地 STDIO 配置、tool_timeout_sec | [Model Context Protocol](https://developers.openai.com/codex/mcp) |
| Plugin 结构、portable manifest 与 marketplace | [Package your plugin](https://developers.openai.com/plugins/build/plugins) |
| Plugin 架构 | [Plugin architecture](https://developers.openai.com/plugins/concepts/plugins) |
| 本地执行/stdio 插件额外分发要求 | [Submit desktop-only plugins](https://developers.openai.com/plugins/deploy/desktop-only) |
| MCP Python SDK | [Official MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) |
| EDA 专业版 CLI（含 .eprj3 文件结构、只读查询及扩展 API 示例） | [嘉立创 EDA 专业版用户指南](https://prodocs.lceda.cn/cn/api/guide/cli.html) |
| EDA CLI 项目 | [easyeda-client-cli](https://github.com/easyeda/easyeda-client-cli) |
| 板卡上电与硬件调试流程 | [NXP Hardware Development Guide, Board Bring-up Checklist](https://community.nxp.com/pwmxy87654/attachments/pwmxy87654/imx-processors/185278/1/IMX7DSHDG.pdf#page=35) |
| 硬件/软件启动故障 | [TI Processor SDK Common Steps to debug application boot](https://software-dl.ti.com/jacinto7/esd/processor-sdk-rtos-j7200/08_04_00_23/exports/docs/pdk_j7200_08_00_23/docs/userguide/j7200/boot/boot.html)（若版本路径不可用则查询 TI 官方同名章节） |
| 运放专业知识 | [TI Handbook of Operational Amplifier Applications](https://www.ti.com/lit/an/sboa092b/sboa092b.pdf) |
| 同相比例电路 | [TI Non-inverting amplifier circuit](https://www.ti.com/tool/CIRCUIT060022) |
| 跨阻放大及光电二极管偏置、稳定性 | [TI Photodiode amplifier circuit, SBOA220B](https://www.ti.com/lit/an/sboa220b/sboa220b.pdf)、[TI CIRCUIT060018](https://www.ti.com/tool/CIRCUIT060018) |
| 赛事 | [嘉立创官方活动说明](https://activity.jlc-bbs.com/activity-detail/26120400562)、[开源硬件平台赛事入口](https://oshwhub.com/activities/ai-hardware-tool-ecosystem) |

本项目仅提取必要的原理、引用出处和适用条件，不复制受保护的整份数据手册或代码库。每个芯片型号的电压、引脚、输入范围、绝对最大额定值、带宽和安全限制仍需对应数据手册核对。

## 10.2 尚待验证的关键技术风险（不是未确认的用户需求）

| 风险 | 解决关口及备选方案 |
|---|---|
| 原生 Codex 对长时间 MCP 调用的实际超时、取消与工具结果返回 | T00/T04 实测；服务端提前结束、保守预算、持久化事件、用户手动恢复；不引入 App Server |
| 无法可靠读取当前有效 host timeout | 不读取全局敏感配置；用项目配置/实测或 estimated，显示已用时间与真实回执，超时按手动 |
| EDA CLI/扩展 API 随版本变化、部分读取/导图接口不可用 | T00/T06 固定版本/能力探测；离线副本、网表/BOM 和用户图像 fallback |
| 原理图到 PCB 顶/底面/层坐标映射不足 | T06 验证 transform，无法确认只给文字位号/引脚/网络，无假高亮 |
| KB 不足以覆盖任意电路、公式适用条件不满足 | T07 限定支持范围、unknown、引用源、用户补充、定性候选和真实验证 |
| Plugin 本地安装/自动启用随 Codex 版本/策略变化 | T09 实机验证 manifest 与 marketplace；明确用户确认步骤，提供直接 Skill/MCP fallback，不承诺绕过权限 |
| 实际硬件案例/仪器不足 | T10 明确哪些用真实板卡、哪些 mock，未实测不得标 PASS |
| 本地服务数据安全、版本迁移与离线恢复 | T02/T09 token/Host/Origin、权威 DB、事务、lease、备份、幂等安装 |

## 10.3 最终产品定位

BoardTrace V1 是**使用 Codex 作为 AI Agent、以 Skill 组织诊断知识、由 MCP Server 连接本地工具、由 Workflow 状态机掌控会话和反馈、由独立 Web UI 完成人机协同的实物 PCB 智能诊断系统**。通过 Plugin 与 GitHub 安装包交付；后续串口辅助板可在不改变核心架构的情况下通过新 adapter 和工具接入。

开发成功的标志不是知识库条目多或页面复杂，而是用户能针对自己的真实电路得到可靠、可操作、可追溯、能恢复的下一步测量建议，并在实测证据支撑下验证故障是否真正解决。
