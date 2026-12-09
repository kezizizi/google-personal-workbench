# 助手命令行与采集器能力探针（工单 #30）

本报告只记录本机实测结果与源码阅读结论，供工单 21、22、30、33 使用。所有试跑都在临时空目录里进行，未改写任何助手的全局配置，未运行真实微信采集，未记录真实账号、会话名或个人路径。

实测版本：`agy 1.5.26`、`dsh 0.2.2-rc.5`、`codex-cli 0.174.0`、`Claude Code 2.1.332`、`wechat-cli 0.2.4`（Python 包）。

## 结论速览

| 验收项 | 结论 |
| :--- | :--- |
| agy、dsh 逐行 JSON 事件 | agy：`-p --output-format stream-json`，事件信封为 `{"event": ...}`；dsh：`--profile headless --json`，信封为 `{"type": ...}` |
| agy、dsh 临时 MCP 配置 | dsh：`--patch <yaml>` 的 `insert:` 条目，实测探针服务器被拉起；agy：print 模式没有参数，`--settings` 实测拒绝 `mcpServers`/`excludeTools`，改用 `agy acp --stdio` 的 `session/new.mcpServers`，实测被拉起且不改配置 |
| agy、dsh 计划/只读与追加 | agy：`--mode plan`、`--sandbox`；`--input-format stream-json` 逐行一轮，或 `--conversation` 恢复。dsh：`--permission-mode read-only`；一次一个 task，用 `--session-id` 续接，无流式追加 |
| agy/Codex/Claude 作为模型来源 | Claude：`--tools=`（Windows 下空串会丢参数）、`--permission-mode plan`、`--strict-mcp-config`、`--resume`/流式输入；Codex：`--disable shell_tool`、`--sandbox read-only`、`exec resume`/`queue`；agy：无官方禁用工具的启动参数，需扩展或推迟 |
| 采集器发送者/是否本人 | 发送者有，但只是 `messages` 字符串里的文本前缀，没有独立字段；**没有“是否本人发出”字段**。可行替代见末节 |

## agy（Antigravity CLI）

### 结构化输出

```text
agy -p "<prompt>" --output-format stream-json --mode plan --sandbox --print-timeout 20s
```

- `--output-format`：`text`（默认）、`json`、`stream-json`。
- `--input-format stream-json`：从 stdin 读 NDJSON，每行跑一轮；必须同时用 `--output-format stream-json`。
- `--json-schema <schema>`：约束最终结果（stream-json 下只作用于最后一次 result）。
- 事件信封是 `{"event": ...}`，不是 Claude 的 `{"type": ...}`；错误同时走 stderr 的 `AGY_ERROR: {...}`。

实测事件样例（已裁剪路径、会话号与工具清单）：

```json
{"event":"init","conversation_id":"<id>","init":{"cwd":"<empty-dir>","tools":["ask_question","run_command","view_file","write_to_file","..."],"permission_mode":"always-proceed","expanded_commands":[{"name":"plan","type":"system"}]}}
{"event":"result","result":{"conversation_id":"<id>","status":"ERROR","response":"","error":"print timeout after 20s with the turn still in progress; the response is partial","duration_seconds":0,"num_turns":0,"usage":{"input_tokens":0,"output_tokens":0,"total_tokens":0},"finished_reason":"print_timeout"}}
```

本次 `init.tools` 共 60 项，包含 `run_command`、`view_file`、`write_to_file`、`replace_file_content`、`list_dir`、`grep_search`、`browser_*`、`invoke_subagent` 等。`--mode plan` 在 init 里体现为 `expanded_commands`，不会改变 `permission_mode`；我们带 `--dangerously-skip-permissions` 的试跑里它仍是 `always-proceed`，不带该 flag 时的默认值未实测。

**限制**：本机 print 模式在 20 秒内没有跑完一轮（超时退出码 3），只拿到 `init` 与 `result` 两类事件，没有拿到 assistant/tool 事件样例。同一时段 stderr 出现一条本机回环的 TLS handshake 日志，但超时的具体原因没有定位；参数本身可用，实现工单需要用一次成功的试跑补齐事件形状。

### 计划 / 只读

- `--mode plan`：计划模式；`--sandbox`：终端限制。
- 打印模式下两者可同时使用；`--print-timeout` 控制单轮上限，超时会返回部分输出并以非零码退出。

### 临时 MCP 配置

print 模式没有可用的临时 MCP 参数：

- `--mcp-config`、`--mcp-config-json`、`--mcp-servers`、`--config` 均实测为“flags provided but not defined”。
- `--settings` 只接受白名单内的 settings.json 键；实测 `{"mcpServers": ...}` 报 `unknown setting "mcpServers"`，`{"excludeTools": ...}` 报 `unknown setting "excludeTools"`。
- `agy mcp add` 会改写它自己的配置文件，违反“不改写配置”的要求，不采用。

