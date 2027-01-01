# Windows 发布

## 构建

从干净的 Windows x64 checkout 构建。开发工具使用 Python 3.12.7、uv 0.12.18、Node 24.15.0 与 npm 11.12.1。构建读取 Git 版本、Python 和 npm 锁文件，生成预构建 Vue、应用 wheel、离线依赖 wheel、便携插件、文档及两级校验和。

```powershell
python scripts/build_release.py
python scripts/test_release.py dist/BoardTrace-0.1.0-windows-x64.zip
Get-FileHash -Algorithm SHA256 dist/BoardTrace-0.1.0-windows-x64.zip
```

对照 `.zip.sha256`，再把 ZIP 解压至独立目录。先从可信来源取得哈希。公开资产应来自干净的 Git checkout，包内 `release.json` 的 `source_revision` 应与发布目标 commit 对应。CI 选择 **Windows release package** 手工运行即可下载同名工作流产物。工作流用独立运行目录验收 Python 服务和工作台。真实 Codex 插件另在安装了 CLI 的 Windows 测试。

## GitHub 操作

确认项目许可证、公开范围和目标 commit 后，将可校验资产及版本说明附到该 commit 对应的 GitHub Release 草稿。先复核草稿附件与安装步骤，再公开。更新发布版本时同步 `pyproject.toml` 与 `plugins/boardtrace/plugin.json`，并记录协议号。插件由本地 marketplace 提供，通用公开插件目录需要另行审核。[GitHub Release 指南](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)，[OpenAI 插件打包指南](https://developers.openai.com/plugins/build/plugins)。

## 参赛记录

目标与证据见 [验收表](acceptance.md)。实际演示录制后在此补视频链接。视频简介和 README 使用 **#嘉立创EDA AI生态热身赛**。提交采用真实连续提交历史和可复现案例。[嘉立创活动说明](https://activity.jlc-bbs.com/activity-detail/26120400562)。
