# 微信采集运行态接口

## 1. 请求与响应

`GET /api/wechat/collect/status?limit=10` 经过工作台现有本机访问检查，返回 JSON，响应带 `Cache-Control: no-store`。运行态位于当前安装的数据目录。请求只读。

省略 `limit` 时返回最近 10 条。有效值为正整数，大于 20 按 20 处理。空值、非正整数或重复参数返回 `400` 和 `{"ok":false,"error":"limit must be a positive integer"}`。未通过本机访问检查返回 `403`。

```json
{
  "ok": true,
  "watermark": {"end": "2026-12-02 11:37:14", "source": "file"},
  "active_runs": [
    {
      "run_id": "9f7ba8c769084eb6bd15e1fd31a039d0",
      "trigger": "manual",
      "state": "running",
      "stage": "analysis",
      "started_at": "2026-12-02T01:00:00.000+00:00",
      "finished_at": null,
      "stage_started_at": "2026-12-02T01:00:09.000+00:00",
      "last_progress_at": "2026-12-02T01:00:27.000+00:00",
      "elapsed_seconds": 28,
      "artifact_paths": ["2026-12-02_010009_9f7ba8c769084eb6bd15e1fd31a039d0_wechat_raw.md"],
      "progress": {"unit": "chunks", "completed": 1, "total": 3, "failed": 0},
      "stages": [
        {"stage": "prepare", "state": "success", "started_at": "2026-12-02T01:00:00.000+00:00",
         "progress": null, "error_code": null, "error_detail": null},
        {"stage": "analysis", "state": "running", "started_at": "2026-12-02T01:00:09.000+00:00",
         "progress": {"unit": "chunks", "completed": 1, "total": 3, "failed": 0},
         "error_code": null, "error_detail": null}
      ],
      "error": null,
      "error_code": null,
      "error_detail": null
    }
  ],
  "last_run": null,
  "recent_runs": []
}
```

示例节选了阶段记录。实际 `stages` 按本轮执行顺序列出已开始的所有阶段。

| 字段 | 含义 |
| --- | --- |
| `watermark` | 当前增量起点。`end` 为采集电脑的本地时间，`source` 为 `file`（水位线文件）、`legacy_archive`（旧版分钟级归档）或 `unset`（尚未建立，`end` 为 `null`） |
| `active_runs` | 当前 `running` 或 `stalled` 的轮次，按开始时间倒序 |
| `last_run` | 最近结束轮次，等于 `recent_runs[0]`。暂无历史时为 `null` |
| `recent_runs` | 最多 N 条结束轮次（含 `interrupted`），按开始时间倒序 |
| `run_id` | 32 位十六进制轮次 ID。主归档、附件登记、候选与自动落地回执共享同一分钟级名前缀 |
| `trigger` | `scheduled`、`manual` 或 `cli` |
| `stage` | 当前或最后一个执行阶段 |
| `started_at`、`stage_started_at`、`last_progress_at` | 带 UTC 偏移的 ISO 8601 时间。阶段切换、计数更新和其他明确的执行进展会更新最后进展时间 |
| `elapsed_seconds` | 从开始到查询时间或终态的非负整数秒。进程失活时以最后一次进展时间估算结束时间 |
| `finished_at` | 活跃轮次为 `null`。终态为带 UTC 偏移的 ISO 8601 时间 |
| `artifact_paths` | 已落盘且通过校验的归档目录相对路径。白名单包括本轮的主归档 Markdown/JSON、附件索引、候选和自动落地回执 |
| `progress` | 当前或最后一个阶段的计数。分母确定时含 `unit`、`completed`、`total`、`failed`。失败项计入已处理数，分母未知时为 `null` |
| `stages` | 阶段摘要。每项包含 `stage`、`state`、`started_at`、`progress`、`error_code`、`error_detail` 和 `skip_reason`（阶段被跳过时的稳定原因码，未跳过为 `null`）。阶段状态支持 `running`、`success`、`partial`、`failed`、`skipped`、`interrupted` |
| `error_code`、`error_detail` | 稳定错误码与最多 240 字符的脱敏原因。无对应数据时为 `null`，旧 journal 也按此规则读取 |
| `error` | 优先展示最近一条具体阶段错误，缺少具体原因时使用阶段或中断摘要。路径、会话名、凭据和 traceback 从诊断文字中移除 |
| `outcomes` | 在支持的轮次中记录本机归档消息数、云端上传结果和水位线前后值 |

