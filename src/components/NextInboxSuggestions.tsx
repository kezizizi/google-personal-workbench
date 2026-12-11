import { useState } from "react";
import type {
  AssistantProposal, BackfillStatus, CollectionScopeItem, IdentityChange, LearningSuggestion, PreferenceItem, PreferenceScope, ScopeRuleChange,
} from "@/lib/apiTypes";
import type { WechatRule } from "@/lib/model";
import { toolLabel } from "@/lib/nextInbox";
import { backfillStages, scopeChoices } from "./InboxQueue";
import { kindNames, scopeLabel, taskTypeOptions } from "./DispatchPreferences";
import { identityTooLong } from "./IdentityProfile";
import { InboxTag, NextField } from "./NextInboxParts";
import { NextButton, NextCheckbox, NextNotice, NextReason, NextSelect } from "./next-ui";

const proposalLabels: Record<string, string> = {
  add_progress: "追加进展", status: "状态", name: "名称", title: "名称", goal: "目标", background: "背景", content: "记忆内容",
  start_at: "开始时间", end_at: "结束时间", due_at: "截止时间", location: "地点", notes: "备注", kind: "类型", category: "分类",
  completion_criteria: "完成标准", prompt: "派单提示词",
};
const scopeNames = { group: "群聊", private: "私聊", any: "全部会话" };
const scopeActions = { collect: "采集并分析", archive_only: "仅归档", exclude: "不采集" };
const longFields = ["content", "add_progress", "prompt", "completion_criteria"];
const editable = (proposal: AssistantProposal) => Object.entries(proposal.arguments)
  .filter(([key, value]) => typeof value === "string" && proposalLabels[key]) as [string, string][];

