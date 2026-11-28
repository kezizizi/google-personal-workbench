# 个人工作台

在 Windows 上解压 ZIP，双击 **环境检测.bat** 检查 Python，再双击 **一键启动.bat** 打开工作台。需要 Python 3.9 或更高版本。可以安装系统 Python，也可以将完整的便携 Python 解压到 runtime/python/。工作台默认监听 http://127.0.0.1:18765/。

首次启动会在 01_state/ 生成卡片数据和 Markdown 快照。可以编辑或归档三张示例卡片。若要更改端口，将 .env.example 复制为 .env，填写 WORKBENCH_PORT=18766 或其他空闲端口。

## 接入 Google（可选）

工作台默认使用本地卡片。为相应 CLI 完成本机授权后，在 .env 设 WORKBENCH_GOOGLE=1，或者将 config/google_config.example.json 复制为 config/google_config.json。设置 WORKBENCH_GOOGLE=0 可关闭 Google 接入。更改后执行“一键启动.bat -Restart -NoBrowser”。

- 日历和 Drive 使用已登录的 gcalendar 和 gdrive。CLI 凭据保存在 ~/.gemini/antigravity/plugin_data/ 下各自的目录。Tasks 授权步骤见 [Google Tasks 配置](scripts/GTASKS_SETUP.md)。
- 空的 calendars 会从当前账号发现日历。可填写包含 id、name 和 color 的数组来指定日历。
- Drive 会在账号根目录寻找 drive_root_name 指定的文件夹，默认是 Personal_Workbench。首笔同步写入会补建缺失的目录。已有工作台可以在 drive_ids 填写 workbench_root、ACTIVE_PROJECTS.json、ACTIVE_PROJECTS.md 和 handoff_folder，沿用原有云端位置。启用前请确认目标账号及目录。
- 可填写 pachat_groups 作为群组配置，或由本机已授权的 Pachat CLI 发现。可将 skills_dir 指向本机 Skills 目录，默认读取发行目录下的 runtime/skills。

应用支持 PATH 上的 CLI，也会探测便携 runtime/ 下的工具和已有客户端目录。
