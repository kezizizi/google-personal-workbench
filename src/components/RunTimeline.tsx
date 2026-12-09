import { useEffect, useRef, useState, type ReactNode } from "react";
import { AlertTriangle, BadgeCheck, Brain, CircleHelp, FileEdit, FlaskConical, MessageSquare, Play, RotateCcw, Send, Square, User, Wrench } from "lucide-react";
import { api } from "@/lib/api";
import type { AgentEvent, AgentRun, RunState } from "@/lib/apiTypes";
import { Badge, Button, Textarea } from "@/components/ui";
import { Notice, useAction } from "./shared";

const runStates: Record<RunState, { label: string; tone: "info" | "success" | "danger" | "attention" }> = {
  running: { label: "运行中", tone: "info" }, done: { label: "已完成", tone: "success" },
  failed: { label: "失败", tone: "danger" }, interrupted: { label: "已中断", tone: "attention" },
};
const fileActions: Record<string, string> = { write: "新建/覆盖", edit: "修改", add: "新增", update: "修改", delete: "删除" };

function Row({ icon, label, tone, children, event }: { icon: ReactNode; label: string; tone?: string; children?: ReactNode; event: AgentEvent }) {
  return <li data-kind={event.kind} className="grid grid-cols-[1.25rem_1fr] gap-2 py-1.5 text-sm">
    <span className={`mt-0.5 ${tone || "text-muted-foreground"}`} aria-hidden>{icon}</span>
    <div className="min-w-0"><span className="text-xs font-semibold text-muted-foreground">{label}</span>{children}</div>
  </li>;
}

const Text = ({ children }: { children: ReactNode }) => <p className="whitespace-pre-wrap break-words">{children}</p>;

/** 一条助手事件的可读渲染：思考、工具调用、改动文件、测试、结论。 */
export function EventRow({ event }: { event: AgentEvent }) {
  const size = 16;
  switch (event.kind) {
    case "user_message": return <Row event={event} icon={<User size={size} />}
      label={event.prompt ? "派单提示词" : event.queued ? "你追加的话（排队中）" : "你"}>
      {event.prompt
        ? <details><summary className="cursor-pointer text-muted-foreground">展开提示词</summary><Text>{event.text}</Text></details>
        : <Text>{event.text}</Text>}
    </Row>;
    case "thinking": return <Row event={event} icon={<Brain size={size} />} label="思考">
      <details><summary className="cursor-pointer text-muted-foreground">{(event.text || "").slice(0, 60)}</summary><Text>{event.text}</Text></details>
    </Row>;
    case "message": return <Row event={event} icon={<MessageSquare size={size} />} label="助手"><Text>{event.text}</Text></Row>;
    case "tool_call": return event.summary || event.tool
      ? <Row event={event} icon={<Wrench size={size} />} label={`调用工具 · ${event.tool || ""}`}>
        {event.summary && <code className="block truncate text-xs" title={event.summary}>{event.summary}</code>}</Row>
      : null;
    case "tool_result": return event.ok === false
      ? <Row event={event} icon={<AlertTriangle size={size} />} tone="text-danger" label="工具返回失败"><Text>{event.text}</Text></Row> : null;
    case "file_change": return <Row event={event} icon={<FileEdit size={size} />} label={`改动文件 · ${fileActions[event.action || ""] || event.action || "修改"}`}>
      <ul className="grid gap-0.5">{(event.paths || []).map(path => <li key={path}><code className="text-xs">{path}</code></li>)}</ul>
    </Row>;
    case "test": return <Row event={event} icon={<FlaskConical size={size} />} tone={event.ok ? "text-success" : "text-danger"}
      label={`测试${event.ok ? "通过" : "未通过"}`}>
      <code className="block truncate text-xs" title={event.command}>{event.command}</code>
      {event.text && <details><summary className="cursor-pointer text-xs text-muted-foreground">输出</summary><Text>{event.text}</Text></details>}
    </Row>;
    case "question": return <Row event={event} icon={<CircleHelp size={size} />} tone="text-attention" label="助手向你提问"><Text>{event.text}</Text></Row>;
    case "turn_ended": return <Row event={event} icon={<BadgeCheck size={size} />}
      tone={event.interrupted ? "text-attention" : event.ok ? "text-success" : "text-danger"}
      label={event.interrupted ? "已中断" : event.ok ? "结论" : "本轮失败"}>{event.text && <Text>{event.text}</Text>}</Row>;
    case "error": return <Row event={event} icon={<AlertTriangle size={size} />} tone="text-danger" label="错误"><Text>{event.text}</Text></Row>;
    default: return null;
  }
}

