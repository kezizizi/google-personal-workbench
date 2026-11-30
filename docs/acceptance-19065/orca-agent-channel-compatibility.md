# Orca Agent 通道兼容性验收报告

- 验收批次：反馈 19065 后续（设置页 Agent 名称重复 + Orca 本地直发兼容性）
- 分支：`kezizizi/wb-feedback-1202`
- 基线提交：`5ebb969bc11012e0107ecc3f95294b15a65dd5e5`
- 隔离预览：`http://127.0.0.1:18922/`（`WORKBENCH_MODE=test`、`WORKBENCH_PROFILE=private`，数据目录 `.workbench-test/18922/`，全部为合成数据）
- 本报告不含账号邮箱、OAuth 凭据、API Key 或聊天内容；只记录本地路径、Agent ID 与 Orca 回执字段。

## 0. 结论摘要

1. **Claude Code 与 Claude 在工作台里是同一个规范标识**：设置页已合并为单个“Claude”，旧设置中的 `Claude Code` 读取时自动归一，不丢勾选；没有删掉任何确实不同的后端执行器。
2. **Orca 直发能力改为运行时判定**：只有 Orca 自己通过 `orca agent installed --json` 报告可启动的 Agent 才允许“工作台 + Orca”组合；探测失败或桌面端未就绪一律显示“无法确认”，不会冒充可用。
3. 本机 Orca 报告可启动 `claude / codex / antigravity / dsh`；工作台审计映射已覆盖这四个，设置与派单页会给出逐个 Agent 的结论与替代渠道。
4. **canary 已打通**：从 18922 隔离 test-mode 工作台经 `POST /api/dispatch/orca` 实际拉起 Claude，Orca 返回结构化会话回执，会话回复 `CANARY-OK`，`/api/orca/dispatch-status` 返回 `state=done`。详见第 5 节。
5. 测试完成后 18922 已恢复“隔离实例禁止真派单”（再次 POST 返回 403），预览仍在运行。

## 1. UI Agent 名称去重

### 1.1 重复的根因

设置页（引导第 2 步与“设置 → 助手与分工”）的助手清单同时有 `Claude Code` 与 `Claude` 两个 chip，但工作台内部把两者都归一到同一个规范标识 `Claude`：

- `workbench/server.py` 的 `assistant_map`：`"Claude Code": "Claude"`；
- `workbench/static/onboarding.js` 的 `agentAlias`：`"Claude Code": "Claude"`；
- `workbench/static/app.js` 与派单历史里只出现 `Claude`。

因此两个入口在能力、路由、派单目标上完全等价，属于同一后端的两个显示名。

### 1.2 处理

- 展示层只保留一个“Claude”。`onboarding.PUBLIC_ASSISTANTS` 与前端 `assistants` 清单去掉了重复项。
- 新增 `onboarding.normalize_assistant_keys()`：读取旧 `settings.json` 时把 `Claude Code` 归一为 `Claude` 并去重；写回设置时同样归一，所以旧用户不需要手动改配置。
- 仍保留 `Claude Code` 的 CLI 探测入口（`AGENT_COMMANDS`），只影响“本机是否装了 claude 命令”的检测，不影响展示与派单。
- 没有合并或删除其它后端：`Gemini CLI`、`Codex CLI`、`Antigravity`、`DeepSeek`、`Cursor`、`Kimi` 仍是独立条目。

浏览器实测（18922，Edge headless）：`#settings-assistants` 共 7 个 chip，`Claude` 恰好 1 个，`Claude Code` 0 个。

## 2. 本机 Orca 实际暴露了什么

只读探测，不改配置、不启动 Agent：

| 命令 | 结果（脱敏摘要） |
| --- | --- |
| `orca --version` | `1.4.280` |
| `orca status --json` | `runtime.state=ready`、`reachable=true`（探测期间曾出现 `runtime_unavailable` / `runtime_timeout`，约十余分钟后恢复） |
| `orca agent installed --json` | `claude`、`codex`、`antigravity`（default）、`dsh` |
| `orca agent launch --help` | 支持 `--agent <id>`、`--worktree <selector>`、`--prompt`、`--model`、`--effort`、`--surface chat|terminal` |

