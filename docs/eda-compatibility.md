# 嘉立创 EDA Pro 兼容性

## 已验证环境

Windows 上实测嘉立创 EDA 专业版大陆版 `4.1.148` 和同版本官方 CLI，桥接版本 `4.1.148.7025a4ca`。服务会检查 `doctor` 的连接状态、版本匹配和授权会话，并在读取前后核对工程、板卡及当前文档。适配器接受桥接版本为 `4.1.70` 起的 `4.1.x` 并逐项验证返回值。其他发行版和版本尚未实测。

```powershell
.\.venv\Scripts\python.exe -m boardtrace.adapters.easyeda --cli 'D:/software/lceda-pro/lceda-pro.exe'
```

实时采集使用官方 CLI 的 `doctor`、`session list` 和固定 `invoke`。服务只传入授权工程、会话、采集类型和已绑定板卡标识，执行仓库内审核过的只读脚本。代码通过 EDA API 请求输出字节，编辑器中的当前标签仍由用户控制。官方接口见 [CLI 指南](https://prodocs.lceda.cn/cn/api/guide/cli.html)和 [PCB 走线原语](https://prodocs.lceda.cn/en/api/reference/pro-api.ipcb_primitiveline.html)。

## 配置本地授权来源

把授权来源清单和导出保存在项目 `.runtime`。清单的键是传给 API/MCP 的授权 UUID，值由操作者设置。以下全部为占位数据。在线 ID 来自已获授权的编辑器工程和 CLI 会话，复制路径相对清单所在目录。

```json
{
  "00000000-0000-4000-8000-000000000001": {
    "kind": "live",
    "label": "授权样板",
    "session": "00000000-0000-4000-8000-000000000002",
    "project": "00000000-0000-4000-8000-000000000003"
  },
  "00000000-0000-4000-8000-000000000004": {
    "kind": "offline_copy",
    "label": "授权目录副本",
    "index": "copy/board.eprj3",
    "netlist": "exports/netlist.json",
    "bom": "exports/bom.tsv"
  },
  "00000000-0000-4000-8000-000000000005": {
    "kind": "user_export",
    "label": "授权网表",
    "netlist": "exports/netlist.json"
  }
}
```

从仓库根目录启动服务。已有 Vue 构建时，以下命令同时托管工作台。

```powershell
.\.venv\Scripts\python.exe -m boardtrace --eda-cli 'D:/software/lceda-pro/lceda-pro.exe' --eda-sources .runtime/eda-sources.json --database .runtime/boardtrace-eda.sqlite3 --dist frontend/dist
```

1. 在授权工程的原理图标签上创建 `real` 会话。用 `import_project` 传 `source: "authorized_copy"`、清单中的 `authorization_id`、`artifact_id: null` 和用户确认的实板版次。变更请求携带新的 `request_id` 和当前会话 revision。
2. 切换到同一板卡的 PCB 标签。用 `capture_eda_snapshot` 传同一授权 ID、最新会话 revision 和 `capabilities: ["pcb", "locations"]`。捕获后重新获取会话。若设计或实板版次变化，重新核对版次并依次采集两页。
3. 读取 `read_eda_project` 的来源与告警，用 `analyze_topology` 绑定当前快照和工程 revision。工作台的「测点定位」与 `get_test_point` 使用同一快照。可按位号和脚号缩小查询范围，或使用快照里的网络 ID。
4. 编辑器不可用时，可导入清单中已授权的 JLCEDA JSON 网表，或把该网表上传到本次 real 会话并以 `source: "uploaded_export"` 导入。离线模式需要授权的独立目录副本，保留 `sch/`、`pcb/` 及索引等成员。联机同步目录应通过编辑器采集。

## 来源、能力和降级

| 输入 | 可读取的数据 | 降级 |
| --- | --- | --- |
| CLI 原理图 | JLCEDA 原生 JSON 网表、BOM（实测为 UTF-16LE TSV）、原理图 PNG 或多页 ZIP | 无明确电气角色时填 `unknown`。ZIP 作为原始附件保存。 |
| CLI PCB | 器件焊盘、网络、布置角、层、坐标、走线/过孔、视口截图及 IPC-D-356A | 缺独立坐标校验、焊盘重复、多层或面不一致时使用文本定位。视口截图只作浏览参考。 |
| JLCEDA 网表与可选 BOM | 器件、引脚、网络、可解析的器件属性 | 无布局时返回部分数据，精确位置为 `unknown`。 |
| 独立 `.eprj3` 文件夹 | 读取文档流和放置器件清单，可附网表/BOM | 单一索引无法导入。离线 PCB 文档保留为来源；几何与连接依赖经授权导出的数据。 |

确认的精确标记同时要求设计位号和脚号唯一、PCB 网络与网表一致、IPC 坐标同源且在舍入容差内、IPC 可访问面与启用外层和器件层一致。底面示意图应用镜像。当前 marker 使用从校验坐标生成的焊盘中心图及记录的仿射矩阵。层号、可访问面和单位依据 [IPC-D-356A 字段布局](https://web.pa.msu.edu/hep/atlas/l1calo/hub/hardware/components/circuit_board/ipc_356a_net_list.pdf#page=5)及实机导出核对。

原始字节留在本机服务数据库。附件的 SHA-256 和快照的 provenance 用于追溯；同一设计内容和确认版次可命中已存快照。拓扑结果中的电源、接口及模拟电路均是候选，用明确的网络、引脚或器件作为证据。网络连接、候选功能与实际装配电气状态各自需要验证。

| 返回 | 核对项 |
| --- | --- |
| `501 NOT_SUPPORTED` | 本地授权清单是否已配置、会话是否已有来源。 |
| `503 EDA_NOT_AVAILABLE` | 官方 CLI 路径、编辑器连接、版本匹配和所选会话。 |
| `422 EDA_PARTIAL_DATA` | 原理图或 PCB 标签是否正确，是否缺少必要的目录成员或可消费的网表。 |
| `409 STALE_SESSION` / `STALE_PROJECT` | 重新读取会话，确认当前快照和板卡 revision 后查询。 |
| `413 PAYLOAD_TOO_LARGE` | 缩小导出板卡范围或细化测点选择器。MCP 拓扑与设计大结果可按同快照分页。 |
