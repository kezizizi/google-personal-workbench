# 谷歌个人工作台（Personal Workbench）总体方案与实施计划

> 创建日期：2026-11-23  
> 工作区：`e:\Kezi\9-vibecoding\谷歌个人工作台`

---

## 一、核心架构共识（已确认）

1. **推进节奏（渐进式双步走）**
   - **Phase 1**：统一用户画像采集与合并 + Google Drive 共享进度中枢 + 精简微信日报与 Google 日历联动链路。
   - **Phase 2**：自定义 Web 人机协同工作台 + 多 Agent 分层轻集成（具体布局与交互设计在 Phase 2 展开）。
2. **唯一事实源（SSOT）**
   - 所有个人画像、在推事务进度、微信增量归档与每日简报，全部统一沉淀在 **Google Drive**。
   - 通过 Antigravity 的 `gdrive` / `gcalendar` 插件及 Google API 进行读写，不依赖 Google Drive 桌面端同步盘。
3. **日程与待办收敛**
   - 彻底弃用滴答清单，脱离 WorkBuddy 的大包大揽，砍掉 `GitHub → Muse` 的冗余中转。
   - 日程管理唯一入口为 **Google 日历**。
4. **微信采集与消化链路**
   - 由本机独立轻量脚本定时调用 `wechat-cli` 按水位线增量拉取聊天记录。
   - **微信聊天记录不做脱敏处理**，直接上传至 Google Drive。
   - 统一由 **Gemini（Gemini Pro / Antigravity）** 读取最新微信记录，输出每日简报、刷新共享事务进度，并同步更新 Google 日历。
5. **多 Agent 统合（分层轻集成）**
   - **CLI / 本地工具优先**：目前无 OpenAI API 与 Gemini Pro API 密钥，有本地 CLI 能力的模型与工具通过 CLI 方式调度并回写 Google Drive。
   - **网页端会员 Agent（如 ChatGPT 网页端、Muse）**：通过 Google Drive 共享上下文 + 工作台一键生成「标准任务包」半自动交接，以及 Pachat 群聊协作，不搭虚拟机与脆弱后台爬虫。
   - **暂不纳入 Codex**（当前无法登录打开）。

---

## 二、Google Drive 共享中枢目录结构

```text
Google Drive/
└── Personal_Workbench/
    ├── 00_profile/
    │   ├── USER_PROFILE.md          # 统一用户画像（身份、习惯、任务偏好、Skills、Agent 分工）
    │   └── AGENT_ROUTING.md         # 各 Agent 能力边界与交接规范
    ├── 01_state/
    │   ├── ACTIVE_PROJECTS.json     # 机器可读的当前事务与进度（供 Web 工作台与各 Agent 读写）
    │   └── ACTIVE_PROJECTS.md       # 人类与大模型直读的近期进度总览（与 JSON 同步）
    ├── 02_inbox/
    │   └── wechat/                  # 纯脚本按天/窗口增量上传的微信聊天记录（不脱敏）
    ├── 03_daily_briefs/             # Gemini 产出的每日简报（YYYY-MM-DD.md）
    └── 04_handoff/                  # 跨 Agent 交接任务包与外部 Agent 产出归档
```

---

## 三、分阶段实施路线

### 前置准备（人工操作）
- 在 Antigravity 的 **Plugins Manager** 中连接并登录 `gdrive` 和 `gcalendar` 插件对应的 Google 账号。

### Phase 1-A：跨 Agent 统一用户画像采集与合并（当前阶段）
1. 制定统一的 6 维度用户画像采集模板（见 [PROFILE_COLLECTION_TEMPLATE.md](file:///C:/workspace/9-vibecoding/谷歌个人工作台/00_profile/PROFILE_COLLECTION_TEMPLATE.md)）。
2. 通过 Pachat 群「谷歌个人工作台搭建」（`27M_2z8U016qVOlf`）向 `@ChatGPT`、`@Muse`、`@WorkBuddy`、`@DeepSeek` 派发采集任务（暂不询问 Codex）。
3. 同步盘点本机已有 Skills（`wechat-todo-inspect`、`dangzhibu-*`、`yuanpei-jtfdy-monthly`、`cba-analyzer` 等）补充画像。
4. 回收各 Agent 返回结果，由 Antigravity 去重消歧，合并生成正式版 `USER_PROFILE.md`、`AGENT_ROUTING.md` 及初始 `ACTIVE_PROJECTS.md/.json`，上传至 Google Drive `Personal_Workbench/00_profile/` 与 `01_state/`。

### Phase 1-B：微信采集 → Gemini 日报与日历更新链路重构
1. 盘点现有 `wechat-todo-inspect` 的 `配置索引.md` 与 `监控名单.json`，确认 `wechat-cli` 路径、监控会话名单与水位线机制。
2. 抽离编写独立本地增量采集脚本（不经 WorkBuddy、不写滴答清单、不脱敏），上传至 Google Drive `02_inbox/wechat/`，配置 Windows 定时任务。
3. 建立 Gemini 每日消化流：读取 Drive 最新微信增量 + Google 日历近 7 天日程 + `ACTIVE_PROJECTS` → 产出简报写入 `03_daily_briefs/` → 刷新 `01_state/` 事务进度 → 更新 Google 日历。

### Phase 2：自定义 Web 人机协同工作台 + 多 Agent 轻集成
> 具体页面布局、交互方式与工作流细节在 Phase 1 跑通后再行细化探讨。
1. 搭建本地 Web 工作台，后端对接 Google Drive 与 Google Calendar。
2. 核心能力方向：事务进度看板、日程 × 进度联动视图、每日简报与状态签收、多 Agent 派单与结果回写（CLI 直调 + 网页端任务包半自动交接）。
