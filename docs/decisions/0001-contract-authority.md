# 0001｜T01 契约来源、版本与接口绑定

状态为已采用。范围为 Schema 1.0。

- Pydantic 为结构权威来源。共享 bundle 和每类型入口由脚本生成，TypeScript 从 bundle 生成。DAG、跨字段、候选确认和工程引用等语义由 Python 模型与 Ajv 自定义校验分别执行，同一套夹具用于一致性检查。T02 负责依赖持久状态的事务与授权校验。
- 用显式版本协商支持同 major 的兼容表示。1.0 验证器严格拒绝未声明字段和未协商 minor。未来同 major 的新增字段由服务按客户端选择的 profile 值序列化。
- 计划版本按会话递增，计划必须携带 project_revision，未关联工程时为 null。带物理测量的可执行计划需要明确工程修订。导入工程用 opaque 授权 ID 或已上传 artifact ID。资源接口输入 UUID，display_name 仅为显示。
- 草稿独立 GET/PATCH，完整保存使用当前 draft_revision。意见提交和安全停止共享 FeedbackEvent，其中安全停止可在无计划时发送。SSE 新增 resync_required 控制通知，负载沿用 SnapshotChanged。
- T00 PoC 继续通过其独立入口运行。T01 先交付类型、生成流程与契约测试。正式 REST 服务、Vue 页面、MCP 打包和许可证确认分别由后续任务或项目所有者完成。
