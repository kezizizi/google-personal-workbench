# 个人工作台 Windows 发行版

解压 ZIP 到独立目录，双击 `初始化配置.bat`。启动器需要 Python 3.10 及以上版本，自动检查端口、创建 `data/` 和 `data/.env`，并打开只监听本机回环地址的工作台。关闭启动器中的工作台进程后可重新运行同一脚本。可传入 `--initialize-only` 仅初始化，或传入 `--port 端口号` 优先尝试指定端口。

## 首次配置

1. 手动录入，或启用已在本机安装并初始化的 `wechat-cli`。工作台运行期间按所选周期采集，输出保存在 `data/inbox/wechat/`。可单独开启采集后的候选卡片识别与简报生成。候选卡片在智能导入中等待确认，简报写入 `data/briefs/`。未安装采集工具时进入手动模式。
2. 勾选常用 AI，配置各任务类型的 Agent 和模型，并为候选卡片与简报选择内置模型。分工文件位于 `data/config/agent_routing.json`，通用验收提示词位于 `config/dispatch_prompt.md`。API Key 经本地网页测试，使用 Windows DPAPI 按当前用户加密。用户可在生成提示词时明确勾选模型优化，也可使用离线模板。启用 Orca 前，请在其桌面端完成 Agent 登录和模型配置。
3. 按需连接 Google Calendar、Tasks、Drive。先在 Google Cloud 启用需要的 API，并下载「桌面应用」OAuth 客户端 JSON。每项服务单独授权，回环回调使用 PKCE。本地日程与看板随时可用。日历接入后会寻找或创建 Personal Workbench 日历，Drive 接入后会寻找或创建 Personal_Workbench 文件夹。

如需登录时自动运行，在解压目录执行 `python setup.py --register-startup`。商业实例使用独立快捷方式，并保留自己的监听端口设置。
4. 生成示例卡提示词，复制给常用 AI，或派给 Orca 并读回回执。验收后将结果写回卡片。

`data/` 包含卡片、历史、配置及加密凭据。复制到另一台电脑或另一个 Windows 用户时，请在新环境重新录入密钥和授权。将不同安装实例放在不同目录。

对于自管的 OpenAI 兼容服务，可配置进程环境变量 `OPENAI_BASE_URL`、`OPENAI_MODEL` 和 `OPENAI_API_KEY`。远程服务使用 HTTPS，本机回环模型可用 HTTP。常见服务可直接在向导中测试并保存凭据。

## 更新与恢复

在网页点击「检查更新」，或运行 `检查更新.bat`。工作台每天最多主动提示一次。下载通过 SHA-256 校验后暂存，下次启动时备份 `app/` 与 `data/` 到 `backups/`，替换 `app/`，并检查后端能否启动。若新版启动失败，启动器恢复旧版 app，并显示安全模式提示。可通过 `data/logs/launcher.log` 检查启动错误。

维护者每次递增 `VERSION` 并构建。把同一种发行包生成的 `version.json` 和对应的 `workbench-app-…zip` 上传到同一 GitHub Releases 的 latest 资产。默认先请求 GitHub Releases 的 `version.json`，不可达时自动回退到国内加速镜像的同名地址；可在 `data/.env` 设置 `WORKBENCH_UPDATE_URL` 覆盖，多个地址用英文逗号分隔并按顺序尝试。源码包与可执行包使用各自的更新源。`version.json` 的 `url` 可写同目录文件名，解析时会基于当前生效的源补全。SHA-256 保护传输与文件完整性，发布身份由 HTTPS 发行源提供。

## Windows 构建与验收

使用隔离 venv。源码发行包不需要 pip 或 npm 运行时依赖。

```powershell
py -3.12 -m venv .venv
$releasePython = (Resolve-Path .venv/Scripts/python.exe).Path
./build_release.ps1 -Python $releasePython -OutputPath dist/source/workbench.zip
& $releasePython -m pip install 'PyInstaller==6.22.3'
./build_commercial_release.ps1 -Packager PyInstaller -Python $releasePython -OutputPath dist/compiled/workbench.zip
& $releasePython workbench/tests/commercial_release_test.py dist/source/workbench.zip
& $releasePython workbench/tests/commercial_release_test.py dist/compiled/workbench.zip
```

Nuitka 路径需要安装 Visual Studio Build Tools 的 C++ 桌面开发组件。在单独的 venv 中安装 `Nuitka==2.6.9`，使用 `-Packager Nuitka` 构建。选用 Apache 2.0 版本的 Nuitka 时，在发包前复核编译产物和附带组件的许可证。新版 Nuitka 的 AGPL 与 PyInstaller 的 GPL 属于构建工具许可，需按各自的二进制例外评估。两款打包器的工具包均不作为应用依赖随包附送。PyInstaller 会在可执行文件中使用带发行例外的启动程序。

执行包包含编译或封装的核心后端。配置、提示词和数据保持可编辑。PyInstaller 的字节码封装可被分析，需原生编译时使用 Nuitka。
