# BoardTrace · 板诊 AI

BoardTrace 面向已装配低压 PCB 的本地辅助诊断。Windows 上的原生 Codex 通过 Python stdio MCP 调用 FastAPI。Vue 工作台展示计划和采集反馈，FastAPI 与 SQLite 保存工作流状态。

- [路线图](docs/BoardTrace_Development_Roadmap.md)
- [T00 可运行实验](poc/README.md)
- [API、状态和数据契约](contracts/protocol.md)
- [T01 交接](docs/handoffs/T01.md)
- [T02 交接](docs/handoffs/T02.md)
- [T03 启动、演示与交接](docs/handoffs/T03.md)
- [T04 MCP 接入与交接](docs/handoffs/T04.md)
- [T05 PCB 诊断 Skill 与验收](docs/handoffs/T05.md)
- [T06 嘉立创 EDA、拓扑与测点定位](docs/handoffs/T06.md)
- [T07 专家知识库与确定性计算](docs/handoffs/T07.md)
- [T08 集成演示、报告与验收](docs/handoffs/T08.md)

## 开发环境

本机基线为 CPython 3.12.7、uv 0.12.18、Node.js 24.15.0 和 npm 11.12.1。PowerShell 在仓库根目录执行：

```powershell
uv --no-cache venv --python 3.12.7 --no-python-downloads .venv
uv --no-cache pip sync --require-hashes --python .venv/Scripts/python.exe requirements.lock.txt
uv --no-cache pip install --no-deps --python .venv/Scripts/python.exe -e .
npm.cmd --prefix frontend ci --ignore-scripts --no-audit --no-fund
```

Python 运行依赖由 `pyproject.toml` 和保留的 `requirements.in` 声明，构建后端版本固定于 `pyproject.toml`。更新 Python 依赖时审核版本并重建哈希锁。更新前端依赖时审核 `package.json` 与 npm 锁文件的差异。

```powershell
uv --no-cache pip compile --python-version 3.12.7 --generate-hashes --no-header requirements.in pyproject.toml -o requirements.lock.txt
.\.venv\Scripts\python.exe scripts/export_contracts.py
npm.cmd --prefix frontend run contracts:generate
```

## 启动本地服务

在仓库根目录启动服务，在另一个 PowerShell 窗口执行健康检查。先在当前窗口完成依赖安装。

```powershell
.\.venv\Scripts\python.exe -m boardtrace --port 8765
```

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:8765/api/v1/health' -Headers @{
    'X-BoardTrace-Schema-Version' = '1.0'
}
```

Windows 默认数据库位于 `%LOCALAPPDATA%\BoardTrace\data\boardtrace.sqlite3`。服务首次启动生成同目录下的 `boardtrace.sqlite3.agent-token`，也可从当前进程环境的 `BOARDTRACE_AGENT_TOKEN` 读取凭据。停止服务用 Ctrl+C。开发时可用 `--database .runtime/boardtrace.sqlite3` 隔离模拟数据，用 `--dist frontend/dist` 托管已构建的 Vue 工作台。

[接口与模拟闭环](docs/api.md)包含浏览器授权、测试命令和恢复流程。要通过 FastAPI 打开 Vue 工作台，先构建并指定静态目录。

```powershell
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -m boardtrace --port 8765 --dist frontend/dist
```

打开 [本机首页](http://127.0.0.1:8765/) 并输入会话 ID 或一次性授权票据。可独立启动合成演示，终端会打印工作台地址。

```powershell
npm.cmd --prefix frontend run demo
```

## 接入原生 Codex CLI

从仓库根目录生成 BoardTrace 的项目级配置。把生成的 `[mcp_servers.boardtrace]` 块合并到可信项目的 `.codex/config.toml`，再从仓库根目录启动 Codex。服务应已在同一端口独立运行。

```powershell
.\.venv\Scripts\python.exe -m boardtrace_mcp.doctor config --host-timeout-sec 60
.\.venv\Scripts\python.exe -m boardtrace_mcp.doctor check --host-timeout-sec 60
```

使用自定义数据库时给两条命令加上 `--token-file` 和服务生成的凭据文件绝对路径。可给 `check` 加 `--check-override`，在写入项目配置前检查临时 CLI 配置。首次接入步骤见 [T04 交接](docs/handoffs/T04.md#接入原生-codex)。

完成接入后，按 [T05 项目级启用说明](docs/handoffs/T05.md#在原生-cli-中启用) 将仓库 Skill 放入 Codex 的项目发现目录。在新会话选用 `$pcb-diagnosis`，可发起模拟诊断、提交阶段咨询或凭网页回执恢复同一事件。

采集授权的 EasyEDA Pro 工程时，按 [EDA 兼容性与配置](docs/eda-compatibility.md) 设置本地来源清单，并使用项目 `.runtime` 内的数据库保存捕获数据。

## 运行集成演示

```powershell
.\.venv\Scripts\python.exe examples/t08_demo.py mock
.\.venv\Scripts\python.exe examples/t08_demo.py real --netlist '.runtime/approved/netlist.json' --bom '.runtime/approved/bom.csv'
```

演示启动隔离的本机服务和 MCP，并把数据及报告保存到本次运行的 `.runtime/t08-*` 目录。模拟流程经过问诊、拓扑和知识检索、咨询、阶段反馈、修复建议、复测与未解决结束。真实资料流程只读网表和可选 BOM，生成设计核对阶段的报告。运行步骤见 [T08 交接](docs/handoffs/T08.md)，样例可查看 [合成 Markdown 报告](examples/t08/report.md) 和 [合成 JSON 报告](examples/t08/report.json)。

## 验证

```powershell
.\.venv\Scripts\python.exe scripts/export_contracts.py --check
.\.venv\Scripts\python.exe -m pytest -q tests
npm.cmd --prefix frontend run contracts:check
npm.cmd --prefix frontend run typecheck
npm.cmd --prefix frontend run test:contracts
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run test:ui
```

契约文件由 Python 模型生成。请从 [验证样例](contracts/fixtures/README.md) 查找模拟计划和反馈。

## 许可证

项目许可证等待项目所有者确认。请项目所有者在公开分发前查看并确认授权条款。
