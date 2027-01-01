# BoardTrace · 板诊 AI

BoardTrace 面向已装配低压 PCB 的本地辅助诊断。计划由 Windows 上的原生 Codex 发起，MCP 通过本地 REST 与 FastAPI 通信，工作台负责呈现任务和收集用户反馈。当前仓库有 T00 通信实验以及供后端、MCP 和 Vue 使用的 T01 数据契约。

- [路线图](docs/BoardTrace_Development_Roadmap.md)
- [T00 可运行实验](poc/README.md)
- [API、状态和数据契约](contracts/protocol.md)
- [T01 交接](docs/handoffs/T01.md)

## T01 开发环境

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

## 契约检查

```powershell
.\.venv\Scripts\python.exe scripts/export_contracts.py --check
.\.venv\Scripts\python.exe -m unittest discover -s tests/contract -v
npm.cmd --prefix frontend run contracts:check
npm.cmd --prefix frontend run typecheck
npm.cmd --prefix frontend run test:contracts
```

契约文件由 Python 模型生成。请从 [验证样例](contracts/fixtures/README.md) 查找模拟计划和反馈。真实 REST 服务由 T02 提供，Vue 工作台由 T03 提供。

## 许可证

项目许可证等待项目所有者确认。请项目所有者在公开分发前查看并确认授权条款。
