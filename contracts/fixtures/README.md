# T01 契约样例

所有设计、测量、资料和图片引用均为合成的 `mock`。这些 UUID、板卡代号和数值仅用于软件校验。

- `valid/plan-intake.json`、`plan-power.json`、`plan-opamp.json`、`plan-verify.json` 分别提供初始问诊、电源、运放和复测计划，可直接作为前端提供的 StagePlan 响应。
- `valid/feedback-workflow.json` 覆盖全部六种事件、零和负值、未知/不可测结果、领取、开始回执、超时、恢复说明、冲突、通知和分析提交。
- `valid/design-knowledge.json` 包含模拟网表、未知坐标、含反馈环的功能依赖、资源元数据和资料引用。
- `cases.json` 由 Python 和 TS 共享。每项按 file/path 取出 JSON 对象，再按 set 或 remove 精确修改指定字段。未含修改的用例直接读取对应 fixture。binding 条目另外对合法结构执行计划和反馈的配对校验。