/** 助手提议卡：写明改什么、为什么，用户应用、修改后应用或不要。 */
export function NextProposal({ proposal, busy, error, apply, dismiss }: {
  proposal: AssistantProposal; busy: boolean; error?: string; apply: (args?: Record<string, unknown>) => void; dismiss: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [identityDraft, setIdentityDraft] = useState<string>();
  const identity = proposal.tool === "save_identity_profile" && typeof proposal.arguments.text === "string" ? proposal.arguments.text : undefined;
  const identityText = identityDraft ?? identity;
  const fields = editable(proposal);
  const pending = proposal.state === "pending";
  const shown = error || proposal.error;
  return <section data-feature="INBOX-04.01" aria-label={`提议：${proposal.summary}`} className="next-inbox-stack">
    <div className="next-inbox-item-head">
      <div className="next-inbox-item-title">{proposal.summary}</div>
      <div className="next-inbox-tags">
        {proposal.tool !== "save_identity_profile" && <InboxTag>{toolLabel(proposal.tool)}</InboxTag>}
        {!pending && <InboxTag tone={proposal.state === "applied" ? "success" : "muted"}>{proposal.state === "applied" ? "已应用" : "已拒绝"}</InboxTag>}
      </div>
    </div>
    {proposal.reason && <p className="next-inbox-meta">理由：{proposal.reason}</p>}
    {proposal.tool === "propose_collection_scope" && Array.isArray(proposal.arguments.rules) &&
      <ul className="next-inbox-changes">{(proposal.arguments.rules as WechatRule[]).map((rule, index) =>
        <li key={index}>{scopeNames[rule.scope]}{rule.match === "kind" ? "" : ` · ${rule.match === "keyword" ? "关键词" : "名称"}「${rule.value}」`} · {scopeActions[rule.action]}</li>)}</ul>}
    {shown && pending && <NextNotice tone="danger">{shown}</NextNotice>}
    {identityText !== undefined && (pending
      ? <NextField label="身份档案（每次微信分析都会发给模型，请只写简短具体的身份）">
        <textarea rows={3} aria-label="身份档案" className="next-field-textarea" value={identityText} disabled={busy}
          onChange={event => setIdentityDraft(event.target.value)} />
        {identityTooLong(identityText) && <span role="alert" className="next-inbox-error-text">请缩短至 500 字以内</span>}
      </NextField>
      : <p className="next-inbox-body">{identity ?? identityText}</p>)}
    {pending && !editing && proposal.tool === "start_dispatch" && typeof proposal.arguments.prompt === "string" &&
      <details className="next-inbox-prompt"><summary>查看将发出的提示词</summary>
        <pre aria-label="派单提示词预览">{proposal.arguments.prompt}</pre></details>}
    {pending && editing && fields.length > 0 && <div className="next-inbox-edit">
      {fields.map(([key, value]) => <NextField key={key} label={proposalLabels[key]} className={value.length > 40 || longFields.includes(key) ? "next-inbox-wide" : undefined}>
        {value.length > 40 || longFields.includes(key)
          ? <textarea rows={2} aria-label={proposalLabels[key]} className="next-field-textarea" value={draft[key] ?? value}
            onChange={event => setDraft(current => ({ ...current, [key]: event.target.value }))} />
          : <input aria-label={proposalLabels[key]} className="next-field-input" value={draft[key] ?? value}
            onChange={event => setDraft(current => ({ ...current, [key]: event.target.value }))} />}
      </NextField>)}
    </div>}
    {pending && <div className="next-inbox-actions is-end">
      <NextButton size="sm" variant="ghost" disabled={busy} onClick={dismiss}>不要</NextButton>
      {editing && <NextButton size="sm" variant="ghost" disabled={busy} onClick={() => { setEditing(false); setDraft({}); }}>取消修改</NextButton>}
      {identityText === undefined && fields.length > 0 && <NextButton size="sm" disabled={busy} onClick={() => {
        if (!editing) { setEditing(true); return; }
        apply({ ...proposal.arguments, ...draft });
      }}>{editing ? "应用修改" : "修改"}</NextButton>}
      {!editing && <NextButton size="sm" variant="primary" disabled={busy || (identityText !== undefined && identityTooLong(identityText))}
        onClick={() => apply(identityDraft === undefined ? undefined : { ...proposal.arguments, text: identityDraft })}>
        {proposal.tool === "propose_collection_scope" ? "应用整组规则" : "应用"}</NextButton>}
    </div>}
  </section>;
}

const fieldNames = { names: "姓名/别名", roles: "角色", organizations: "所在组织", conversations: "会话角色" };
const actionNames = { collect: "采集", archive_only: "仅归档", exclude: "不采集" };
const matchNames = { keyword: "名称含", name: "名称等于", kind: "按类型" };
type Change = IdentityChange | ScopeRuleChange;

function describeChange(suggestion: LearningSuggestion, change: Change): string {
  if (suggestion.kind === "identity") {
    const row = change as IdentityChange;
    return "value" in row ? `${fieldNames[row.field]}增加：${row.value}`
      : `在「${(row as { conversation: string }).conversation}」中你的角色：${(row as { role: string }).role}`;
  }
  const rule = change as ScopeRuleChange;
  return `${scopeNames[rule.scope]}${rule.match === "kind" ? "" : `，${matchNames[rule.match]}「${rule.value}」`}：${actionNames[rule.action]}`;
}

/** 收件箱里的学习建议：依据在前，采用前可以改，采用才写入身份档案或采集规则。 */
export function NextLearningSuggestion({ suggestion, busy, error, answer }: {
  suggestion: LearningSuggestion; busy: boolean; error?: string; answer: (command: "accept" | "dismiss", change?: Change) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [change, setChange] = useState<Change>(suggestion.change);
  const pending = suggestion.state === "suggested";
  const ready = suggestion.kind === "identity"
    ? ("value" in change ? !!change.value.trim() : !!(change as unknown as { conversation: string; role: string }).conversation.trim() && !!(change as unknown as { role: string }).role.trim())
    : (change as ScopeRuleChange).match === "kind" || !!(change as ScopeRuleChange).value.trim();
  const changed = JSON.stringify(change) !== JSON.stringify(suggestion.change);
  const patch = (fields: Record<string, string>) => setChange(current => ({ ...current, ...fields }) as Change);
  const rule = change as ScopeRuleChange;
  const convo = change as unknown as { conversation: string; role: string };
  return <section data-feature="INBOX-04.02" aria-label={`学习建议：${suggestion.reason || describeChange(suggestion, suggestion.change)}`} className="next-inbox-stack">
    <div className="next-inbox-item-head">
      <div className="next-inbox-item-title">{describeChange(suggestion, pending ? change : suggestion.change)}</div>
      <div className="next-inbox-tags"><InboxTag>{suggestion.kind === "identity" ? "身份档案" : "采集范围"}</InboxTag></div>
    </div>
    {suggestion.reason && <p className="next-inbox-body">{suggestion.reason}</p>}
    <ul className="next-inbox-list" aria-label="依据">
      {suggestion.evidence.map(item => <li key={item.ref} className="next-inbox-meta">依据：{item.text}</li>)}
    </ul>
    {editing && pending && <div className="next-inbox-edit">
      {suggestion.kind === "identity" ? ("value" in change
        ? <NextField label="内容"><input aria-label="内容" className="next-field-input" value={change.value} onChange={event => patch({ value: event.target.value })} /></NextField>
        : <>
          <NextField label="会话名称"><input aria-label="会话名称" className="next-field-input" value={convo.conversation} onChange={event => patch({ conversation: event.target.value })} /></NextField>
          <NextField label="你的角色"><input aria-label="你的角色" className="next-field-input" value={convo.role} onChange={event => patch({ role: event.target.value })} /></NextField>
        </>)
        : <>
          {rule.match !== "kind" && <NextField label="匹配内容"><input aria-label="匹配内容" className="next-field-input" value={rule.value} onChange={event => patch({ value: event.target.value })} /></NextField>}
          <NextField label="范围"><NextSelect aria-label="范围" value={rule.scope} onChange={event => patch({ scope: event.target.value })}>
            {Object.entries(scopeNames).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </NextSelect></NextField>
          <NextField label="处理方式"><NextSelect aria-label="处理方式" value={rule.action} onChange={event => patch({ action: event.target.value })}>
            {Object.entries(actionNames).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </NextSelect></NextField>
        </>}
    </div>}
    {error && <NextNotice tone="danger">{error}</NextNotice>}
    {pending && <div className="next-inbox-actions is-end">
      <NextButton size="sm" variant="ghost" disabled={busy} onClick={() => answer("dismiss")}>不要</NextButton>
      <NextButton size="sm" disabled={busy} onClick={() => setEditing(value => !value)}>{editing ? "收起" : "修改"}</NextButton>
      <NextReason reason={!ready ? "请先填完必填内容" : undefined}>
        <NextButton size="sm" variant="primary" disabled={busy || !ready} onClick={() => answer("accept", JSON.stringify(change) !== JSON.stringify(suggestion.change) ? change : undefined)}>
          {changed ? "采用修改后的内容" : "采用"}</NextButton>
      </NextReason>
    </div>}
  </section>;
}

/** 派单偏好建议：范围（全局 / 分类 / 任务类型 / 执行助手）与内容，采用前可改。 */
export function NextPreference({ item, categories, agents, busy, error, answer }: {
  item: PreferenceItem; categories: string[]; agents: string[]; busy: boolean; error?: string;
  answer: (command: "accept" | "dismiss", edit?: { scope: PreferenceScope; content: string }) => void;
}) {
  const row = item.preference;
  const [editing, setEditing] = useState(false);
  const [scope, setScope] = useState<PreferenceScope>(row.scope);
  const [content, setContent] = useState(row.content);
  const changed = content !== row.content || scope.kind !== row.scope.kind || scope.value !== row.scope.value;
  const pending = row.state === "suggested";
  const ready = !!content.trim() && (scope.kind === "global" || !!scope.value);
  const options = scope.kind === "category" ? categories : scope.kind === "task_type" ? taskTypeOptions : agents;
  const reason = !content.trim() ? "偏好内容不能为空" : scope.kind !== "global" && !scope.value ? `请先选择${kindNames[scope.kind]}` : undefined;
  return <section data-feature="INBOX-04.03" aria-label={`派单偏好建议：${row.content}`} className="next-inbox-stack">
    <div className="next-inbox-item-head">
      <div className="next-inbox-item-title">{row.content}</div>
      <div className="next-inbox-tags"><InboxTag>{scopeLabel(row.scope)}</InboxTag></div>
    </div>
    {row.evidence && <p className="next-inbox-meta">依据：{row.evidence}</p>}
    {editing && <div className="next-inbox-edit">
      <NextField label="偏好范围"><NextSelect aria-label="偏好范围" value={scope.kind} onChange={event => setScope({ kind: event.target.value as PreferenceScope["kind"], value: "" })}>
        {Object.entries(kindNames).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </NextSelect></NextField>
      {scope.kind !== "global" && <NextField label={kindNames[scope.kind]}><NextSelect aria-label={kindNames[scope.kind]} value={scope.value} onChange={event => setScope({ ...scope, value: event.target.value })}>
        <option value="">请选择</option>
        {options.map(name => <option key={name} value={name}>{name}</option>)}
        {scope.value && !options.includes(scope.value) && <option value={scope.value}>{scope.value}</option>}
      </NextSelect></NextField>}
      <NextField label="偏好内容" className="next-inbox-wide"><textarea rows={2} aria-label="偏好内容" className="next-field-textarea" value={content}
        onChange={event => setContent(event.target.value)} /></NextField>
    </div>}
    {error && <NextNotice tone="danger">{error}</NextNotice>}
    {pending && <div className="next-inbox-actions is-end">
      <NextButton size="sm" variant="ghost" disabled={busy} onClick={() => answer("dismiss")}>不要</NextButton>
      <NextButton size="sm" disabled={busy} onClick={() => setEditing(value => !value)}>{editing ? "收起" : "修改"}</NextButton>
      <NextReason reason={ready ? undefined : reason}>
        <NextButton size="sm" variant="primary" disabled={busy || !ready} onClick={() => answer("accept", changed ? { scope, content } : undefined)}>
          {changed ? "采用修改后的偏好" : "采用"}</NextButton>
      </NextReason>
    </div>}
  </section>;
}

/** 派单回顾 / 学习回顾：一键触发，结果以新的建议条目出现在队列里。 */
export function NextReviewTrigger({ kind, title, busy, start }: { kind: "review" | "learning_review"; title: string; busy: boolean; start: () => void }) {
  const learning = kind === "learning_review";
  return <section data-feature="INBOX-04.04" aria-label={learning ? "学习回顾" : "派单回顾"} className="next-inbox-review">
    <div className="next-inbox-stack">
      <span className="next-inbox-item-title">{title}</span>
      <span className="next-inbox-meta">{learning
        ? "根据你确认或忽略候选的记录、忽略原因和你发给助手的话，给出档案或采集范围的修改建议；由你决定是否采用。"
        : "对比生成稿与发出稿、助手选择和结果，给出派单偏好建议；建议由你决定是否采用。"}</span>
    </div>
    <NextButton size="sm" variant="primary" disabled={busy} onClick={start}>{learning ? "开始分析" : "开始回顾"}</NextButton>
  </section>;
}

/** 新会话待确认：单个确认采集策略。 */
export function NextScopeItem({ item, selected, busy, toggle, decide }: {
  item: CollectionScopeItem; selected: boolean; busy: boolean; toggle: (checked: boolean) => void; decide: (action: "collect" | "archive_only" | "exclude") => void;
}) {
  const kind = item.kind === "group" ? "群聊" : "私聊";
  if (item.state === "handled") return <div className="next-inbox-stack" data-feature="INBOX-05.01">
    <div className="next-inbox-item-head">
      <span className="next-inbox-item-title">{item.title}</span>
      <div className="next-inbox-tags">
        <InboxTag tone={item.action === "collect" ? "success" : "muted"}>{scopeChoices.find(([value]) => value === item.action)?.[1] || "已处理"}</InboxTag>
        <InboxTag>{kind}</InboxTag>
      </div>
    </div>
    {item.reason && <p className="next-inbox-meta">{item.reason}</p>}
  </div>;
  return <div className="next-inbox-stack" data-feature="INBOX-05.01">
    <NextCheckbox label={<span className="next-inbox-item-title">{item.title}</span>} aria-label={item.title} checked={selected} onCheckedChange={toggle} />
    <p className="next-inbox-meta">{kind} · 消息已保存在本机。确认为“采集并分析”后，已经保存的消息会补分析；其他选择不会分析这些消息</p>
    <div className="next-inbox-actions">
      {scopeChoices.map(([value, label]) => <NextButton key={value} size="sm" disabled={busy} onClick={() => decide(value)}>{label}</NextButton>)}
    </div>
  </div>;
}

/** 新会话确认后补分析（ADR 0043）：等待数量 → 进度 → 结果；失败可重试。 */
export function NextBackfill({ status, busy, run }: { status: BackfillStatus; busy: boolean; run: (command: "start" | "dismiss") => void }) {
  const { job, last } = status;
  const running = job?.state === "running";
  const failed = !running && last && !last.ok;
  const skipped = (last?.skipped_old ?? status.skipped_old) ? `；另有 ${last?.skipped_old ?? status.skipped_old} 条超过 30 天，已跳过` : "";
  return <section data-feature="INBOX-05.02" aria-label="新会话补分析" aria-live="polite" className="next-inbox-backfill">
    {!!status.messages && <p className="next-inbox-item-title">已保存的 {status.messages} 条消息等待补分析</p>}
    {running && <p className="next-inbox-meta">{job?.progress && job.progress.total > 1 ? `第 ${Math.min(job.progress.completed + 1, job.progress.total)}/${job.progress.total} 批 · ` : ""}{backfillStages[job?.stage ?? ""] || "准备中"} · 已用 {job?.elapsed_seconds ?? 0} 秒</p>}
    {failed && <p className="next-inbox-meta">补分析失败：{last?.error || "未知原因"}。没有登记任何结果，消息仍在等待。</p>}
    {!running && last?.ok && <p className="next-inbox-meta">补分析完成：分析了 {last.messages ?? 0} 条消息，生成 {last.candidates ?? 0} 个候选{skipped}。结果已记入候选卡。</p>}
    {!running && !last?.ok && !failed && !!status.skipped_old && <p className="next-inbox-meta">另有 {status.skipped_old} 条超过 30 天的消息，将被跳过。</p>}
    {!running && <div className="next-inbox-actions">
      {!!status.messages && <NextButton size="sm" variant={failed ? "primary" : "secondary"} disabled={busy} onClick={() => run("start")}>{failed ? "重试补分析" : "开始补分析"}</NextButton>}
      {last && <NextButton size="sm" variant="ghost" disabled={busy} onClick={() => run("dismiss")}>知道了</NextButton>}
    </div>}
  </section>;
}