export function RunTimeline({ run, events, reload }: { run: AgentRun; events: AgentEvent[]; reload: () => Promise<void> }) {
  const [draft, setDraft] = useState("");
  const action = useAction();
  const end = useRef<HTMLLIElement>(null);
  useEffect(() => { end.current?.scrollIntoView?.({ block: "nearest" }); }, [events.length]);
  const state = runStates[run.state];
  const canResume = run.state !== "running" && !!run.native_session_id;
  const send = () => action.run(async () => {
    const text = draft.trim();
    if (!text) return;
    await api.messageRun(run.id, text);
    setDraft("");
    await reload();
  });

  return <section className="grid min-w-0 gap-3 rounded-md border border-strong bg-card p-4" aria-label={`${run.agent} 运行时间线`}>
    <header className="flex flex-wrap items-center gap-2">
      <h2 className="text-base font-semibold">{run.agent} · 内置执行器</h2>
      <Badge tone={state.tone}>{state.label}</Badge>
      {run.plan_mode && <Badge>先出方案</Badge>}
      <span className="flex-1" />
      {run.state === "running" && <Button size="sm" variant="secondary" disabled={action.busy}
        onClick={() => action.run(async () => { await api.interruptRun(run.id); await reload(); })}><Square className="size-4" />中断</Button>}
      {canResume && <Button size="sm" variant="secondary" disabled={action.busy}
        onClick={() => action.run(async () => { await api.resumeRun(run.id); await reload(); })}>
        {run.state === "interrupted" ? <Play className="size-4" /> : <RotateCcw className="size-4" />}
        {run.state === "interrupted" ? "继续" : "再来一轮"}</Button>}
    </header>
    <p className="min-w-0 truncate text-xs text-muted-foreground" title={run.workspace_dir}>{run.workspace_dir}</p>
    {run.error && run.state !== "running" && <Notice error>{run.error}</Notice>}
    {action.error && <Notice error>{action.error}</Notice>}
    <ol aria-label="事件时间线" className="max-h-scroll min-w-0 divide-y divide-border overflow-auto">
      {events.map(event => <EventRow key={event.seq} event={event} />)}
      {!events.length && <li className="py-2 text-sm text-muted-foreground">等待助手的第一条事件…</li>}
      <li ref={end} aria-hidden />
    </ol>
    <form className="grid gap-2" onSubmit={event => { event.preventDefault(); void send(); }}>
      {run.awaiting_answer && <p className="text-sm text-attention">助手在等你回答，回答后它会继续。</p>}
      {run.pending_count > 0 && <p className="text-xs text-muted-foreground">有 {run.pending_count} 句话在排队，当前一轮结束后送达。</p>}
      <Textarea rows={2} aria-label="追加一句话" value={draft} onChange={event => setDraft(event.target.value)}
        placeholder={run.state === "running" ? (run.awaiting_answer ? "回答助手的提问" : "给运行中的助手补一句话") : "发一句话让助手接着做"} />
      <div className="flex justify-end">
        <Button type="submit" disabled={action.busy || !draft.trim() || (run.state !== "running" && !canResume)}><Send className="size-4" />发送</Button>
      </div>
    </form>
  </section>;
}
