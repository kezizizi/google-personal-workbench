import { useState } from "react";
import { api } from "@/lib/api";
import type { DiagnosticEvent, DiagnosticKind, DiagnosticResult } from "@/lib/apiTypes";
import { Badge, Button, Input, Select } from "@/components/ui";
import { Field, Notice, useAction } from "./shared";
import { runStates, stageNames } from "./WechatArchive";

const events: Record<string, string> = {
  session: "助手已连接", turn_started: "开始运行", turn_ended: "本轮结束", queued: "进入队列",
  message: "助手消息", user_message: "用户消息", thinking: "思考", tool_call: "调用工具",
  tool_result: "工具结果", file_change: "文件变更", test: "测试", question: "助手提问", error: "错误",
  assignment_started: "开始分工", assignment_ended: "分工结束", assignments_stopped: "分工已停止",
  orca_launch: "发送到 Orca", dispatch_recorded: "派单记录", activity: "卡片动态", collection_started: "开始采集",
  stage_started: "开始阶段", stage_finished: "阶段结束", stage_progress: "阶段进度",
  stage_snapshot: "阶段记录", collection_finished: "采集结束", artifacts_recorded: "写入归档",
};
const states = { ...runStates, queued: "排队中", done: "已完成", closed: "已结束",
  launched: "已发送", unknown: "待确认", expired: "已过期" } as Record<string, string>;
const actions: Record<string, string> = { started: "开始", ended: "结束", asked: "提问", answered: "回复",
  created: "创建", updated: "更新", deleted: "删除", assignment_started: "开始分工", assignment_ended: "分工结束" };

function DiagnosticEntry({ event }: { event: DiagnosticEvent }) {
  const state = event.state || event.outcome?.state;
  const activity = event.activity;
  const stage = stageNames[event.stage as keyof typeof stageNames];
  const error = event.error_detail || event.outcome?.error;
  const text = error || event.text || event.summary || event.skip_reason || activity?.summary
    || activity?.question || activity?.answer || event.outcome?.last_summary;
  return <li className="grid min-w-0 gap-1 py-3 text-sm">
    <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
      <span className="font-medium">{events[event.kind] || "其他事件"}
        {stage && ` · ${stage}`}{activity && actions[activity.action] && ` · ${actions[activity.action]}`}
        {state && ` · ${states[state] || "状态未知"}`}</span>
      {event.at && <time dateTime={event.at} className="text-xs tabular-nums text-ink-muted">{new Date(event.at).toLocaleString("zh-CN")}</time>}
    </div>
    {event.source_run_id && <p className="break-all text-xs text-ink-muted">{event.source_run_id}</p>}
    {event.progress && <p className="text-xs tabular-nums text-ink-secondary">已处理 {event.progress.completed} 项，共 {event.progress.total} 项
      {event.progress.failed > 0 && ` · 失败 ${event.progress.failed} 项`}</p>}
    {text && <p className={`whitespace-pre-wrap break-words ${error || event.kind === "error" ? "text-danger" : "text-ink-secondary"}`}>{text}</p>}
    <details className="min-w-0">
      <summary className="cursor-pointer text-xs text-ink-muted">查看详情</summary>
      <pre className="mt-1 whitespace-pre-wrap break-all rounded-md bg-fill p-2 text-xs">{JSON.stringify(event, null, 2)}</pre>
    </details>
  </li>;
}

export function DiagnosticsPanel() {
  const [kind, setKind] = useState<DiagnosticKind>("dispatch");
  const [id, setId] = useState("");
  const [result, setResult] = useState<DiagnosticResult>();
  const action = useAction();
  const label = kind === "dispatch" ? "派单编号" : "采集轮次编号";
  return <section className="grid min-w-0 gap-4" aria-label="诊断">
    <form className="grid gap-3 sm:grid-cols-[auto_minmax(0,1fr)_auto] sm:items-end" onSubmit={event => {
      event.preventDefault();
      if (!id.trim()) return;
      setResult(undefined);
      void action.run(async () => setResult(await api.diagnostics(kind, id.trim())));
    }}>
      <Field label="记录类型"><Select aria-label="记录类型" value={kind} disabled={action.busy} onChange={event => {
        void action.run(async () => {
          setKind(event.target.value === "collection" ? "collection" : "dispatch");
          setId("");
          setResult(undefined);
        });
      }}>
        <option value="dispatch">派单</option><option value="collection">微信采集</option>
      </Select></Field>
      <Field label={label}><Input value={id} maxLength={128} required disabled={action.busy} onChange={event => setId(event.target.value)} /></Field>
      <Button type="submit" disabled={action.busy || !id.trim()}>{action.busy ? "正在查询…" : "查询"}</Button>
    </form>
    {action.busy && <Notice>正在读取事件记录…</Notice>}
    {!action.busy && action.error && !result && <Notice error>{action.error}</Notice>}
    {result && <section className="surface-panel grid min-w-0 gap-3 p-4" aria-label="查询结果">
      <header className="grid gap-1">
        <h2 className="section-title">事件记录</h2>
        <p className="break-all text-xs tabular-nums text-ink-muted">{result.id}</p>
      </header>
      {result.kind === "collection" && <div>
        <Badge>{states[result.run.state] || "状态未知"}</Badge>
        {result.run.error && <p className="mt-1 break-words text-sm text-danger">{result.run.error}</p>}
      </div>}
      {result.kind === "dispatch" && result.runs.map(run => <div key={run.id} className="grid min-w-0 gap-1 text-sm">
        <div className="flex flex-wrap items-baseline gap-2">{run.agent || "助手"} <Badge>{states[run.state] || "状态未知"}</Badge>
          <span className="break-all text-xs text-ink-muted">{run.id}</span></div>
        {(run.error || run.conclusion) && <p className={`whitespace-pre-wrap break-words ${run.error ? "text-danger" : "text-ink-secondary"}`}>{run.error || run.conclusion}</p>}
      </div>)}
      {result.events.length ? <ol className="min-w-0 divide-y divide-hairline">
        {result.events.map((event, index) => <DiagnosticEntry key={event.seq ?? `event-${index}`} event={event} />)}
      </ol> : <Notice>该编号暂无事件记录。</Notice>}
    </section>}
  </section>;
}