可用路径是 **ACP**：

```text
agy acp --stdio
```

无人值守再按需加 `--dangerously-skip-permissions`；只读场景加 `--sandbox`。ACP 会话的 MCP 服务器在 `session/new` 里传，不在进程启动参数里传。

客户端先发 `initialize`，再发 `session/new`，把 MCP 服务器放进 `params.mcpServers`：

```json
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":1,"clientCapabilities":{"fs":{"readTextFile":false,"writeTextFile":false}},"clientInfo":{"name":"workbench","version":"0.0.1"}}}
{"jsonrpc":"2.0","id":2,"method":"session/new","params":{"cwd":"<empty-dir>","mcpServers":[{"name":"workbench","command":"<python>","args":["<mcp_server.py>"],"env":[]}]}}
```

实测返回：

```json
{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":1,"agentInfo":{"name":"Antigravity ACP Server","version":"1.5.26"},"agentCapabilities":{"loadSession":true,"sessionCapabilities":{"resume":{},"close":{},"load":{},"fork":{},"additionalDirectories":{}},"mcpCapabilities":{"http":true}}}}
{"jsonrpc":"2.0","id":2,"result":{"sessionId":"<id>","models":{"availableModels":["..."]}}}
```

用只在启动时写标记文件的探针 MCP 服务器验证：`session/new` 返回后标记文件出现，说明服务器确由本次会话拉起，agy 自身配置未被改写。ACP 的 `sessionCapabilities` 还提供 `resume`、`load`、`fork`，长会话和按轮恢复可以直接建在这条通道上。

### 运行中追加一句话

- 首选：`--input-format stream-json --output-format stream-json`，保持进程存活，逐行写 NDJSON，每行触发一轮。
- 备选：`--conversation <id>`（别名 `--resume`）或 `--continue` 恢复既有会话。

### 作为模型来源时禁用自带工具

没有找到官方启动参数能做到这一点：

- `--settings` 拒绝 `excludeTools`（实测）。
- `--mode plan` 只约束计划行为，init 里 60 个工具仍然全部暴露。
- 可用的近似组合是 `agy acp --stdio --sandbox` + 空工作目录 + 工作台侧提示词与工具白名单，但这不满足 ADR-0028 的“禁用自带文件与命令工具”硬要求。

建议在工单 21/22 里二选一：向上游确认是否有未公开的工具白名单机制，或把 agy 的“模型来源”能力后置；Codex 与 Claude Code 可以先落地。

## dsh（DeepSeek Harness）

### 结构化输出

```text
dsh --profile headless --json "<task>"
```

`--json` 把最终消息换成逐行 run 事件；事件信封是 `{"type": ...}`。实测样例（已裁剪会话号、路径与错误细节）：

```json
{"type":"session","sessionId":"<id>","cwd":"<empty-dir>"}
{"type":"status","phase":"turn_start","turn":1}
{"type":"status","phase":"step_start","turn":1,"step":1}
{"type":"status","phase":"step_end","turn":1,"step":1}
{"type":"status","phase":"turn_end","turn":1,"reason":{"kind":"error","error":{"code":"MISSING_CREDENTIAL","message":"<provider credential missing>"}}}
{"type":"final","sessionId":"<id>","reason":{"kind":"error","error":{"code":"MISSING_CREDENTIAL","message":"<provider credential missing>"}},"text":""}
```

本机 headless profile 的模型路由缺少凭据，试跑在 `turn_start` 后直接以 `MISSING_CREDENTIAL` 结束，没有真正调用模型；事件结构与退出行为已经拿到。

### 计划 / 只读

```text
dsh --profile headless --permission-mode read-only --approval-policy never "<task>"
```

`--dump-config` 显示内置三个预设：`read-only`（sandbox read-only + approval ask）、`workspace-write`、`danger-full-access`。`--approval-policy` 可把询问改成 `never`，适合无人值守。

### 临时 MCP 配置

```text
dsh --profile headless --patch <patch.yml> --json "<task>"
```

`--patch` 必须是 launcher 参数，放在 `--json` 等 app 参数之前。patch 文件用 `insert:` 增加条目：

```yaml
- insert:
    - id: workbench-mcp
      name: '@deepseek-ai/dsh-mcp-client'
      config:
        serverName: workbench
        transport: stdio
        command: '<python>'
        args: ['<mcp_server.py>']
```

验证方式与结果：

- `dsh --profile headless --patch <patch.yml> --dump-config` 的输出里出现该条目，字段完整。
- 用写标记文件的探针服务器试跑，标记文件出现，说明服务器确被拉起。
- 只改本次进程的组合配置，不写 profile 文件。

### 运行中追加与续接

