# 微信采集运行态接口

## 1. 请求与响应

`GET /api/wechat/collect/status?limit=10` 经过工作台现有本机访问检查，返回 JSON，响应带 `Cache-Control: no-store`。私用档和公开档使用同一契约，各自读取安装目录对应的运行态。请求只读。

省略 `limit` 时返回最近 10 条。有效值为正整数，大于 20 按 20 处理。空值、非正整数或重复参数返回 `400` 和 `{"ok":false,"error":"limit must be a positive integer"}`。未通过本机访问检查返回 `403`。

```json
{
  "ok": true,
  "active_runs": [
    {
      "run_id": "9f7ba8c769084eb6bd15e1fd31a039d0",
      "trigger": "manual",
      "state": "running",
      "stage": "analysis",
      "started_at": "2026-12-02T01:00:00.000+00:00",
      "stage_started_at": "2026-12-02T01:00:09.000+00:00",
      "last_progress_at": "2026-12-02T01:00:27.000+00:00",
      "elapsed_seconds": 28,
      "progress": {"unit": "chunks", "completed": 1, "total": 3, "failed": 0},
      "stages": [
        {"stage": "prepare", "state": "success", "started_at": "2026-12-02T01:00:00.000+00:00", "progress": null},
        {"stage": "analysis", "state": "running", "started_at": "2026-12-02T01:00:09.000+00:00",
         "progress": {"unit": "chunks", "completed": 1, "total": 3, "failed": 0}}
      ],
      "error": null
    }
  ],
  "last_run": null,
  "recent_runs": []
}
```

示例节选了阶段记录。实际 `stages` 按本轮执行顺序列出已开始的所有阶段。

| 字段 | 含义 |
| --- | --- |
| `active_runs` | 当前 `running` 或 `stalled` 的轮次，按开始时间倒序 |
| `last_run` | 最近结束轮次，等于 `recent_runs[0]`。暂无历史时为 `null` |
| `recent_runs` | 最多 N 条结束轮次（含 `interrupted`），按开始时间倒序 |
| `run_id` | 32 位十六进制轮次 ID，适合用作列表键。归档文件名和自动落地回执仍有各自的标识 |
| `trigger` | `scheduled`、`manual` 或 `cli` |
| `stage` | 当前或最后一个执行阶段 |
| `started_at`、`stage_started_at`、`last_progress_at` | 带 UTC 偏移的 ISO 8601 时间。阶段切换、计数更新和其他明确的执行进展会更新最后进展时间 |
| `elapsed_seconds` | 从开始到查询时间或终态的非负整数秒。进程失活时以最后一次进展时间估算结束时间 |
| `progress` | 当前或最后一个阶段的计数。分母确定时含 `unit`、`completed`、`total`、`failed`。失败项计入已处理数，分母未知时为 `null` |
| `stages` | 阶段摘要，每项含 `stage`、`state`、`started_at`、`progress`。阶段状态支持 `running`、`success`、`partial`、`failed`、`skipped`、`interrupted` |
| `error` | 固定阶段级错误摘要，最多 240 字符，无摘要时为 `null`。响应仅列出固定标签、时间及计数，PID、会话名、原文、文件路径和 traceback 均不返回 |

| 轮次状态 | 含义 |
| --- | --- |
| `running` | 持锁执行，当前阶段在进展期限内 |
| `stalled` | 执行进程尚未确认失活，当前阶段已超过进展期限。轮次仍可能继续，仍然持锁 |
| `success` | 本轮执行结束，适用阶段均未记录错误 |
| `partial` | 已获得可用归档或采集结果，部分会话、附件或自动后续步骤失败 |
| `failed` | 执行失败且未获得可用归档或采集结果 |
| `interrupted` | 轮次没有写入正常终态，且进程已退出、PID 已复用，或当前进程已退出该轮执行 |

## 2. 阶段与进度单位

| 阶段 | 操作 | 单位 | 无进展期限 |
| --- | --- | --- | --- |
| `prepare` | 读取配置、计算采集窗口 | — | 120 秒 |
| `discover` | 发现动态会话 | — | 300 秒 |
| `history` | 读取主归档会话历史 | `sessions` | 300 秒 |
| `archive` | 写入主归档 Markdown 和 JSON | — | 300 秒 |
| `attachments` | 读取附件信息并提取本地预览 | `sessions` | 300 秒 |
| `isolated` | 读取和写入隔离归档 | `sessions` | 300 秒 |
| `upload` | 按档位和配置上传归档与附件 | — | 300 秒 |
| `binding` | 执行附件自动绑定 | — | 900 秒 |
| `watermark` | 按原有规则推进水位线 | — | 120 秒 |
| `analysis` | 分片分析并写入候选 | `chunks` | 900 秒 |
| `apply` | 自动落地候选并写入回执 | `items` | 900 秒 |
| `brief` | 生成采集触发的简报 | — | 900 秒 |

## 3. 与现有接口的关系

- 手动采集仍调用 `POST /api/wechat/collect` 或 `POST /api/collect/wechat`。可在 POST 等待期间轮询 GET，用 `active_runs` 展示当前执行，用 `recent_runs` 展示历史。POST 的响应继续用于显示归档和自动落地回执。出现并发拒绝时直接读取已有轮次。
- 手动采集仍在采集器退出码为 0 时接后续流程。定时采集沿用部分失败时有消息落盘即可推进档位、按设置触发后续流程的行为。轮次状态覆盖自动后续步骤，因此 POST 成功也可能对应 `partial`。
- 用户随后单独调用 `POST /api/wechat/analyze-proposals` 时使用该请求自己的响应。该请求独立于采集运行态。
- 单一 `public` 运行时都会启动进程内微信定时调度，隔离测试模式跳过调度。独立 CLI 记录 `trigger="cli"`，执行采集器阶段。是否启用采集由 `<Data Dir>/config/wechat.json` 的 `enabled` 与 `cli_path` 决定，默认关闭；`WORKBENCH_PROFILE` 只作为一次性迁移输入。

## 4. 运行文件和锁

轮次用原子写入保存到 `RUNTIME_DIR/wechat-collect/<run_id>.json`。GET 使用 PID 与进程启动标识动态判断 `interrupted`。如果轮次属于当前进程，还会检查进程内的活跃轮次集合，即使终态落盘失败也能立即识别轮次已退出。阶段进展时间用于判断 `stalled`。下次拿到执行权时再把仍缺少终态的旧轮次补记为 `interrupted`。

手动、定时和 CLI 使用归档目录中的同一个 `.collector.lock`。锁由操作系统在句柄关闭或进程退出时释放，锁文件本身保留。超期状态只用于展示。Drive 的目录查询、创建及上传每次设置 120 秒超时，超时按对应操作失败处理。Windows 下超时时终止包装进程及其子进程树。

升级切换时先结束仍在运行的旧版采集脚本。旧版脚本使用锁文件存在性判断，升级后的脚本和工作台均使用操作系统锁。
