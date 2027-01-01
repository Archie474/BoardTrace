# 可复用提示词

在原生 CLI 中选择 `$pcb-diagnosis`。把尖括号内容换成本次会话的信息。所有示例的板卡描述都是合成输入，带 `mock` 的场景只用于软件验证。

## 新问诊

> $pcb-diagnosis 帮我建立一个 mock 诊断会话。样板预期插电后指示灯亮，目前偶尔不亮。我没有仪器，也不知道实板版次。先生成初始问诊，我想在网页补充工况。

为此类问诊生成 `StagePlan` 时，可参考下面的最小结构。用实际会话 ID、当前模式和工程 revision，另生成 stage 与 task ID。根据已知信息调整问题，保留允许用户表达未知的选项。

```json
{
  "schema_version": "1.0",
  "session_id": "00000000-0000-4000-8000-000000000001",
  "stage_id": "00000000-0000-4000-8000-000000000002",
  "plan_version": 1,
  "project_revision": null,
  "phase": "INTAKE",
  "title": "初始问诊",
  "summary": "补充症状发生条件",
  "data_mode": "mock",
  "candidates": [],
  "tasks": [
    {
      "task_id": "00000000-0000-4000-8000-000000000003",
      "title": "描述出现异常时的工况",
      "kind": "questionnaire",
      "status": "READY",
      "required": true,
      "candidate_ids": [],
      "depends_on": [],
      "instrument": [],
      "capability_status": "available",
      "power_state": "NOT_APPLICABLE",
      "risk_level": "LOW",
      "safety_prerequisites": [],
      "test_point": null,
      "conditions": [],
      "instructions": ["记录已经观察到的工况，无法确定时填写未知。"],
      "expected": {"type": "unknown", "description": "待补充实板资料", "source_ids": []},
      "input_fields": [{"field_id": "conditions", "label": "出现异常时的工况", "type": "textarea", "required": true}],
      "visual_refs": []
    }
  ],
  "submit_policy": {"allow_interim": true, "require_resolved_required_tasks": true}
}
```

## 只读设计与未知定位

> $pcb-diagnosis 会话 `<session_id>` 的实板版次已确认是 `<revision>`，可以只读 `<authorization_id>` 对应的工程副本。先核对使能路径和测试点映射。缺少封装证据或适配器不可用时，请标出待核实资料，我暂不做上电测量。

## 阶段咨询和等待

> $pcb-diagnosis 我准备在 `<session_id>` 的当前网页提交一个阶段咨询，先等这一次。我会在网页填写问题和已有观察。

> $pcb-diagnosis 给 `<session_id>` 短暂等一次反馈。我还没测完，如到期请告诉我怎样接着提交。

## 迟交、重复与安全停止

> $pcb-diagnosis 恢复同一个会话 `<session_id>` 的事件 `<event_id>`。这是网页回执中的完整反馈，观察到的异常尚未复核。请依据原事件记录和当前状态处理。

> $pcb-diagnosis `<session_id>` 的网页上显示安全停止。我还没提交复核，请告诉我现在有什么已保存、该怎样处理。