- headless 一次只接受一个 task，没有流式 stdin 追加。
- 按轮续接：`--session-id <id>` 恢复既有 Session；未知 id 会直接报错。
- 因而“运行中补一句话”需要在工作台侧排队，等当前轮结束后用 `--session-id` 续接。

## Codex

### 结构化输出与会话

- `codex exec --json "<prompt>"`：stdout 逐行 JSONL；`--output-schema <file>` 约束最终 JSON；`--output-last-message <file>` 单独取最后一条。
- 按轮恢复：`codex exec resume <session-id> "<prompt>"`，或 `--last`。
- 运行中追加：`codex queue --thread <id> --message "<text>"`（可加 `--resume` 让本地 daemon 继续跑）。
- 隔离试跑：`--ephemeral` 不落 session 文件；`--ignore-user-config` 不读用户 `config.toml`（认证仍从 `CODEX_HOME` 取）。

### 计划 / 只读

Codex 没有 plan 模式，原生的只读等价物是：

```text
codex exec --sandbox read-only --skip-git-repo-check "<prompt>"
```

无人值守时 `codex exec` 本身非交互、不会停下来等审批；`-a never` 是交互式入口的参数，不用于 `exec`。

### 禁用自带文件与命令工具

```text
codex exec --ephemeral --ignore-user-config --sandbox read-only \
  --disable shell_tool --disable apps --disable browser_use --disable computer_use \
  "<prompt>"
```

- `codex features list` 中 `shell_tool` 是 stable 且默认开启；`--disable shell_tool` 被接受，`codex debug prompt-input` 输出里与 shell/命令执行相关的指令文本随之减少。
- Codex 的文件读写与命令执行主要经 shell 工具，禁用后自带执行入口应被移除；但 `apply_patch`、`view_image` 等是否仍有独立入口，本次没有跑到完整一轮来确认，实现工单应按规格用假助手程序核对最终工具列表。
- 再加空工作目录与 `read-only` 沙箱作纵深防御；`--ignore-user-config` 会跳过用户 `config.toml` 里配置的 MCP 与 apps（skills 是否仍加载未单独验证）。
- 未完成一整轮模型调用验证（本次试跑在模型调用阶段长时间未返回）。

### 临时 MCP 配置

不改 `config.toml`，用 `-c` 覆盖，值按 TOML 解析；Windows 路径用 TOML 单引号字面量最稳：

```text
codex exec --json --ephemeral --ignore-user-config --sandbox read-only \
  -c "mcp_servers.workbench.command='<python>'" \
  -c "mcp_servers.workbench.args=['<mcp_server.py>']" \
  "<prompt>"
```

## Claude Code

### 结构化输出与会话

```text
claude -p "<prompt>" --output-format stream-json --verbose --no-session-persistence
```

实测事件（已裁剪工具、技能、路径与会话号）：

```json
{"type":"system","subtype":"init","cwd":"<empty-dir>","session_id":"<id>","tools":["Bash","Read","Write","..."],"mcp_servers":[],"permissionMode":"plan"}
{"type":"assistant","message":{"role":"assistant","content":[{"type":"text","text":"<rate limit message>"}]},"session_id":"<id>"}
{"type":"result","is_error":true,"api_error_status":429,"num_turns":1,"result":"<rate limit message>"}
```

本机 5 小时额度已用满，试跑返回 429，没有拿到正常 assistant 内容；`system/init`、`assistant`、`result` 的信封与字段已确认。

- 长会话：`--input-format stream-json` + `--output-format stream-json` 保持一个进程；或按轮 `--resume <session-id>` / `--continue`，配合 `--session-id` 固定 ID。
- `--no-session-persistence` 适合一次性后台任务，不可恢复。

### 计划 / 只读

```text
claude -p "<prompt>" --permission-mode plan --tools=
```

`--permission-mode` 可选 `plan`、`manual`、`dontAsk` 等；`plan` 已在 init 事件里确认为 `permissionMode: "plan"`。

### 禁用自带工具与临时 MCP

- 禁用全部内置工具：`--tools=`。**Windows 下必须写成 `--tools=`**：`--tools ""` 会被参数解析当成缺参，实测报 `option '--tools <tools...>' argument missing`。写成 `--tools=` 后 init 事件里 `"tools":[]`，已实测。
- 也可用 `--disallowedTools <names>` 精确禁用，或 `--restricted` 去掉执行类工具。
- 临时 MCP：`--mcp-config <file-or-json> --strict-mcp-config`；实测探针服务器被拉起（标记文件出现），没有改写 Claude 配置。
- 作为模型来源时组合：`--tools= --strict-mcp-config --mcp-config <workbench-mcp.json> --permission-mode plan --no-session-persistence`，工作目录用 Data Dir 里的空目录。

## 采集器：wechat-cli 0.2.4

