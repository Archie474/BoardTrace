# EDA、拓扑与定位

1. 核对实板版次、会话数据来源、用户授权的对象和访问范围。`import_project` 需要 `confirmed_board_revision`，并按来源只传授权 `authorization_id` 或已上传 `artifact_id`。禁止修改原工程；私有工程、目录、凭据和无关附件留在用户控制范围内。
2. 已有快照时优先用 `read_eda_project` 读取已授权数据。需要新捕获时用 `capture_eda_snapshot`，使用用户授权的 `authorization_id`、当前会话 revision 和所需 `capabilities`。将 `data_mode`、`snapshot_id`、`project_revision`、`source`、完整度和告警带入判断。导入新 revision 后，按服务状态核对或重新发布当前计划。
3. `analyze_topology` 以同一 `snapshot_id` 和 `project_revision` 查询症状附近的拓扑和模块。电气边连接 pin 与 net，器件归属和功能依赖各有语义。不要以图上的器件端口归属推断内部短接或实物良好。大结果先看计数，用 `section` 和 `next_offset` 请求相关页。
4. `get_test_point` 用同一 snapshot 及 refdes、pin_number 或 net_id 之一查询。精确引脚需要对应板卡、封装、针脚编号、装配方向和同 revision 的证据；精确标记需要确认的映射、面和坐标关系。缺失或冲突时保持 `mapping_status: unknown`，省略精确坐标和 overlay，给已证实的位号或网络供文本查找，同时阻塞依赖未知定位的测量。

在线来源先请用户打开授权工程的原理图标签，使用本机配置的授权 ID 导入。PCB 采集需要对应板卡的 PCB 标签，使用同一授权 ID 请求 `["pcb", "locations"]`。采集后重新读取会话。若编辑或换板，重新核对实板版次并采集原理图与 PCB。已授权的 JLCEDA JSON 网表可用于设计查询，离线目录副本缺少可信网表或布局时按部分数据处理。仅在已确认的同一会话使用附件、快照、坐标及图像。

`NOT_SUPPORTED`、`EDA_NOT_AVAILABLE` 或 `EDA_PARTIAL_DATA` 按实际失败或部分资料处理。可请用户提供已脱敏的授权导出或板卡局部照片。对真实会话保留 `real` 模式和未知项，合成替代只用于明确的 `mock` 会话。引脚定位确认表示设计资料一致，测量前仍须核对实板、可达性和服务安全状态。
