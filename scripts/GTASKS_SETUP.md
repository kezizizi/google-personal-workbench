# Google Tasks API v1 一次性授权指南

> **目的**：让工作台读写所授权的 Google Tasks。

> **凭据存放**：工作台保存应用内授权凭据。旧版 CLI 使用工作区外的 `%USERPROFILE%\.gtasks\`。请勿将凭据文件或令牌提交到仓库或共享目录。

---

## 操作步骤

1. **开启 Google Tasks API**
   - 用任意 Google 账号登录 [Google Cloud Console](https://console.cloud.google.com/)，新建一个项目（例如 `Personal-Workbench`）。
   - 进入 **API 和服务 → 库（Library）**，搜索 **`Google Tasks API`** 并点击 **启用（Enable）**。使用工作台的三项服务统一授权时，同时启用 **Google Calendar API** 和 **Google Drive API**。

2. **配置并发布 OAuth 同意屏幕**
   - 在自己的 Google Cloud 项目中打开 **Google Auth Platform → Audience（受众）**。首次设置时选择 **External（外部）**，并填写应用名称等信息。
   - 在 **Publishing status（发布状态）** 下点击 **Publish app（发布应用）** 并确认，检查状态已从 **Testing（测试）** 切换为 **In Production（正式发布）**。个人自用项目也可以在这里发布。
   - Testing 状态下，此处所用权限的刷新令牌会在 7 天后失效。发布后重新授权一次，获取免受 Testing 7 天限制的新令牌。令牌仍可能因撤销授权等原因失效。[Google OAuth 令牌有效期说明](https://developers.google.com/identity/protocols/oauth2#expiration)

3. **创建桌面应用客户端密钥并保存**
   - 进入 **API 和服务 → 凭据（Credentials） → 创建凭据 → OAuth 客户端 ID**。
   - 应用类型选择 **桌面应用（Desktop app）**，创建后点击 **下载 JSON**。

4. **在本机授权**
   - 在工作台打开 **设置 → 日程与云盘 → 连接 Google**，上传下载的 JSON，点击 **授权三项服务**，并在浏览器确认账号和授权范围。
   - 已保存客户端凭据时，直接点击同一页面的 **重新授权三项服务**，或点击同步提示中的 **一键重新授权**，无需再次上传 JSON。
   - 使用旧版独立 CLI 时，将 JSON 存为 `%USERPROFILE%\.gtasks\client_secret.json`，然后从工作台目录运行 `python scripts/gtasks_cli.py auth login`。