采集器调用的是 `wechat-cli sessions --format json` 和 `wechat-cli history <chat> --start-time ... --end-time ... --limit ... --format json`（见 `workbench/wechat_collect_query.py`）。以下结论来自 0.2.4 的已安装源码，未运行真实采集。

### 输出里有什么

`history --format json` 的顶层字段是：

```text
chat, username, is_group, count, offset, limit, start_time, end_time, type, messages, failures
```

- `messages` 是**字符串数组**，不是消息对象；每条形如 `[YYYY-MM-DD HH:MM] 发送者: 内容`，发送者解析不到时形如 `[YYYY-MM-DD HH:MM] 内容`（`wechat_cli/core/messages.py` 的 `_build_history_line`）。
- 发送者标签来自 `real_sender_id` 对应联系人显示名；群聊里回退到正文前缀，私聊里是对方或本人的显示名（`_resolve_sender_label`）。
- 因此：**发送者“有”，但只是文本前缀，没有独立的 `sender` 字段；没有 `is_self` 或等价的“是否本人发出”字段。**
- `sessions --format json` 和 `new-messages` 只在群聊最后一条消息上给 `sender`，同样没有 `is_self`。
- CLI 内部有 `get_self_username()`（`wechat_cli/core/contacts.py`），从账号目录名和联系人表推出本人 wxid，但它只用于解析显示名，不进入命令输出。

### 可行替代

1. **向上游扩展（推荐）**：`_build_history_line` 手上已经有 `real_sender_id` 和 `id_to_username`，把 `get_self_username()` 的结果与 `real_sender_id` 比较即可。建议新增 `items` 字段（每项 `time`、`sender`、`sender_username`、`is_self`、`text`），保留现有 `messages` 字符串兼容旧调用。工作台按新字段消费；这是一处小于 30 行的改动，可提 issue 或 PR。
2. **工作台侧只读适配器**：直接读 wechat-cli 已解密的 `message_*.db`，用 `real_sender_id` + `Name2Id` + 账号目录推断本人。能拿到准确值，但会复制它的解密与缓存逻辑，升级易碎，暂不推荐。
3. **文本启发式（仅作临时降级）**：私聊里把“发送者显示名 = 对方显示名”当作对方、其余当作本人；群聊里“无发送者前缀”多为本人或系统消息。遇到改名、重名、系统消息会误判，只能作为低置信度提示，不能写进身份档案或“是否本人”字段。

### 其他实测注意

- PowerShell 直接跑 `wechat-cli --help` 时中文帮助可能乱码，这是控制台编码问题；`--format json` 输出本身是 UTF-8。采集器已有的 `build_wechat_cli_env()` 会设置 `PYTHONUTF8=1` 与 `PYTHONIOENCODING=utf-8`，保持不变。
- `history` 没有 `--format jsonl`，也没有分页游标；采集器目前按 `limit` 取窗口内消息，长会话需要继续依赖 `limit` 截断策略。

## 对后续工单的直接建议

- **工单 21（MCP/回写）**：Claude 用 `--mcp-config` + `--strict-mcp-config`，Codex 用 `-c mcp_servers.*`，dsh 用 `--patch` 的 `insert:`，agy 走 ACP `session/new.mcpServers`；四条都不需要改写助手配置。
- **工单 22（内置执行器）**：事件解析器按厂商分开：Claude `{"type":...}`、agy `{"event":...}`、dsh `{"type":"session|status|turn_end|final"}`、Codex 用 `exec --json`。计划模式分别用 Claude `--permission-mode plan`、agy `--mode plan --sandbox`、Codex `--sandbox read-only`、dsh `--permission-mode read-only`。
- **模型来源（ADR-0028）**：Codex 与 Claude 可先做；agy 的“禁用自带工具”没有现成参数，先不做或先向上游确认。
- **工单 33（微信分析）**：在 wechat-cli 提供 `is_self`/`sender_username` 之前，分析输入只能拿到发送者显示名；身份感知逻辑需要把“是否本人”标为未知，不要用姓名猜。

## 未完成与风险

- agy print 模式未完成一轮（20 秒超时；同时段出现本机回环 TLS 日志，原因未定位），assistant/tool 事件形状未实测；ACP 只验证了握手与 MCP 注入，未验证 `session/prompt` 的流式事件。
- Claude 因 5 小时额度用满返回 429，未拿到正常回答；事件信封已确认。
- Codex `--disable shell_tool` 只验证了参数被接受与提示文本变化，未跑完一轮确认工具列表；dsh 因缺少模型凭据未真正出结果。
- wechat-cli 的结论来自源码而非真实 JSON 样本（按工单要求没有运行真实采集）；`is_self` 的缺失是确定结论，替代方案的改动量是估计值。
- 所有试跑可能消耗了少量订阅额度；没有写入任何助手全局配置。