**关键区分**：`orca agent-context --json` 是给 bot 的命令目录/Provider 上下文，列出 Claude、Gemini 等 Provider 只代表网关或工具里“提到过”，**不代表本机有可启动的 Agent 运行器**。本报告只把 `orca agent installed --json` 的返回当作“Orca 可发现/可启动”的证据。

## 3. 工作台 /api/dispatch/orca 发送链审计

代码路径：`workbench/server.py` → `workbench/orca_service.send_orca_dispatch()`。

1. `POST /api/dispatch/orca`（`server.py`，测试实例另有路由白名单与 403 闸门）。
2. 提示词非空、长度 ≤ 25,000。
3. 找到 Orca CLI；解析 `project_id` 与 `workspace_dir`，只读检测 Git 仓库/普通目录。
4. `resolve_orca_target_agent()`：主导 Agent 必须落在工作台审计映射 `ORCA_AGENT_ID_MAP` 内，否则 400 并列出可选项（不会静默改拉其它 Agent）。
5. 模型/强度校验；DeepSeek Harness 另走 `model_providers` 映射。
6. `_ensure_orca_runtime()`：`orca status --json`，必要时 `orca open --json` 并轮询。
7. **本轮新增**：`get_orca_agent_compat(force=True)` 调 `orca agent installed --json`；只有 `state=available` 才继续。
   - 未安装/未列出 → 400，说明哪个 Agent 不可直发及替代渠道；
   - 探测失败 → 503，“无法确认”，不启动任何 Agent；
   - 响应体带 `agent_compat`，便于前端就地展示。
8. `_ensure_workspace_registered()`：`orca worktree list --json`，找不到才 `orca repo add --kind git|folder`（普通目录不 `git init`、不拷贝）。
9. 启动：
   - 通用：`orca agent launch --agent <id> --worktree <selector> [--model --effort] --prompt … --focus --json`；
   - DeepSeek Harness：`orca terminal create --worktree … --command <dsh_dispatch.py>`，以终端句柄作为回执。
10. 成功回执：`dispatch_id`、`session_handle`、`outcome_kind`、`prompt_delivery`、`launch_receipt`；派单历史写入 `orca_session_id`、`orca_outcome_kind`、`orca_prompt_outcome`、`orca_receipt`、`test_canary`。
11. 失败回报：Orca 的 `error.message` 原样并入 500/400 文案；UI toast 展示；失败不写“成功”历史。
12. 读回：`/api/orca/dispatch-status` 用 `orca agent list --json` 找会话；终端类再 `orca terminal read`。

**结论**：该链路不是“只生成提示词”，而是有可审计的启动回执与结果读回；**但“Orca 命令本身能启动”与“工作台链路已通”必须分开看**，所以本轮用第 5 节的 canary 验证后者。

## 4. 兼容矩阵

“本机”列只描述当前这台机器在验收时的状态；“产品通用”列描述代码对所有安装的行为。两者分开看。

| UI 名称 | 规范内部标识 | Orca 可发现（本机） | 工作台已接直发映射 | 本机 canary | 本机能力证据 | 其它可用渠道 | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Antigravity | Antigravity → `antigravity` | 是（default） | 是 | 未单独执行 | `agent installed` 列出 `antigravity` | 本机聊天框 / Pachat | 本机可直发 |
| Codex | Codex → `codex` | 是 | 是 | 未单独执行 | `agent installed` 列出 `codex` | 本机聊天框 / Pachat | 本机可直发 |
| DeepSeek | DeepSeek → `dsh` | 是 | 是（终端通道） | 未单独执行 | `agent installed` 列出 `dsh` | 本机聊天框 / Pachat | 本机可直发 |
| Claude | Claude → `claude`（原 `Claude Code` 入口合并于此） | 是 | 是（本轮新增） | **是**：`DSP-3485717` → `CANARY-OK` | `agent installed` 列出 `claude`；结构化会话回执 | 本机聊天框 / Pachat | 本机可直发（链路已验证） |
| Gemini | Gemini | 否 | 否 | — | `agent installed` 未列出 `gemini` | 本机聊天框 / 复制任务包 / Pachat | 不可直发（工作台未接入） |
| Cursor | Cursor | 否 | 否 | — | `agent installed` 未列出 `cursor` | 本机聊天框 / 复制任务包 | 不可直发 |
| Kimi | Kimi | 否 | 否 | — | 同上 | 复制任务包 / Pachat | 不可直发 |
| WorkBuddy | WorkBuddy | 否 | 否 | — | 同上 | 本机聊天框 | 不可直发 |
| ChatGPT | ChatGPT | 否 | 否 | — | 同上 | 复制任务包 / Pachat | 不可直发 |
| Muse | Muse | 否 | 否 | — | 同上 | 复制任务包 / Pachat | 不可直发 |

