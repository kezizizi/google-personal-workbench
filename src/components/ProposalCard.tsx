import { useState } from "react";
import type { AssistantProposal } from "@/lib/apiTypes";
import { Badge, Button, Input, Textarea } from "@/components/ui";
import { Field, Notice } from "./shared";

const labels: Record<string, string> = {
  add_progress: "追加进展", status: "状态", name: "名称", title: "名称", goal: "目标", background: "背景", content: "记忆内容",
  start_at: "开始时间", end_at: "结束时间", due_at: "截止时间", location: "地点", notes: "备注", kind: "类型", category: "分类",
};
const toolNames: Record<string, string> = {
  update_card: "修改行动卡", upsert_schedule: "日程", save_memory: "写入记忆", refresh_brief: "刷新简报", collect_wechat: "微信采集",
  create_entry: "新建日程", create_card: "新建行动卡", inbox_batch: "整理收件箱",
};
/** 能在卡片里直接改的字段：文字型参数（编号类不改）。 */
const editable = (proposal: AssistantProposal) => Object.entries(proposal.arguments)
  .filter(([key, value]) => typeof value === "string" && labels[key]) as [string, string][];

/** 助手提议卡：写明改什么、为什么，用户应用、修改后应用或不要。命令面板与收件箱共用。 */
export function ProposalCard({ proposal, busy, error, apply, dismiss }: {
  proposal: AssistantProposal; busy: boolean; error?: string;
  apply: (args?: Record<string, unknown>) => void; dismiss: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const fields = editable(proposal);
  const pending = proposal.state === "pending";
  const shown = error || proposal.error;
  return <section aria-label={`提议：${proposal.summary}`} className="grid gap-2 rounded-md border border-hairline bg-card p-3">
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div className="min-w-0 break-words text-sm font-semibold">{proposal.summary}</div>
      <div className="flex flex-wrap gap-1">
        <Badge tone="attention">{toolNames[proposal.tool] || proposal.tool}</Badge>
        {!pending && <Badge tone={proposal.state === "applied" ? "success" : "neutral"}>{proposal.state === "applied" ? "已应用" : "已拒绝"}</Badge>}
      </div>
    </div>
    {proposal.reason && <p className="text-xs text-ink-muted">理由：{proposal.reason}</p>}
    {shown && pending && <Notice error>{shown}</Notice>}
    {pending && editing && <div className="grid gap-2">
      {fields.map(([key, value]) => <Field key={key} label={labels[key]}>
        {value.length > 40 || key === "content" || key === "add_progress"
          ? <Textarea rows={2} aria-label={labels[key]} value={draft[key] ?? value} onChange={event => setDraft(current => ({ ...current, [key]: event.target.value }))} />
          : <Input aria-label={labels[key]} value={draft[key] ?? value} onChange={event => setDraft(current => ({ ...current, [key]: event.target.value }))} />}
      </Field>)}
    </div>}
    {pending && <div className="flex flex-wrap justify-end gap-2">
      <Button size="sm" variant="ghost" disabled={busy} onClick={dismiss}>不要</Button>
      {fields.length > 0 && <Button size="sm" variant="secondary" disabled={busy} onClick={() => {
        if (!editing) { setEditing(true); return; }
        apply({ ...proposal.arguments, ...draft });
      }}>{editing ? "应用修改" : "修改"}</Button>}
      {!editing && <Button size="sm" disabled={busy} onClick={() => apply()}>应用</Button>}
    </div>}
  </section>;
}
