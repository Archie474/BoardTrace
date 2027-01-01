# BoardTrace 专家知识库

这套数据服务于低压板卡设计审阅和诊断候选检索。知识库随应用在本地加载。会话测量、物理授权和实际任务由 BoardTrace 服务记录。

| 数据 | 用途 |
| --- | --- |
| [来源索引](sources/index.json) | 文档号、版次、章节、访问日期、适用范围及转载限制。公开材料以链接和自行撰写的技术摘要呈现。 |
| [规则与 FMEA](rules/fmea.json) | 正常机制、适用条件、所需资料、局部和系统影响、可观测证据、排除条件和定性分级。缺少失效率统计时，`occurrence` 为 `unknown`。 |
| [FTA](rules/fta.json) | 板卡不工作、电源无输出、通信失败、运放贴轨、增益异常及模拟振荡。AND 子项需同时成立，OR 子项允许多个原因。判断依赖实际拓扑与证据。 |
| [检测模板](templates/tests.json) | 目的、预期证据、仪器、供电状态和安全前置。Agent 根据当前快照核实位号、引脚和网络。 |
| [数据 Schema](schema/catalog.json) | 由 Pydantic 导出。按文件查阅 [来源](schema/sources.json)、[FMEA](schema/fmea.json)、[模板](schema/templates.json)和 [FTA](schema/fta.json)。 |

## 检索与计算

`lookup_knowledge` 接受关键词、模块、标签、仪器和风险上限。`lookup_knowledge_context` 可进一步传明确型号、已确认的引脚角色和网络、供电状态、工况及模拟拓扑。查询支持中英文术语与精确标签，结果附命中项、适用限制、仍需核对的资料和模板状态。申请查阅的模拟或真实来源由 `data_mode` 决定。

真实结果中的 `needs_review` 仅用于待查线索，关联模板不会作为可用规则返回。过时条目通过 `deprecated` 停止进入检索。模板的 `context_matches` 表示提交的仪器及工况满足检索条件，实际测量另由会话门控、测点与手册条件决定。

`calculate_circuit` 用固定公式计算理想值，另列模型适用性。可用模型、参数、量纲、容差和运放工况见 [理论及计算说明](explanations/circuit-models.md)。端点和使用顺序见 [HTTP 与 MCP 接口](../docs/api.md#知识检索与计算)。

## 维护

修订规则时同时核对来源段落、型号、适用条件、失效与检测条目、风险及测试覆盖。录入新来源时使用可定位的出版物链接，区分典型值、保证值、推荐工作条件和绝对最大额定值。特定型号的数值按同版次数据手册及实际工况验证。

更新后运行 `.venv/Scripts/python.exe scripts/export_contracts.py --check` 和 `.venv/Scripts/python.exe -m unittest discover -s tests/unit -v`。加载器检查规则与来源、模板、计算器和 FTA 叶节点的引用，故障树有环或孤立节点会校验失败。门结构参考 [NASA Fault Tree Handbook with Aerospace Applications](https://s3vi.ndc.nasa.gov/ssri-kb/static/resources/Fault%20Tree%20Handbook_NASA.pdf)。
