import { useState } from "react";
import { ExternalLink } from "lucide-react";
import type { CandidateItem, ImportCandidate, Landing, LandingAction, VerificationItem } from "@/lib/apiTypes";
import { cardStates, scheduleDateTime, type Overview } from "@/lib/model";
import { fileNameOf, formatMoment, sourceLabel } from "@/lib/nextInbox";
import { landingNames, resultNames, type Draft } from "./InboxQueue";
import { InboxDateTime, InboxTag, NextField } from "./NextInboxParts";
import { NextStatusBadge } from "./NextBoardStatus";
import { NextButton, NextCheckbox, NextDisclosure, NextNotice, NextReason, NextSelect } from "./next-ui";

const stepStateNames: Record<string, string> = { todo: "待办", in_progress: "进行中", done: "完成" };

/** 候选卡：确认前能看清内容、选落地方式、改字段；来源消息默认折叠，原文放进「编辑」。 */
export function NextCandidate({ item, draft, cards, categories, timeZone, busy, error, editing, selected, ignoreReason,
  toggleSelected, toggleEditing, change, setField, setIgnoreReason, confirm, ignore, restore, openCard, openEntry }: {
  item: CandidateItem; draft: Draft; cards: Overview["projects"]; categories: Overview["categories"]; timeZone?: string;
  busy: boolean; error?: string; editing: boolean; selected: boolean; ignoreReason: string;
  toggleSelected: (checked: boolean) => void; toggleEditing: () => void;
  change: (patch: Partial<Draft>) => void; setField: (key: string, value: string) => void; setIgnoreReason: (value: string) => void;
  confirm: () => void; ignore: () => void; restore: () => void; openCard: (id: string) => void; openEntry: (id: string) => void;
}) {
  const row: ImportCandidate = item.candidate;
  const suggestion = item.suggestion;
  const pending = row.state === "pending";
  const value = (key: string, fallback: string) => draft.fields[key] ?? fallback;
  const entryKind = value("kind", row.kind === "task" ? "todo" : "event");
  const when = row.kind === "task" ? (row.due_at ? `截止 ${scheduleDateTime(row.due_at, timeZone).replace("T", " ")}` : "")
    : [row.start_at, row.end_at].filter(Boolean).map(text => scheduleDateTime(text, timeZone).replace("T", " ")).join(" — ");
  const ready = !!draft.action && (draft.action !== "append" || !!draft.cardId);
  const reason = !draft.action ? "请先选择落地方式" : draft.action === "append" && !draft.cardId ? "请先选择目标行动卡" : undefined;
  const title = row.summary || "未命名候选";
  const sourceText = draft.sourceText ?? row.source_text;
  return <>
    <div className="next-inbox-item-head">
      <div className="next-inbox-item-title">
        {pending ? <NextCheckbox checked={selected} onCheckedChange={toggleSelected} label={title} /> : title}
      </div>
      <div className="next-inbox-tags">
        <InboxTag>{sourceLabel(row.source)}</InboxTag>
        {!pending && <InboxTag tone={row.state === "applied" ? "success" : "muted"}>
          {row.state === "applied" && row.result ? resultNames[row.result.kind] : row.state === "ignored" ? "已忽略" : "历史记录"}
        </InboxTag>}
      </div>
    </div>
    {when && <p className="next-inbox-meta">{when}{row.location ? ` · ${row.location}` : ""}</p>}
    {row.goal && <p className="next-inbox-body">{row.goal}</p>}
    {row.state === "ignored" && row.ignore_reason && <p className="next-inbox-meta">忽略原因：{row.ignore_reason}</p>}
    {row.review_reason && pending && <p className="next-inbox-meta">{row.review_reason}</p>}
    {row.evidence && <NextDisclosure compact title={`来源消息${row.source_day ? ` · ${row.source_day}` : ""}`}>
      <p className="next-inbox-quote">{row.evidence}</p>
    </NextDisclosure>}
    {pending && row.source_text_unmatched && !row.source_text && <p className="next-inbox-meta">
      没能在归档里核对到他人的原话，落卡时只有上面的概括，请对照来源消息。
    </p>}
    {!!row.attachments.length && <ul className="next-inbox-list" aria-label="附件">
      {row.attachments.map(path => <li key={path}>
        {pending ? <NextCheckbox label={`${fileNameOf(path)}（随确认挂上）`} checked={!draft.dropped.includes(path)}
          onCheckedChange={checked => change({ dropped: checked ? draft.dropped.filter(name => name !== path) : [...draft.dropped, path] })} />
          : <span className="next-inbox-meta">{fileNameOf(path)}</span>}
      </li>)}
    </ul>}
    {error && <NextNotice tone="danger">{error}</NextNotice>}
    {pending && <div className="next-inbox-landing" data-feature="INBOX-02.01">
      <NextField label="落地方式">
        <NextSelect aria-label="落地方式" value={draft.action} onChange={event => change({ action: event.target.value as LandingAction | "" })}>
          <option value="" disabled>请选择</option>
          {(Object.keys(landingNames) as LandingAction[]).map(name => <option key={name} value={name}>{landingNames[name]}</option>)}
        </NextSelect>
      </NextField>
      {draft.action === "append" && <NextField label="目标行动卡">
        <NextSelect aria-label="目标行动卡" value={draft.cardId} onChange={event => change({ cardId: event.target.value })}>
          <option value="" disabled>选择行动卡</option>
          {cards.map(card => <option key={card.id} value={card.id}>{card.name}</option>)}
        </NextSelect>
      </NextField>}
      {suggestion?.reason && <p className="next-inbox-meta next-inbox-wide">建议：{suggestion.reason}</p>}
      {!!suggestion?.similar_entries.length && <p className="next-inbox-meta next-inbox-wide">
        已有相似日程：{suggestion.similar_entries.map(entry => `${entry.title} ${formatMoment(entry.when, timeZone)}`).join("、")}
      </p>}
    </div>}
    {pending && editing && <fieldset disabled={busy} className="next-inbox-edit" aria-label="编辑候选内容">
      {draft.action === "append" ? <NextField label="追加的进展" className="next-inbox-wide">
        <textarea rows={2} aria-label="追加的进展" className="next-field-textarea" value={draft.progress ?? (row.goal || row.summary)}
          onChange={event => change({ progress: event.target.value })} />
      </NextField> : <>
        <NextField label="标题"><input aria-label="标题" className="next-field-input" value={value("title", row.summary)}
          onChange={event => setField("title", event.target.value)} /></NextField>
        <NextField label="分类">
          <NextSelect aria-label="分类" value={value("category", categories.some(category => category.id === row.category) ? row.category : "")}
            onChange={event => setField("category", event.target.value)}>
            <option value="">不设分类</option>{categories.map(category => <option key={category.id} value={category.id}>{category.name}</option>)}
          </NextSelect>
        </NextField>
        {draft.action === "entry" && <>
          <NextField label="日程类型">
            <NextSelect aria-label="日程类型" value={entryKind} onChange={event => setField("kind", event.target.value)}>
              <option value="event">活动</option><option value="todo">待办</option>
            </NextSelect>
          </NextField>
          {entryKind === "event" ? <>
            <InboxDateTime label="开始时间" value={value("start_at", row.start_at)} timeZone={timeZone} onChange={next => setField("start_at", next)} />
            <InboxDateTime label="结束时间" value={value("end_at", row.end_at)} timeZone={timeZone} onChange={next => setField("end_at", next)} />
            <NextField label="地点"><input aria-label="地点" className="next-field-input" value={value("location", row.location)}
              onChange={event => setField("location", event.target.value)} /></NextField>
          </> : <InboxDateTime label="截止时间" value={value("due_at", row.due_at)} timeZone={timeZone} optionalTime
            onChange={next => setField("due_at", next)} />}
        </>}
      </>}
      {!!row.source_text && <NextField label="原文（原样写入，确认前可修改；超 3000 字截断）" className="next-inbox-wide">
        <textarea rows={Math.min(10, sourceText.split("\n").length + 2)} aria-label="原文" className="next-field-textarea"
          value={sourceText} onChange={event => change({ sourceText: event.target.value })} />
      </NextField>}
    </fieldset>}
    {!pending && !!row.source_text && <p className="next-inbox-quote">{row.source_text}</p>}
    <div className="next-inbox-actions" data-feature="INBOX-02.02">
      {pending && <>
        <NextButton size="sm" variant="ghost" aria-expanded={editing} onClick={toggleEditing}>{editing ? "收起" : "编辑"}</NextButton>
        <input aria-label="忽略原因（可选）" placeholder="忽略原因（可选）" maxLength={400} className="next-field-input next-inbox-reason-input"
          value={ignoreReason} onChange={event => setIgnoreReason(event.target.value)} />
        <NextButton size="sm" disabled={busy} onClick={ignore}>忽略</NextButton>
        <NextReason reason={ready ? undefined : reason}>
          <NextButton size="sm" variant="primary" disabled={busy || !ready} onClick={confirm}>
            {draft.action ? `确认：${landingNames[draft.action]}` : "确认"}
          </NextButton>
        </NextReason>
      </>}
      {row.state === "ignored" && <NextButton size="sm" disabled={busy} onClick={restore}>恢复待处理</NextButton>}
      {row.state === "applied" && row.result && <NextButton size="sm" onClick={() => {
        const result = row.result!;
        if (result.kind === "entry") openEntry(result.id);
        else openCard(result.id);
      }}><ExternalLink className="size-4" aria-hidden="true" />查看结果</NextButton>}
    </div>
  </>;
}