| 轮次状态 | 含义 |
| --- | --- |
| `running` | 持锁执行，当前阶段在进展期限内 |
| `stalled` | 执行进程尚未确认失活，当前阶段已超过进展期限。轮次仍可能继续，仍然持锁 |
| `success` | 本轮执行结束，适用阶段均未记录错误 |
| `partial` | 已获得可用归档或采集结果，部分会话、附件或自动后续步骤失败 |
| `failed` | 执行失败且未获得可用归档或采集结果 |
| `interrupted` | 轮次达到整轮超时，或轮次没有写入正常终态且执行进程已退出、PID 已复用或当前进程已退出该轮执行 |

## 2. 阶段与进度单位

| 阶段 | 操作 | 单位 | 无进展期限 |
| --- | --- | --- | --- |
| `prepare` | 读取配置、计算采集窗口 | — | 120 秒 |
| `discover` | 发现动态会话 | — | 300 秒 |
| `history` | 读取主归档会话历史 | `sessions` | 300 秒 |
| `archive` | 写入主归档 Markdown 和 JSON | — | 300 秒 |
| `attachments` | 读取附件信息并登记本地路径（不复制文件、不上传） | `sessions` | 300 秒 |
| `isolated` | 读取和写入隔离归档 | `sessions` | 300 秒 |
| `upload` | 将普通消息归档上传到用户配置的 Drive 目录 | — | 300 秒 |
| `binding` | 固定跳过：附件由用户手动勾选绑定 | — | 900 秒 |
| `watermark` | 按原有规则推进水位线 | — | 120 秒 |
| `analysis` | 分片分析并写入候选 | `chunks` | 按分片数给（`120 + 120 × 分片数` 秒），上限 3600 秒 |
| `apply` | 自动落地候选并写入回执 | `items` | 900 秒 |
| `brief` | 生成采集触发的简报 | — | 900 秒 |

## 3. 与现有接口的关系

