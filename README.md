# 个人工作台 · Personal Workbench

个人工作台是一款本地运行的看板和日程工具。你可以把事务记录为卡片，在卡片中跟踪进展和阻碍、维护步骤关系，并把选中的步骤整理成可交给 AI 助手的提示词。本地看板和日程开箱即用，可按需接入 Google Calendar、Tasks 和 Drive。

## 安装与启动

需要 **Python 3.10 或以上版本**。应用后端使用 Python 标准库，前端可直接在浏览器中运行。

- **Windows 发行包**：从 [GitHub Releases](https://github.com/kezizizi/google-personal-workbench/releases) 下载便携 ZIP 并解压，双击 `初始化配置.bat`，或在解压目录执行 `py -3 launcher.py`。启动器选择空闲端口、创建 `data/` 并打开浏览器。源码包和可执行包使用相同的启动流程。
- **从源码运行**：在仓库根目录执行 `python workbench/server.py`，打开终端打印的 `http://127.0.0.1:<端口>/`。默认使用 `portable` 档并自动选端口，数据保存在 `~/.personal-workbench/`。开发者可通过进程环境变量 `WORKBENCH_DATA_DIR` 指定单独的数据目录。

服务仅监听本机回环地址。便携档避开保留端口 18765 和 19065。显式启用私用档（`WORKBENCH_PROFILE=private`）时，默认端口为 19065，数据写入源码目录。

## 配置

首次打开网页后，按向导设置消息来源、AI 助手和可选的 Google 服务。细节见 [Windows 发行版说明](RELEASE_README.md)。

便携 ZIP 使用 `data/.env`，源码启动使用数据目录中的 `.env`。可设置 `WORKBENCH_PORT` 固定便携档的端口，例如 `WORKBENCH_PORT=19100`。通过发行包启动器也可以使用 `--port 19100` 优先尝试该端口。自管模型服务可设置 `OPENAI_BASE_URL`、`OPENAI_MODEL` 和 `OPENAI_API_KEY`。

## 更新与回滚

- **便携发行包**：在设置中检查更新，或运行 `检查更新.bat`。重启时启动器验证并应用已暂存的更新，备份 `app/` 和 `data/` 到 `backups/`。若新版启动失败，启动器恢复旧版应用。手动回滚时先关闭应用，再将所选备份中的 `app/` 恢复到安装目录，保留当前 `data/`。
- **源码检出**：先备份数据，再切换到目标发行标签并重启。回滚时切回之前使用的标签。

从 0.3.0 之前的便携包迁移时，先关闭旧实例，将同类型的新包解压到独立目录，并将原 `data/` 整体复制到新目录。更新源、镜像设置和回滚细节见 [发行版说明](RELEASE_README.md)。

## 贡献与许可

提交问题和参与开发请参阅 [贡献指南](CONTRIBUTING.md) 和 [更新日志](CHANGELOG.md)。项目采用 [Apache-2.0](LICENSE) 许可。

Not affiliated with Google.
