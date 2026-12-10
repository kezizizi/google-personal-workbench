import { useEffect, useRef, useState, type ReactNode } from "react";
import { AlertTriangle, BadgeCheck, Brain, CircleHelp, FileEdit, FlaskConical, GitBranch, MessageSquare, Play, RotateCcw, Send, Square, User, Wrench } from "lucide-react";
import { api } from "@/lib/api";
import type { AgentEvent, AgentRun, RunState } from "@/lib/apiTypes";
import { Badge, Button, Textarea } from "@/components/ui";
import { Notice, useAction } from "./shared";

const runStates: Record<RunState, { label: string; tone: "info" | "success" | "danger" | "attention" }> = {
  queued: { label: "排队中", tone: "attention" }, running: { label: "运行中", tone: "info" }, done: { label: "已完成", tone: "success" },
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

const assignmentStates: Record<string, string> = { queued: "排队中", done: "已完成", failed: "失败", interrupted: "已中断", running: "运行中" };

/** 一条助手事件的可读渲染：思考、工具调用、改动文件、测试、结论；分工事件可跳到分工的时间线。 */
export function EventRow({ event, openRun }: { event: AgentEvent; openRun?: (runId: string) => void }) {
  const size = 16;
  const openAssignment = event.run_id && openRun
    ? <Button size="sm" variant="ghost" className="h-auto px-1 py-0.5 text-xs" onClick={() => openRun(event.run_id!)}>查看分工时间线</Button> : null;
  switch (event.kind) {
    case "assignment_started": return <Row event={event} icon={<GitBranch size={size} />}
      label={`启动分工 · ${event.agent || "助手"}`}>
      <Text>{event.instruction}</Text>
      {!!event.step_ids?.length && <p className="text-xs text-muted-foreground">相关步骤：{event.step_ids.join("、")}</p>}
      {openAssignment}
    </Row>;
    case "assignment_ended": return <Row event={event} icon={<GitBranch size={size} />}
      tone={event.state === "done" ? "text-success" : event.state === "failed" ? "text-danger" : "text-attention"}
      label={`分工${assignmentStates[event.state || ""] || "结束"} · ${event.agent || "助手"}`}>
      {event.text && <Text>{event.text}</Text>}
      {openAssignment}
    </Row>;
    case "assignments_stopped": return <Row event={event} icon={<Square size={size} />} tone="text-attention" label="分工已自动停止">
      <Text>{event.text}</Text>
    </Row>;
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
    case "queued": return <Row event={event} icon={<AlertTriangle size={size} />} tone="text-attention" label="排队中"><Text>{event.text}</Text></Row>;
    case "error": return <Row event={event} icon={<AlertTriangle size={size} />} tone="text-danger" label="错误"><Text>{event.text}</Text></Row>;
    default: return null;
  }
}

export function RunTimeline({ run, events, reload, openRun }: {
  run: AgentRun; events: AgentEvent[]; reload: () => Promise<void>; openRun?: (runId: string) => void;
}) {
  const [draft, setDraft] = useState("");
  const action = useAction();
  const end = useRef<HTMLLIElement>(null);
  useEffect(() => { end.current?.scrollIntoView?.({ block: "nearest" }); }, [events.length]);
  const state = runStates[run.state];
  const canResume = run.state !== "running" && run.state !== "queued" && (!!run.native_session_id || !run.turn_index);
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
      <Badge tone={state.tone}>{state.label}{run.state === "queued" && run.queue_position ? ` · 第 ${run.queue_position} 位` : ""}</Badge>
      {run.isolated && <Badge>隔离工作区</Badge>}
      {run.plan_mode && <Badge>先出方案</Badge>}
      {run.role === "lead" && <Badge tone="info">主导 · {(run.team || []).join("、")}</Badge>}
      {run.role === "assignment" && <Badge tone="info">分工</Badge>}
      <span className="flex-1" />
      {(run.state === "running" || run.state === "queued") && <Button data-feature="DISPATCH-05.04" size="sm" variant="secondary" disabled={action.busy}
        onClick={() => action.run(async () => { await api.interruptRun(run.id); await reload(); })}><Square className="size-4" />{run.state === "queued" ? "取消排队" : "中断"}</Button>}
      {canResume && <Button data-feature="DISPATCH-05.04" size="sm" variant="secondary" disabled={action.busy}
        onClick={() => action.run(async () => { await api.resumeRun(run.id); await reload(); })}>
        {run.state === "interrupted" ? <Play className="size-4" /> : <RotateCcw className="size-4" />}
        {run.state === "interrupted" ? (run.restart_interrupted ? "恢复会话" : "继续") : "再来一轮"}</Button>}
    </header>
    {run.role === "assignment" && <div className="grid gap-1 rounded-md bg-muted p-2 text-sm">
      <p className="text-xs font-semibold text-muted-foreground">分工指令（同一派单，由主导助手启动）</p>
      <Text>{run.instruction}</Text>
      {run.parent_run_id && openRun && <Button data-feature="DISPATCH-05.05" size="sm" variant="ghost" className="justify-self-start" onClick={() => openRun(run.parent_run_id!)}>回到主导助手的时间线</Button>}
    </div>}
    <p className="min-w-0 truncate text-xs text-muted-foreground" title={run.workspace_dir}>{run.workspace_dir}</p>
    <p className="break-all text-xs text-ink-muted">派单编号 {run.dispatch_id || run.id}</p>
    {run.error && run.state !== "running" && <Notice error>{run.error}</Notice>}
    {action.error && <Notice error>{action.error}</Notice>}
    <ol data-feature="DISPATCH-05.05" aria-label="事件时间线" className="max-h-scroll min-w-0 divide-y divide-border overflow-auto">
      {events.map(event => <EventRow key={event.seq} event={event} openRun={openRun} />)}
      {!events.length && <li className="py-2 text-sm text-muted-foreground">等待助手的第一条事件…</li>}
      <li ref={end} aria-hidden />
    </ol>
    <form data-feature="DISPATCH-05.06" className="grid gap-2" onSubmit={event => { event.preventDefault(); void send(); }}>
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
