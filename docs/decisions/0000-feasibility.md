# 0000｜T00 可行性验证

日期为 2027-01-01（UTC+08:00）。实验在本机 Windows 10 x64、build 19045 上执行。命令输出只保留与验证有关的状态、版本、时间或尺寸。

## 环境基线

| 组件 | 已验证版本 | 命令与路径范围 |
| --- | --- | --- |
| Codex CLI | `0.180.0-alpha.5.1` | `codex --version`，`Get-Command codex.exe` 解析到本机 Codex 分发目录 |
| PowerShell | `7.6.5` | `$PSVersionTable.PSVersion` |
| Python | `3.12.7` | `python --version`，项目运行用 `.venv/Scripts/python.exe`；`.python-version` 固定解释器版本 |
| uv | `0.12.18` | `uv --version` |
| Python 运行库 | MCP `1.30.0`、FastAPI `0.170.9`、Uvicorn `0.58.0`、HTTPX `0.29.0` | [requirements.lock.txt](../../requirements.lock.txt) 固定全部 33 个包的版本与哈希，`uv pip check` 无版本冲突 |
| Node.js / npm | `24.15.0` / `11.12.1` | `node --version`、`npm.cmd --version`。静态 PoC 页面无需 npm 安装或构建 |
| Edge / Playwright | `159.0.4402.78` / `1.62.1` | 使用本机无界面 Edge 和桌面测试环境已有的 Playwright 验证网页 |
| 嘉立创 EDA 专业版中国大陆版 | `4.1.148.7025a4ca` | `lceda-pro.exe --help`；安装目录未进入 PATH，使用探测器解析的完整可执行文件路径 |

PyPI 直连最初超时，用户开启代理后，从官方 PyPI 成功解析锁文件并在 `.venv` 完成 33 包哈希校验安装。依赖的声明与更新命令如下。

```powershell
uv --no-cache pip compile --python-version 3.12.7 --generate-hashes --no-header requirements.in -o requirements.lock.txt
uv --no-cache pip sync --require-hashes --python .venv/Scripts/python.exe requirements.lock.txt
```

## 决策与范围

- PoC 使用独立 FastAPI、GET 轮询页面、SQLite 和 Python MCP SDK stdio，放在 `poc/`。FastAPI 在 Windows 默认只监听 `127.0.0.1:8765`，可换同一回环地址的其他端口。PoC 的 HTTP 认证仅覆盖 Host 和浏览器同源 JSON 检查，允许本机进程访问，只录入模拟数据。正式认证、SSE 和 Vue 随对应任务实现。
- 事件先落库再回执。`demo_wait` 和 `demo_pending` 只读取排队事件。`demo_begin` 在事务中领取事件并开始 120 秒实验租约。`demo_commit` 校验领取 ID 和租约，可重放相同的已提交结果。正式租约和交接协议由 T01/T02 设计验证，120 秒未做真实分析负载测量。
- 页面用服务端时钟估计当前 wait 的剩余时间。没有活动 wait 时显示实验已用时，断开时显示未知。事件直到收到 `begin` 回执才显示 `ANALYZING`。服务结束等待后仍接受迟交，Codex 重开时可按事件 ID 恢复。

## 通信验收

| 检查 | 结果 |
| --- | --- |
| Windows Python SDK stdio → FastAPI → SQLite | [6 项测试](../../poc/tests/test_loop.py)通过，包括 20 秒默认预算内反馈、读写回执、0.35 秒服务超时后迟交、HTTP 客户端截止、MCP 取消通知、进程重开、租约失效和快速拒绝非法来源。 |
| Edge 实际网页 | 390 像素宽度，无横向溢出，两种提交分别保存 `interim_consultation` 与 `stage_submission`。实际观察 `WAIT_ACTIVE`、`QUEUED`、`ANALYZING`、`COMMITTED`、`TIMED_OUT`，迟交可按原 ID 读取。该检查用 REST 驱动等待与回执。 |
| 原生 Codex CLI | 使用本机现有登录和模型配置，通过 `codex exec --ephemeral --json` 运行。初次发现工具后遇到非交互审批拒绝。复测仅用启动参数将本次 `boardtrace_poc` 的 `default_tools_approval_mode` 设为 `approve`，并校验 MCP 返回和网页事件 ID 一致。 |
| 配置有效值 | 隔离测试的可信项目 `.codex/config.toml` 由 `codex mcp get boardtrace_poc --json` 读出 `enabled=true`、`transport=stdio`、`tool_timeout_sec=60.0`。会话覆盖的 12 秒值也被相同命令识别。这里只能断言测试的单个服务配置。 |

