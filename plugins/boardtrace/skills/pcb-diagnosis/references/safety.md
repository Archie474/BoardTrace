# 安全规范

此流程面向已装配、可确认安全条件的低压 PCB。市电、高压、高能量、未知供电或残余能量状态由有资质人员评估。用户控制供电、连接、拆装、焊接和修复，Agent 提供证据核查与阶段建议。

| 条件 | 计划处理 |
| --- | --- |
| 未知供电、风险、定位、参考点、仪器或额定值 | 对相关物理任务使用 `BLOCKED`，说明缺项。继续安全问诊与资料核对。 |
| 断电测量 | 用户必须核实已断开电源，且储能已由安全流程处理，前置填 `DISCONNECTED` 和 `STORED_ENERGY_SAFE`。电阻和通断测量只在满足断电前置后考虑。 |
| 上电测量 | 仅在板卡限值、已设限流、参考地、仪器额定值和用户安全确认均可核实后考虑。前置填 `BOARD_LIMITS_CONFIRMED`、`CURRENT_LIMIT_SET`、`REFERENCE_GROUND_CONFIRMED`、`INSTRUMENT_RATED`、`USER_CONFIRMED_SAFE`，绑定已核实的测点及有来源的预期。 |
| 冒烟、异味、异常发热或用户报告不安全 | 停止物理任务。在用户能安全操作的前提下停用设备、远离风险，并在工作台登记安全停止。需要时由合格人员处置。 |

电阻和通断的电源与储能前置见仪表厂商操作说明。具体仪表的档位、额定值与接法以对应型号手册为准。[Fluke 15B/17B 用户手册](https://assets.fluke.com/manuals/15b17b__umeng0300.pdf#page=11)

收到 `safety_stop`、`SAFETY_STOPPED` 或 `SAFETY_BLOCKED` 后保留记录，停止等待、普通领取、分析提交和危险任务，忽略已被锁定的 claim。用户评估风险后，如要继续，须由会话授权网页显式提交安全复核。用户明确要求恢复且已有服务生成的有效 `safety_review_id` 时，才能按当前 `session_revision` 调用 `pause_session` 的 `resume`；再读服务状态确认下一步。缺少复核时说明网页路径并维持停止。文字保证、旧复核 ID 和模型意见均无法充当当前复核。