/** 助手回写的待核验条目：看清拟变更后确认（应用到卡片）或退回（写原因，助手可见）。 */
export function NextVerification({ item, busy, error, timeZone, openCard, answer }: {
  item: VerificationItem; busy: boolean; timeZone?: string; error?: string; openCard: (id: string) => void;
  answer: (command: "confirm" | "return", reason: string) => Promise<boolean>;
}) {
  const row = item.verification;
  const pending = row.state === "pending";
  const changes = row.changes;
  const [returning, setReturning] = useState(false);
  const [reason, setReason] = useState("");
  const stepText = (step: { id: string; text?: string }) => step.text || "未命名步骤";
  const detail = [row.dispatch_id && `派单 ${row.dispatch_id}`, row.session_id && `来源会话 ${row.session_id}`].filter(Boolean).join(" · ");
  return <div data-feature="INBOX-03.01" className="next-inbox-stack">
    <div className="next-inbox-item-head">
      <div className="next-inbox-item-title">{row.summary || "助手的回写"}</div>
      <div className="next-inbox-tags">
        <NextStatusBadge value="needs_verification" label="待核验" />
        <InboxTag>{row.agent || "未标识助手"}</InboxTag>
        {!pending && <InboxTag tone={row.state === "confirmed" ? "success" : "muted"}>{row.state === "confirmed" ? "已确认" : "已退回"}</InboxTag>}
      </div>
    </div>
    <div className="next-inbox-cardline">
      <span className="next-inbox-meta">行动卡</span>
      {item.card ? <>
        <NextButton size="sm" variant="ghost" onClick={() => openCard(item.card!.id)}>{item.card.name}</NextButton>
        <NextStatusBadge value={item.card.status} />
      </> : <span className="next-inbox-meta">已删除</span>}
    </div>
    <ul className="next-inbox-changes" aria-label="拟变更内容">
      {changes.progress && <li>追加进展：{changes.progress}</li>}
      {changes.status && <li>卡片状态改为：{cardStates[changes.status] || changes.status}{item.card && item.card.status !== changes.status ? `（现为${cardStates[item.card.status] || item.card.status}）` : ""}</li>}
      {changes.steps?.map(step => <li key={step.id}>
        步骤「{stepText(step)}」{step.status ? `改为${stepStateNames[step.status] || step.status}` : ""}{step.blocker !== undefined ? `，卡点：${step.blocker || "已清除"}` : ""}
      </li>)}
      {changes.attachments?.map(path => <li key={path}>随确认挂上附件：{fileNameOf(path)}</li>)}
    </ul>
    <p className="next-inbox-meta">{row.created_at && formatMoment(row.created_at, timeZone)}</p>
    {detail && <NextDisclosure compact title="详情"><p className="next-inbox-meta">{detail}</p></NextDisclosure>}
    {row.state === "returned" && <p className="next-inbox-meta">退回原因：{row.return_reason || "未写原因"}（助手可读取）</p>}
    {error && <NextNotice tone="danger">{error}</NextNotice>}
    {pending && returning && <NextField label="退回原因（助手能看到）">
      <textarea rows={2} aria-label="退回原因" className="next-field-textarea" value={reason} placeholder="例如：证据不足，请补充测试结果"
        onChange={event => setReason(event.target.value)} />
    </NextField>}
    {pending && <div className="next-inbox-actions">
      {returning && <NextButton size="sm" disabled={busy} onClick={() => void answer("return", reason).then(ok => { if (ok) { setReturning(false); setReason(""); } })}>确认退回</NextButton>}
      <NextButton size="sm" variant="ghost" disabled={busy} onClick={() => setReturning(value => !value)}>{returning ? "取消退回" : "退回"}</NextButton>
      <NextButton size="sm" variant="primary" disabled={busy} onClick={() => void answer("confirm", "")}>确认：应用到行动卡</NextButton>
    </div>}
  </div>;
}
