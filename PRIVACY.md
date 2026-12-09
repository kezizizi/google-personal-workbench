# 隐私权政策 / Privacy Policy

个人工作台在你的电脑上运行。工作台的数据、配置、微信原文归档和关联文件存放在本机。

## 一次性导入

v2 没有 Google 同步，数据保存在本机的 SQLite 数据库和文件里。首次启动 v2 时，如果升级前保存过 Google 授权，工作台会在后台自动执行一次一次性导入，使用升级前保存的凭据，从 Google Calendar 和 Google Tasks 读取日历、活动与任务；没有授权就不会连接 Google。之后只有你在设置里手动点击才会再次导入。导入内容和最近一次报告保存在本机。凭据用于向 Google 换取访问令牌，日历和任务请求均为只读。你可以在 Google 账号的第三方应用权限页面撤销授权。

工作台不向 Google 写入任何内容，也不再读写云盘；旧版本已保存的云盘文件由你的 Google 账号管理。导入器在 v2.0 之后的版本中删除。

## 模型请求

使用内置模型功能时，请求所需的内容会发送到你配置的模型服务。启用微信分析时，允许分析的会话内容会随分析请求发送。仅归档的会话内容保存在本机。

## 数据控制

工作台没有由开发者运营的数据接收服务。你可以管理本机数据目录中的记录。有关本政策的问题可通过 GitHub Issues 联系。 [反馈入口](https://github.com/kezizizi/google-personal-workbench/issues)

## English summary


Personal Workbench runs on your computer and stores its data, configuration and WeChat archives locally. v2 has no Google sync. On its first start, and only if credentials were saved before the upgrade, it runs a one-time, read-only import of Calendar and Tasks in the background using those credentials; without them it never contacts Google, and afterwards it imports again only when you click the button in Settings. Imported records and the latest report are stored locally. You can revoke access in your Google Account settings.

When you use model features, the information required for the request is sent to your configured model provider. This includes eligible WeChat conversation content when analysis is enabled. Archive-only conversations stay on your computer. [Contact the project](https://github.com/kezizizi/google-personal-workbench/issues)

Model settings show where conversation and background requests go. Claude Code sends them to Anthropic and Codex to OpenAI using the active local login. An API source sends them to the configured endpoint. Background work follows the conversation source by default. The local CLI may retain its own conversation data under its account profile. Clearing the workbench conversation starts a new model session.
