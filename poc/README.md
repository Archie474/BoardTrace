# T00 通信与可行性验证

使用虚构数字和问题验证 Windows 上的 Codex、stdio MCP、FastAPI 和浏览器。页面监听在本机回环地址。数据库会在断开 Codex 后保留提交，等待状态由正在运行的服务维护。此实验只供本机单人使用。

## 安装与运行

用 Python 3.12.7 和 uv 0.12.18，从仓库根目录执行 PowerShell 命令。已安装的版本及 Python 包的锁定文件见 [可行性记录](../docs/decisions/0000-feasibility.md)。

```powershell
uv --no-cache venv --python 3.12.7 --no-python-downloads .venv
uv --no-cache pip sync --require-hashes --python .venv/Scripts/python.exe requirements.lock.txt
.\.venv\Scripts\python.exe -m poc.service
```

保持服务终端打开，再访问 [本地验证页](http://127.0.0.1:8765/)。如果端口已使用，传入 `--port 8766`，并在 MCP 配置中设置同一端口。默认数据文件是 `poc/.runtime/demo.sqlite3`。重复做一遍干净实验时可以用 `--database poc/.runtime/another.sqlite3`。

## 原生 Codex CLI 操作

在受信任的项目根目录，把 [MCP 配置样例](codex.config.example.toml)中的表合并到本项目 `.codex/config.toml`。启动 `codex` 后检查 `/mcp`，工具应出现在 `boardtrace_poc` 下。可以在外部 PowerShell 用 `codex mcp get boardtrace_poc --json` 查看这一项的配置和 `tool_timeout_sec`。若尚未确认项目配置或只想验证一轮，可从仓库根目录启动：

```powershell
codex -c 'mcp_servers.boardtrace_poc={command="./.venv/Scripts/python.exe",args=["-m","poc.mcp_server"],startup_timeout_sec=10,tool_timeout_sec=60}'
```

交互 CLI 中按提示批准实验工具。若用户已同意在一次 `codex exec` 自动化实验中运行这些模拟工具，可以仅在这次命令的 `boardtrace_poc` 配置表中加上 `default_tools_approval_mode="approve"`。否则，要求授权的工具在非交互环境可能返回审批错误。

下面每个实验都从空待办开始，例如用单独数据库重启服务。即使关闭 Codex，仍保持该次实验的服务和数据库。

| 实验 | 操作与可观察结果 |
| --- | --- |
| 正常闭环 | 在 Codex 要求依次调用 `demo_publish`、`demo_wait`（使用工具默认 20 秒）。网页显示 `WAIT_ACTIVE` 后填 `-0.125` 和虚构问题，点击「提交阶段咨询」。工具应返回同一个 ID、数字、问题和 `interim_consultation`。 |
| 分析回执 | 要求 Codex 对该 ID 调用 `demo_begin`，页面显示 `ANALYZING`。随后用返回的 claim ID 和简短摘要调用 `demo_commit`，页面显示 `COMMITTED`。`demo_wait` 或 `demo_pending` 单独调用只会读取事件，页面继续显示 `QUEUED`。 |
| 服务端限时 | 调用 `demo_wait(wait_sec=2)` 并等正常返回 `TIMED_OUT`，之后用网页的「提交阶段结果」。新一轮调用 `demo_pending` 应得到原 ID 与 `stage_submission`。 |
| 宿主限时 | 将**这一项 MCP** 的 `tool_timeout_sec` 设为 4，启动新的 Codex，调用 `demo_wait(wait_sec=20)`。预期宿主超时先于服务 deadline。实际服务状态以页面为准。待调用结束后提交，再调用 `demo_pending` 核对 ID。 |
| 手动取消和重开 | 正常启动 Codex 并等待。网页显示 `WAIT_ACTIVE` 后在 Codex 按 Esc。记录页面状态。关闭 Codex，网页提交模拟反馈，新开 Codex 后直接调用 `demo_pending` 核对 ID。 |

工具等待期间，倒计时取自服务返回的 deadline。页面将待处理事件、开始分析与已完成分别显示。若已有分析租约，页面会提示避免启动第二次分析。租约过期后可以重新 `begin`。重放相同的成功 `commit` 返回同一回执。

可选项目 Skill 样例位于 [project-skill](plugin-probe/project-skill/SKILL.md)。将它复制到仓库内的 `.agents/skills/boardtrace-t00/SKILL.md`，打开新的 CLI 会话后使用 `$boardtrace-t00`。插件目录内另有只用于安装探测的 Skill，操作见 [可行性记录](../docs/decisions/0000-feasibility.md)。

## 自动检查

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s poc/tests -v
node --check poc/web/demo.js
```

测试新开独立的本机 FastAPI 进程和 MCP SDK stdio 客户端，分别使用临时数据库。当前接口为 T00 实验接口，正式版契约由 T01 冻结。
