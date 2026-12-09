# 个人工作台 Windows 发行版

解压 ZIP 到独立目录，双击 `初始化配置.bat`。启动器要求 Python 3.10 及以上版本（开发、测试与 CI 统一使用 3.15），自动检查端口、创建 `data/` 和 `data/.env`，并打开只监听本机回环地址的工作台；界面是随包附带的 React 构建产物，不需要另行构建。关闭启动器中的工作台进程后可重新运行同一脚本。可传入 `--initialize-only` 仅初始化，或传入 `--port 端口号` 优先尝试指定端口。

## 首次配置

1. 手动录入，或启用已在本机安装并初始化的 `wechat-cli`。工作台运行期间按所选周期采集，输出保存在 `data/02_inbox/wechat/`。可单独开启采集后的候选卡片识别与简报生成。候选卡片在「候选卡」弹窗中等待确认，简报写入 `data/03_daily_briefs/`。未安装采集工具时进入手动模式。
2. 勾选常用 AI，配置各任务类型的 Agent 和模型，并为候选卡片与简报选择内置模型。助手选择与任务分工偏好保存在 `data/config/` 下的设置文件中，通用验收提示词模板位于 `config/dispatch_prompt.md`。API Key 经本地网页测试，使用 Windows DPAPI 按当前用户加密。用户可在生成提示词时明确勾选模型优化，也可使用离线模板。
3. 按需连接 Google Calendar、Tasks、Drive。先在 Google Cloud 启用需要的 API，并下载「桌面应用」OAuth 客户端 JSON。每项服务单独授权，回环回调使用 PKCE。本地日程与看板随时可用。日历接入后会寻找或创建 Personal Workbench 日历，Drive 接入后会寻找或创建 Personal_Workbench 文件夹。

4. 生成示例卡提示词，复制给常用 AI，或发送到本机 CLI 并读回回执。验收后将结果写回卡片。

如需登录时自动运行，在解压目录执行 `python launcher.py --register-startup`。便携实例使用独立快捷方式，并保留自己的监听端口设置。从旧版迁移后可删除已经指向旧安装的启动快捷方式。

`data/` 包含卡片、历史、配置及加密凭据。复制到另一台电脑或另一个 Windows 用户时，请在新环境重新录入密钥和授权。将不同安装实例放在不同目录。

对于自管的 OpenAI 兼容服务，可配置进程环境变量 `OPENAI_BASE_URL`、`OPENAI_MODEL` 和 `OPENAI_API_KEY`。远程服务使用 HTTPS，本机回环模型可用 HTTP。常见服务可直接在向导中测试并保存凭据。

## 更新与恢复

在网页点击「检查更新」，或运行 `检查更新.bat`。工作台每天最多主动提示一次。下载通过 SHA-256 校验后暂存，下次启动时备份 `app/` 与 `data/` 到 `backups/`，替换 `app/`，并检查后端能否启动。若新版启动失败，启动器恢复旧版 app，并显示安全模式提示。可通过 `data/logs/launcher.log` 检查启动错误。

更新器根据 `app/workbench.exe` 选择通道。有该文件的安装读取 `version-compiled.json`，源码安装读取 `version-source.json`。清单的 `channel` 必须与安装匹配才会暂存更新。

默认只使用 GitHub Releases。在进程环境或 `data/.env` 设置 `WORKBENCH_UPDATE_MIRROR=1`，可在直连失败时回退到 `gh-proxy.com`。设置 `WORKBENCH_UPDATE_URL` 可替换整个源列表，多个 URL 用英文逗号分隔并按顺序尝试。清单中的相对 `url` 以实际使用的清单位置为基准。更新器通过 SHA-256 核对 ZIP，清单的可信度取决于所选 HTTPS 源。

0.3.0 之前的启动器使用旧清单地址。迁移时先关闭旧实例，将同类型的 0.3.0 发行包解压到独立目录，再整体复制原 `data/`，包括原有子目录。若 `data/.env` 指向旧清单，请更新或移除该 URL。旧档位环境变量（如 `WORKBENCH_PROFILE=portable|commercial`、`WORKBENCH_COMMERCIAL=1`）现在只在一次性迁移读取处出现，不再决定运行档位；当前只有单一的 `public` 运行时，无需设置。

手动回滚时先关闭应用，从 `backups/` 中恢复所选版本的 `app/` 并保留当前 `data/`。如需恢复卡片或配置，再从备份中单独还原相应数据。

## Windows 构建与验收

更新 `VERSION` 后重新构建，把每个通道的清单及对应的 `workbench-app-…zip` 与完整安装包上传到同一 GitHub Release。两个完整安装包使用不同资产名。

使用隔离 venv。源码发行包不需要 pip 或 npm 运行时依赖。

```powershell
py -3.15 -m venv .venv
$releasePython = (Resolve-Path .venv/Scripts/python.exe).Path
./build_release.ps1 -Python $releasePython -OutputPath dist/workbench-source.zip
& $releasePython -m pip install 'PyInstaller==6.22.3'
./build_compiled_release.ps1 -Packager PyInstaller -Python $releasePython -OutputPath dist/workbench-compiled.zip
& $releasePython workbench/tests/release_acceptance_test.py dist/workbench-source.zip
& $releasePython workbench/tests/release_acceptance_test.py dist/workbench-compiled.zip
```

Nuitka 路径需要安装 Visual Studio Build Tools 的 C++ 桌面开发组件。在单独的 venv 中安装 `Nuitka==2.6.9`，使用 `-Packager Nuitka` 构建。选用 Apache 2.0 版本的 Nuitka 时，在发包前复核编译产物和附带组件的许可证。新版 Nuitka 的 AGPL 与 PyInstaller 的 GPL 属于构建工具许可，需按各自的二进制例外评估。两款打包器的工具包均不作为应用依赖随包附送。PyInstaller 会在可执行文件中使用带发行例外的启动程序。

执行包包含编译或封装的核心后端。配置、提示词和数据保持可编辑。PyInstaller 的字节码封装可被分析，需原生编译时使用 Nuitka。
