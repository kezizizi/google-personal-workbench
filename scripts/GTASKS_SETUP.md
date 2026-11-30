# Google Tasks API v1 一次性授权指南

> **目的**：让工作台读写所授权的 Google Tasks。

> **安全边界**：凭据与刷新令牌全部存放在 `%USERPROFILE%\.gtasks\`（工作区外），严禁提交进任何代码仓库或云端共享目录。

---

## 操作步骤

1. **开启 Google Tasks API**
   - 用任意 Google 账号登录 [Google Cloud Console](https://console.cloud.google.com/)，新建一个项目（例如 `Personal-Workbench`）。
   - 进入 **API 和服务 → 库（Library）**，搜索 **`Google Tasks API`** 并点击 **启用（Enable）**。

2. **配置 OAuth 同意屏幕与测试用户**
   - 进入 **API 和服务 → OAuth 同意屏幕**，选择 **External（外部）** → 填写应用名称（如 `Personal Workbench`）。
   - 在 **测试用户（Test users）** 中添加 你用于工作台的 Google 账号。

3. **创建桌面应用客户端密钥并保存**
   - 进入 **API 和服务 → 凭据（Credentials） → 创建凭据 → OAuth 客户端 ID**。
   - 应用类型选择 **桌面应用（Desktop app）**，创建后点击 **下载 JSON**。
   - 将下载的文件重命名并放入：
     ```text
     %USERPROFILE%\.gtasks\client_secret.json
     ```

4. **在本机授权**
   - 从工作台目录运行 `python scripts/gtasks_cli.py auth login`，在浏览器确认所用账号及授权范围。
