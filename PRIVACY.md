# 隐私权政策 / Privacy Policy

个人工作台在你的电脑上运行。工作台的数据、配置、微信原文归档和关联文件存放在本机。

## Google

v2.0 曾在首次启动时用升级前保存的授权一次性导入 Google 日历与任务；v2.1 起工作台不再含任何 Google 代码，不会连接 Google。升级前保存的 Google 授权凭据条目仍在本机凭据库中，已不再被使用，你可以在设置「旧数据迁移」页点击“移除已保存的 Google 授权”删除，也可以在 Google 账号的第三方应用权限页面撤销授权。已导入的日历与任务是本机的普通日程。

## 模型请求

使用内置模型功能时，请求所需的内容会发送到你配置的模型服务。启用微信分析时，允许分析的会话内容会随分析请求发送。仅归档的会话内容保存在本机。

## 数据控制

工作台没有由开发者运营的数据接收服务。你可以管理本机数据目录中的记录。有关本政策的问题可通过 GitHub Issues 联系。 [反馈入口](https://github.com/kezizizi/google-personal-workbench/issues)

## English summary


Personal Workbench runs on your computer and stores its data, configuration and WeChat archives locally. v2.0 once imported Google Calendar and Tasks one time; since v2.1 the workbench contains no Google code and never contacts Google. A Google authorization saved before the upgrade stays in the local credential store, is no longer used, and can be removed with the Settings → Legacy Migration button or revoked in your Google Account settings.

When you use model features, the information required for the request is sent to your configured model provider. This includes eligible WeChat conversation content when analysis is enabled. Archive-only conversations stay on your computer. [Contact the project](https://github.com/kezizizi/google-personal-workbench/issues)

Model settings show where conversation and background requests go. Claude Code sends them to Anthropic and Codex to OpenAI using the active local login. An API source sends them to the configured endpoint. Background work follows the conversation source by default. The local CLI may retain its own conversation data under its account profile. Clearing the workbench conversation starts a new model session.