| 原生 CLI 场景 | 实际观察 |
| --- | --- |
| 正常等待和真实网页反馈 | 使用工具默认 20 秒预算。浏览器提交后，CLI 在约 0.39 秒完成本次 `demo_wait`，得到相同事件 ID。随后 `demo_begin` 返回领取回执，`demo_commit` 返回 `COMMITTED`。 |
| 服务端先结束 | `wait_sec=2`，工具约 2.35 秒正常返回 `TIMED_OUT`。 |
| 宿主先结束 | 当前服务的配置为 `tool_timeout_sec=4`，工具请求 `wait_sec=20`。CLI 约 4.01 秒报告超时，后续状态查询为 `CANCELLED`。时间包括 CLI 工具调用开销。 |
| 等待中关闭 CLI | 结束测试用 CLI 进程后立即查询，服务仍报告 `WAIT_ACTIVE`；未测该次等待的最终状态。交互式 Esc 手势没有实测。SDK 测试另已验证在保持同一 stdio 连接的情况下收到取消通知时，等待切换到 `CANCELLED`。 |
| 迟交与原生重开 | 关闭 CLI 后用网页提交 `stage_submission`。新开的 CLI 通过 `demo_pending` 返回同一个 SQLite 事件 ID 和类型。 |

## 等待预算

已核对 Codex 官方文档的每工具 `tool_timeout_sec` 默认 60 秒及项目层信任规则。测试配置中的 60 秒为显式配置，不能代表用户配置。T02/T04 建议用 20 秒作为已知或未知宿主配置下的保守初值，并用服务 deadline 驱动页面倒计时。宿主值经确认后取 `min(desired_wait_sec, host_timeout_sec - 10, configurable_max)`；采用本 PoC 的服务预算加 4 秒作为 MCP HTTP 截止时，HTTP 仍须留在已验证的宿主窗口内。扣除余量后无有效预算时直接提示手动恢复。`wait_sec` 实验允许 0–90 秒，便于让宿主截止早于服务截止。来源只记录 BoardTrace 专属配置、项目级现场测时或未知。参见 [MCP 配置](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) 和 [Codex 配置层](https://learn.chatgpt.com/docs/config-file/config-basic)。

## 项目 Skill 与插件

在仓库内的隔离测试目录验证项目 `.agents/skills/boardtrace-t00/SKILL.md`，`codex debug prompt-input` 确认该 Skill 出现在模型可见上下文。项目开发回退方式为仓库 Skill 配合可信项目 `.codex/config.toml` 的 stdio MCP。参见 [Skill 发现规则](https://learn.chatgpt.com/docs/build-skills)。

[插件样例](../../poc/plugin-probe/.agents/plugins/marketplace.json)采用 repo marketplace 路径 `.agents/plugins/marketplace.json` 和插件根 `plugin.json` portable 1.0.0。在仓库内隔离的 Codex 测试配置中，下列命令完成本地 marketplace 添加、插件安装和列表验证，`debug prompt-input` 确认包内 `manifest-probe` Skill 被发现。普通用户配置无需安装这个探测插件。官方还描述了 `.codex-plugin/plugin.json` 兼容格式和根 `mcp.json`，本次只实测 portable Skill 包。参见 [插件打包与本地 marketplace](https://developers.openai.com/plugins/build/plugins)。

```powershell
codex plugin marketplace add ./poc/plugin-probe --json
codex plugin add boardtrace-t00-probe@boardtrace-t00-local --json
codex plugin list --marketplace boardtrace-t00-local --json
```

T09 发布门槛还包括真实插件的 stdio MCP 启动、包在 Windows 干净用户环境安装及启用、更新和卸载。技能探测包只用于验证发现与安装。

## EDA 只读能力

本机 CLI 探测确认 bridge `connected=true`、`versionMatch=true`、`resultChannel=true`，版本 `4.1.148.7025a4ca`。授权样板已在 `HALF_OFFLINE` 编辑器中打开原理图。调用 [网表探测脚本](../../poc/eda_netlist_probe.js)在画布就绪后获得 `JLCEDA` 网表对象。本机响应为 `ok=true`、`phase=netlist_read`、`bytes=33907`、`durationMs=38`。脚本未调用编辑、保存或导出文件接口，返回尺寸和状态。

```powershell
# $edaExe 是探测到的 lceda-pro.exe 全路径，$sessionId 由授权窗口的 session list 取得。
& $edaExe doctor | Out-String
& $edaExe session list | Out-String
& $edaExe doc api --class-name SCH_ManufactureData --method-name getNetlistFile | Out-String
& $edaExe invoke --session $sessionId --code-file ./poc/eda_netlist_probe.js --timeout 20000 | Out-String
```

本机 `SCH_Netlist.getNetlistFile` 返回 `DOC_QUERY_FAILED`。本机有效方法为 `SCH_ManufactureData.getNetlistFile`，旧方法 `SCH_Netlist.getNetlist` 返回文本且已标记弃用；默认 JLCEDA 格式的连线位于 `components[].pins`。另已查到源查询 `SCH_SourcePrimitiveComponent.get`，该方法和 PCB/BOM 解析留待 T06 按工程复核。参见 [嘉立创 EDA CLI 指南](https://prodocs.lceda.cn/cn/api/guide/cli.html)。
