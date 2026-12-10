import { useState } from "react";
import type { IdentityChange, LearningSuggestion, ScopeRuleChange } from "@/lib/apiTypes";
import { Badge, Button, Input, Select } from "@/components/ui";
import { Notice } from "./shared";

const fieldNames = { names: "姓名/别名", roles: "角色", organizations: "所在组织", conversations: "会话角色" };
const actionNames = { collect: "采集", archive_only: "仅归档", exclude: "不采集" };
const scopeNames = { group: "群聊", private: "私聊", any: "全部会话" };
const matchNames = { keyword: "名称含", name: "名称等于", kind: "按类型" };

type Change = IdentityChange | ScopeRuleChange;

/** 一句话说明接受后会改什么。 */
function describe(suggestion: LearningSuggestion, change: Change): string {
  if (suggestion.kind === "identity") {
    const row = change as IdentityChange;
    return row.field === "conversations" ? `在「${row.conversation}」中你的角色：${row.role}` : `${fieldNames[row.field]}增加：${row.value}`;
  }
  const rule = change as ScopeRuleChange;
  return `${scopeNames[rule.scope]}${rule.match === "kind" ? "" : `，${matchNames[rule.match]}「${rule.value}」`}：${actionNames[rule.action]}`;
}

/** 收件箱里的学习建议：依据在前，接受前可以改，接受才写入身份档案或采集规则。 */
export function LearningSuggestionCard({ suggestion, busy, error, answer }: {
  suggestion: LearningSuggestion; busy: boolean; error?: string;
  answer: (command: "accept" | "dismiss", change?: Change) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [change, setChange] = useState<Change>(suggestion.change);
  const pending = suggestion.state === "suggested";
  const ready = suggestion.kind === "identity"
    ? ("value" in change ? !!change.value.trim() : !!(change as { conversation: string; role: string }).conversation.trim() && !!(change as { role: string }).role.trim())
    : (change as ScopeRuleChange).match === "kind" || !!(change as ScopeRuleChange).value.trim();
  const patch = (fields: Record<string, string>) => setChange(current => ({ ...current, ...fields }) as Change);
  return <section aria-label={`学习建议：${suggestion.reason || describe(suggestion, suggestion.change)}`} className="grid gap-2">
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div className="min-w-0 break-words font-semibold">{describe(suggestion, pending ? change : suggestion.change)}</div>
      <Badge>{suggestion.kind === "identity" ? "身份档案" : "采集范围"}</Badge>
    </div>
    {suggestion.reason && <p className="break-words text-sm text-ink-secondary">{suggestion.reason}</p>}
    <ul className="grid gap-1 text-xs text-muted-foreground" aria-label="依据">
      {suggestion.evidence.map(item => <li key={item.ref} className="break-words">依据：{item.text}</li>)}
    </ul>
    {editing && pending && <div className="flex flex-wrap gap-2">
      {suggestion.kind === "identity" ? ("value" in change
        ? <Input aria-label="内容" value={change.value} onChange={event => patch({ value: event.target.value })} />
        : <>
          <Input aria-label="会话名称" value={change.conversation} onChange={event => patch({ conversation: event.target.value })} />
          <Input aria-label="你的角色" value={change.role} onChange={event => patch({ role: event.target.value })} />
        </>)
        : <>
          {(change as ScopeRuleChange).match !== "kind" && <Input aria-label="匹配内容" value={(change as ScopeRuleChange).value}
            onChange={event => patch({ value: event.target.value })} />}
          <Select aria-label="范围" className="w-auto" value={(change as ScopeRuleChange).scope} onChange={event => patch({ scope: event.target.value })}>
            {Object.entries(scopeNames).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </Select>
          <Select aria-label="处理方式" className="w-auto" value={(change as ScopeRuleChange).action} onChange={event => patch({ action: event.target.value })}>
            {Object.entries(actionNames).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </Select>
        </>}
    </div>}
    {error && <Notice error>{error}</Notice>}
    {pending && <div className="flex flex-wrap justify-end gap-2">
      <Button size="sm" variant="secondary" disabled={busy} onClick={() => answer("dismiss")}>不要</Button>
      <Button size="sm" variant="secondary" disabled={busy} onClick={() => setEditing(value => !value)}>{editing ? "收起" : "修改"}</Button>
      <Button size="sm" disabled={busy || !ready} onClick={() => answer("accept", editing ? change : undefined)}>
        {editing ? "采用修改后的内容" : "采用"}</Button>
    </div>}
  </section>;
}