- 界面通过 `POST /api/wechat/collect/start` 启动手动采集，拿到 `202` 和任务 ID 后轮询状态。任务 ID 同时是采集日志的轮次 ID。旧同步调用入口 `POST /api/wechat/collect` 和 `POST /api/collect/wechat` 继续提供完整执行响应。
- 异步入口的准入失败不在 HTTP 状态码上体现：开关关闭、工具路径无效或已有采集在跑时，`POST /api/wechat/collect/start` 仍返回 `202`，随后 `GET /api/wechat/jobs/<id>` 的回执里 `status` 为 `403`／`400`／`409`，`result.error_code` 为 `wechat_collect_disabled`／`wechat_cli_unavailable`／`wechat_collect_busy`。任务回执保留 3600 秒、最多 20 条，过期后该 GET 返回 `404`。
- 增量采集可传布尔值 `no_advance: true`，保留本轮归档和当前水位线。显式按天回补也保留水位线。初次手动增量默认回看 3 天，采集成功时建立水位线。新格式归档本身不作为增量起点。
- 在消息来源启用「仅按近期活跃会话采集」后，手动和定时采集都从微信最近会话中发现窗口内已启用类型的活跃会话。该选项暂停固定会话清单，仍按配置进行过滤和隔离归档。折叠群聊、公众号和服务号聚合入口不参与动态采集。
- 手动采集仍在采集器退出码为 0 时接后续流程。定时采集沿用部分失败时有消息落盘即可推进档位、按设置触发后续流程的行为。轮次状态覆盖自动后续步骤，因此 POST 成功也可能对应 `partial`。
- 附件阶段只登记文件名与本地路径：文件留在微信自己的下载目录（如 `D:\xwechat_files\...\msg\file\<月>\`），工作台不复制、不迁移、不上传（本机不留副本，云端也不传）。登记结果写进 `YYYY-MM-DD_HHMM_attachments.md` 与同名 `.json`，并由 `GET /api/attachments/candidates` 提供给卡片「参考原件」手动勾选；体积与后缀不再过滤，找不到路径或本地文件不存在只记原因、不进候选。
- 采集不再调用 LLM 自动绑定：`binding` 阶段固定记 `skipped`，`binding_summary` 为 `{enabled: false, mode: manual}`。读取某个会话附件历史失败仍只损失该会话的附件，原因记入 `attachment_warnings`，不阻塞水位线。
- 界面通过 `POST /api/wechat/analyze/start` 分析既有普通归档，从 `GET /api/wechat/jobs/<id>` 读取分片进度与结果。这项操作不启动采集。旧同步入口 `POST /api/wechat/analyze-proposals` 仍可直接取响应。
- 分片分析对每片显式关闭模型推理（OpenAI 兼容接口的 `reasoning_effort: "none"`），并只在这一类提取任务上生效。同一片内容实测：开着推理 51~288 秒、隐藏推理 token 1156~4804；关掉后 0.6~12 秒，候选条数与字段值不降。接口拒绝该字段时去掉它重试一次。分析结果里的 `input_chars` / `analyzed_chars` / `truncated` 说明本轮实际读了多少正文（上限 100000 字，只兜极端大包）。
- 分析一份既有归档前，会按会话规则把「仅归档」与「不采集」的会话正文整段剔除（名单取自 `wechat_rules.effective_rules`），并把它们的会话名从抬头那张扫描统计表里划掉；简报摘录走同一层保护。被剔除的会话名记在分析结果的 `excluded_sessions` 里，`GET /api/wechat/archive` 只回个数。归档这一层只有会话名、没有用户名，按 ID 或关键词写的规则判断不了，条数记在 `unresolved_off_model_rules` 里如实上报。这一层是给改造之前产出的归档兜底的：那些归档里仍然带着仅归档会话的正文，而按路径的保护挡不住文件内容。
- 分析按片数收紧自己的时间预算，但收紧只在分片期间有效：整条采集链上后面还有自动落地与简报，它们的额度不受一份归档的分析影响。
- 支持撤销的最新轮次在状态响应中带有 `watermark.undo_run_id`。 `POST /api/wechat/collect/undo-watermark` 在归档锁内核对当前水位线和轮次。
- `public` 运行时启动进程内微信定时调度。隔离测试模式跳过调度。独立 CLI 记录 `trigger="cli"`，执行采集器阶段。`<Data Dir>/config/wechat.json` 的 `enabled` 与 `cli_path` 优先，默认关闭。旧配置缺少对应字段时读取旧版 onboarding 的 `wechat` 开关与配置中的 `wechat_cli`。

## 4. 运行文件和锁

轮次用原子写入保存到 `RUNTIME_DIR/wechat-collect/<run_id>.json`。GET 使用 PID 与进程启动标识动态判断 `interrupted`。如果轮次属于当前进程，还会检查进程内的活跃轮次集合，即使终态落盘失败也能立即识别轮次已退出。阶段进展时间用于判断 `stalled`。下次拿到执行权时再把仍缺少终态的旧轮次补记为 `interrupted`。

手动、定时和 CLI 使用归档目录中的同一个 `.collector.lock`。锁由操作系统在句柄关闭或进程退出时释放，锁文件本身保留。阶段超期显示 `stalled`。30 分钟整轮期限覆盖自动后续步骤。整轮超时时终止活跃 CLI 进程树、记录 `interrupted` 并释放锁。已经落盘的产物保留。单条 CLI 调用也保留自己的超时，Drive 的目录查询、创建及上传各为 120 秒。

路径白名单以 `<Data Dir>/inbox/wechat` 为根。受保护子树、重解析点、绝对路径和隔离归档不会进入 `artifact_paths`。旧分钟级命名的归档仍可从现有归档读取入口访问。

本机归档就写在归档根目录下：主归档 `YYYY-MM-DD_HHMM_wechat_raw.md/json`，附件登记 `YYYY-MM-DD_HHMM_attachments.md/json`，仅归档会话写进各自的子目录（默认 `_archive_only`，沿用旧配置的会话保留原子目录名）。同一分钟内再有采集就追加 `-2`、`-3`，文件名保持分钟精度。

升级切换时先结束仍在运行的旧版采集脚本。旧版脚本使用锁文件存在性判断，升级后的脚本和工作台均使用操作系统锁。