产品通用行为：

- 有映射的 Agent（Codex / Antigravity / DeepSeek / Claude）在任意机器上都按 `orca agent installed` 的运行时结果决定可用性；没装、没登录、运行器缺失都会落到“不可直发”，探测失败落到“无法确认”。
- 没有映射的 Agent 永远显示“未接入直发”，不会因为 Provider 出现在别处而被误标为可用。
- 运行时状态带 120 秒缓存，设置页“重新检测”与派单页“重新检测”可强制刷新。

## 5. Canary 证据（真实派单）

### 5.1 环境与安全边界

- 实例：`http://127.0.0.1:18922/`，`WORKBENCH_MODE=test`、`WORKBENCH_PROFILE=private`。
- 仅显式设置 `WORKBENCH_TEST_ORCA_CANARY=1` 时才允许 test-mode 真派单，且 `workspace_dir` 必须位于本 worktree 的 `.workbench-test/` 内；否则仍是 403。
- canary 工作区：`.workbench-test/18922/orca-canary-workspace/`（空目录，以 `--kind folder` 注册）。
- 提示词：要求只回复一行 `CANARY-OK`，禁止读写文件、禁止访问项目/卡片/Google/外部数据。
- 只启动 Claude 一个 Agent；未批量 launch 其它 Agent。

### 5.2 回执

请求：`POST /api/dispatch/orca`，`lead_agent=Claude`、`agents=["Claude"]`，无模型/强度。

响应（节选）：

~~~json
{
  "ok": true,
  "dispatch_id": "DSP-3485717",
  "agent": "Claude",
  "orca_agent_id": "claude",
  "session_handle": "structured-agent-session-c84064eb-fccc-4d80-b1d4-cc89a571f2e8",
  "outcome_kind": "structured",
  "prompt_delivery": {"delivery": "submit", "outcome": "journaled", "messageId": "…"},
  "launch_receipt": {
    "mode": "structured",
    "preferred": "structured",
    "reason": "user_default",
    "detail": "Started a structured chat session, the default for new agent tabs in your settings."
  },
  "test_canary": true
}
~~~

读回：`GET /api/orca/dispatch-status?project_id=CARD-ORCA-COMPAT&dispatch_id=DSP-3485717`

~~~json
{"ok": true, "kind": "structured", "state": "done", "prompt_outcome": "journaled", "output": "CANARY-OK", "warning": ""}
~~~

派单历史 `.workbench-test/18922/05_dispatch_logs/dispatch_history.jsonl` 记录了同一 `dispatch_id`、`group_id`、`orca_outcome_kind=structured`、`orca_prompt_outcome=journaled`、`orca_receipt`、`test_canary=true`。

另在临时实例 18933 上先跑过一次同链路 canary（`DSP-3366482`，会话 `28d942a3-…`，`state=done`、`output=CANARY-OK`），用于确认 18922 结果可复现；该临时实例已停止并清理。

### 5.3 失败与“无法确认”路径的实测

- 验收期间 Orca 桌面端运行时一度不可达（`runtime_unavailable` / `runtime_timeout`）。此时兼容矩阵对 Codex/Antigravity/DeepSeek/Claude 全部显示“无法确认”，派单页提示“当前没有可由 Orca 直发的 Agent”，发送按钮禁用——没有把未知状态说成可用。
- 首次 canary 尝试在 `orca repo add` 超时处失败，接口如实返回 500“Orca 注册工作区失败：command timed out after 20s”，未启动任何 Agent；修复注册后重试成功。
- 工作区尚未真正登记时曾返回 `selector_not_found`，接口 500 如实回报，未静默改拉其它 Agent。

