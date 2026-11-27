# Google Tasks API v1 一次性授权指南（2 分钟完成）

> **目的**：让本地 `gtasks_cli.py` 与二期 Web 工作台直接读写 `gaozikai0506@gmail.com` 的全部 Google Tasks，实现「7 分类日历 + 全部 Tasks」完整联动。  
> **安全边界**：凭据与刷新令牌全部存放在 `C:\Users\gzk16\.gemini\antigravity\plugin_data\gtasks\`（工作区外），严禁提交进任何代码仓库或云端共享目录。

---

## 操作步骤

1. **开启 Google Tasks API**
   - 用任意 Google 账号登录 [Google Cloud Console](https://console.cloud.google.com/)，新建一个项目（例如 `Personal-Workbench`）。
   - 进入 **API 和服务 → 库（Library）**，搜索 **`Google Tasks API`** 并点击 **启用（Enable）**。

2. **配置 OAuth 同意屏幕与测试用户**
   - 进入 **API 和服务 → OAuth 同意屏幕**，选择 **External（外部）** → 填写应用名称（如 `Personal Workbench`）。
   - 在 **测试用户（Test users）** 中添加 **`gaozikai0506@gmail.com`**（发布状态保持「测试」即可，免审核、个人长期可用）。

3. **创建桌面应用客户端密钥并保存**
   - 进入 **API 和服务 → 凭据（Credentials） → 创建凭据 → OAuth 客户端 ID**。
   - 应用类型选择 **桌面应用（Desktop app）**，创建后点击 **下载 JSON**。
   - 将下载的文件重命名并放入：
     ```text
     C:\Users\gzk16\.gemini\antigravity\plugin_data\gtasks\client_secret.json
     ```

4. **告诉我「放好了」**
   - 我会运行 `gtasks_cli.py auth login` 生成授权链接，你用 `gaozikai0506@gmail.com` 点一下同意，以后即可自动刷新长期免登录使用。
