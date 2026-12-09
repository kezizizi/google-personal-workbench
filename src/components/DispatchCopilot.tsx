import { useEffect, useMemo, useState } from "react";
import { CircleHelp } from "lucide-react";
import { api } from "@/lib/api";
import type { AgentEvent, VerificationItem } from "@/lib/apiTypes";
import { useRuns } from "@/hooks/useRuns";
import { Badge, Button, Textarea } from "@/components/ui";
import { Notice, useAction } from "./shared";

/** 还没回答的助手提问：最后一个提问事件之后用户没有再说过话（助手问完后进程可能已结束）。 */
export function openQuestion(events: AgentEvent[]): string {
  for (let index = events.length - 1; index >= 0; index--) {
    if (events[index].kind === "user_message") return "";
    if (events[index].kind === "question") return events[index].text || "";
  }
  return "";
}

const stateLabel: Record<string, string> = { running: "运行中", done: "已结束", failed: "失败", interrupted: "已中断" };

/**
 * 派单副驾驶的派单栏（ADR 0027）：当前卡片最近一次派单的提问可以直接在这里回答并送达助手；
 * 派单结束后给出结论，并带用户逐条处理这次派单登记的待核验进展。
 */
export function DispatchCopilot({ cardId, refresh }: { cardId: string; refresh: () => Promise<void> }) {
  const [selected, setSelected] = useState("");
  const { runs, events, reload } = useRuns(selected);
  const run = useMemo(() => runs.filter(item => item.card_id === cardId)[0], [runs, cardId]);
  const [answer, setAnswer] = useState("");
  const [pending, setPending] = useState<VerificationItem[]>([]);
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const action = useAction();
  const question = run ? openQuestion(events) : "";
  const finished = !!run && run.state !== "running";
  const conclusion = useMemo(() => [...events].reverse().find(event => event.kind === "turn_ended")?.text || "", [events]);

  useEffect(() => { setSelected(run?.id ?? ""); }, [run?.id]);
  useEffect(() => {
    if (!run || !finished) { setPending([]); return; }
    let cancelled = false;
    api.inbox("pending", "verification").then(({ items }) => {
      if (!cancelled) setPending((items as VerificationItem[]).filter(item => item.verification.dispatch_id === run.id));
    }).catch(() => undefined);
    return () => { cancelled = true; };
  }, [run?.id, finished, run?.updated_at]);

  if (!run) return null;

  const reply = () => action.run(async () => {
    await api.messageRun(run.id, answer.trim());
    setAnswer("");
    await reload();
  });
  const settle = (item: VerificationItem, command: "confirm" | "return") => action.run(async () => {
    const reason = reasons[item.id]?.trim() || undefined;
    const [result] = (await api.inboxVerifications({ action: command, items: [
      { id: item.id, expected_revision: item.verification.revision, ...(command === "return" ? { reason } : {}) }] })).results;
    if (!result.ok) throw new Error(result.error || "处理失败");
    setPending(current => current.filter(row => row.id !== item.id));
    await refresh();
  });

  return <section aria-label="派单进展" className="grid gap-2 rounded-md border border-hairline bg-card p-3">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <span className="text-sm font-semibold">最近一次派单 · {run.agent}</span>
      <Badge tone={run.state === "failed" ? "attention" : run.state === "running" ? "success" : "neutral"}>{stateLabel[run.state] || run.state}</Badge>
    </div>
    {action.error && <Notice error>{action.error}</Notice>}
    {question && <div className="grid gap-2">
      <p className="flex items-start gap-1 text-sm text-attention"><CircleHelp className="mt-0.5 size-4 shrink-0" />助手问：{question}</p>
      <Textarea rows={2} aria-label="回答助手的提问" value={answer} onChange={event => setAnswer(event.target.value)} placeholder="回答会直接送到助手" />
      <Button size="sm" className="justify-self-end" disabled={action.busy || !answer.trim()} onClick={() => void reply()}>送达助手</Button>
    </div>}
    {finished && !question && <div className="grid gap-2" aria-label="派单结果">
      {run.error && <Notice error>{run.error}</Notice>}
      <p className="whitespace-pre-wrap break-words text-sm">{conclusion || "助手没有给出结论。"}</p>
      {pending.length > 0 ? <div className="grid gap-2">
        <span className="text-xs font-semibold text-ink-secondary">待核验进展（{pending.length}）：助手回写的内容确认后才会写进卡片</span>
        {pending.map(item => <div key={item.id} className="grid gap-1 rounded-md bg-secondary p-2">
          <p className="break-words text-sm">{item.title}</p>
          <Textarea rows={1} aria-label="退回原因" value={reasons[item.id] ?? ""} placeholder="退回时写明原因（可不填）"
            onChange={event => setReasons(current => ({ ...current, [item.id]: event.target.value }))} />
          <div className="flex justify-end gap-2">
            <Button size="sm" variant="ghost" disabled={action.busy} onClick={() => void settle(item, "return")}>退回</Button>
            <Button size="sm" disabled={action.busy} onClick={() => void settle(item, "confirm")}>确认</Button>
          </div>
        </div>)}
      </div> : <p className="text-xs text-ink-muted">这次派单没有待核验的进展。</p>}
    </div>}
  </section>;
}