### 5.4 canary 之后

- 18922 已重启为**不带** `WORKBENCH_TEST_ORCA_CANARY` 的隔离模式；再次 POST 返回 `403 隔离测试实例禁用 Orca 派单`（已实测）。
- 两个 canary 会话已随工作区关闭（`orca terminal close --worktree … --all` 返回 `retiredSurfaces=true`，再次按句柄关闭提示 `terminal_handle_stale`）；Orca 仍保留两条 `state=done` 的会话历史，没有运行中的进程。两个临时 folder workspace 已从 Orca 侧栏隐藏。
- Orca 1.4.280 的 CLI 没有“删除 folder project”的命令（`worktree rm` 返回“Cannot delete the project root workspace”），因此这两条注册记录仍以隐藏状态留在 Orca 仓库列表里；它们指向空的合成目录，不影响任何真实项目。
- `.workbench-test/18933` 已删除；其中空的 canary 目录当时被 Orca 文件监听占用，残留一个空目录，属 gitignore 范围。

## 6. UI 行为（本轮实现）

- **设置 → 助手与分工**：Claude 只出现一次；下方新增一行提示，列出已选但“Orca 直发不可用”的助手及原因。
- **设置 → 连接 Orca**：显示“当前可由 Orca 直发：…”，并逐项列出每个已接入 Agent 的状态（Orca 可直发 / 不可直发 / 无法确认 / 未接入）与原因。
- **派单 → 执行 Agent**：切到“Orca 本地直发”时，不可直发的 chip 变虚线并标注状态，点击会弹出原因而不是选中；已选但不可用的会被移出并提示“仍可用本机聊天框派单”。浏览器实测：在默认通道同时选 Claude 与 Gemini 后切到 Orca，只保留 Codex/Claude，Gemini 变为“未接入”且未选中。
- **派单提示条**：说明 Orca 可直接唤起哪些 Agent、其它 Agent 走本机聊天框/Pachat，并提供“重新检测”。
- **发送按钮**：没有可用目标时禁用并带 reason tooltip；服务端同样二次校验，前后端不会给出不一致的“可用”。
- 其它渠道（本机 Agent 聊天框、Pachat、复制任务包）保持不变，不因 Orca 不可用而被移除。

截图（合成数据）：

- `docs/acceptance-19065/orca-agent-compat-settings.png`
- `docs/acceptance-19065/orca-agent-compat-dispatch.png`

## 7. 回归检查

- `python -m py_compile workbench/*.py`：通过。
- `node --check workbench/static/{app,onboarding,action_canvas}.js`：通过。
- DOM ID 对照（app.js 使用的 153 个 id 均存在于 index.html）：通过。
- 新增 `workbench/tests/orca_agent_compat_test.py`：覆盖旧值归一、四个 Agent 的可用/不可用/无法确认/未接入、派单闸门、test-mode canary 边界、启动命令拼装；输出 `ORCA_AGENT_COMPAT_TEST_OK`。
- 新增 `workbench/tests/orca_agent_compat_browser_test.py`：Edge headless 复核设置页去重、兼容矩阵、派单提示与按钮状态，控制台错误 0。

## 8. 未解决与限制

1. 只有 Claude 做了真实 canary；Codex / Antigravity / DeepSeek 只依据 `agent installed` 与同一条通用 `orca agent launch` 链推断，未逐个启动，以避免多余的会话与账号消耗。
2. Claude 的 canary 是本机账号/本机运行器的结果，不能替代其它机器的运行时检测；产品侧仍以 `orca agent installed` 为准。
3. Antigravity 的 `--surface chat`、DeepSeek 的 `orca terminal create` 分支本轮未单独 canary。
4. 18922 预览里保留了一张合成卡片 `CARD-ORCA-COMPAT` 及其派单历史，用于复核；它不是个人数据。
5. Orca 侧两条隐藏的临时 folder project 注册记录与两条 done 状态的 canary 会话历史无法用 CLI 删除，需要时可在 Orca 图形界面里手动清理。
