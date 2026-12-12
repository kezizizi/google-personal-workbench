import { useState } from "react";
import { createPortal } from "react-dom";
import { Download } from "lucide-react";
import type { CandidateItem, ProposalItem, SuggestionItem, VerificationItem } from "@/lib/apiTypes";
import type { InboxPageProps } from "@/lib/pageRegistry";
import { registerNextPage } from "@/lib/pageSwitch";
import { visibleTypes } from "@/lib/nextInbox";
import { useNextInbox } from "@/hooks/useNextInbox";
import { scopeChoices } from "./InboxQueue";
import { NextCandidate, NextVerification } from "./NextInboxCandidate";
import { NextInboxImport } from "./NextInboxImport";
import { NextBackfill, NextLearningSuggestion, NextPreference, NextProposal, NextReviewTrigger, NextScopeItem } from "./NextInboxSuggestions";
import { NextButton, NextCheckbox, NextDrawer, NextEmpty, NextNotice, NextTabs } from "./next-ui";

/** 新版收件箱（INBOX）：待处理队列占满页面宽度，「导入」放进右侧抽屉。 */
export function NextInboxPage({ overview, setup, candidateMessage, refresh, openCard, openEntry, openSettings, headerSlot }: InboxPageProps) {
  const inbox = useNextInbox(overview, candidateMessage, refresh);
  const [importOpen, setImportOpen] = useState(false);
  const [editing, setEditing] = useState("");
  const [ignoreReasons, setIgnoreReasons] = useState<Record<string, string>>({});
  const { state, type, items, types, selected, action, picked, scopePicked, pickable, scopeItems } = inbox;
  const pendingTotal = types.reduce((sum, row) => sum + row.count, 0);
  const filters = visibleTypes(types, state, inbox.handledTypes, type);
  const timeZone = overview.time_zone;
  const busy = action.busy;
  const importButton = <NextButton data-feature="INBOX-06.01" variant="primary" aria-haspopup="dialog" onClick={() => setImportOpen(true)}>
    <Download className="size-4" aria-hidden="true" />导入
  </NextButton>;

  function renderItem(item: NonNullable<typeof items>[number]) {
    const label = item.title || "未命名条目";
    const error = inbox.errors[item.id];
    switch (item.type) {
      case "review": return <NextReviewTrigger kind="review" title={item.title} busy={busy} start={() => void inbox.startReview()} />;
      case "learning_review": return <NextReviewTrigger kind="learning_review" title={item.title} busy={busy} start={() => void inbox.startLearningReview()} />;
      case "suggestion": return <NextLearningSuggestion suggestion={(item as SuggestionItem).suggestion} busy={busy} error={error}
        answer={(command, change) => void inbox.answerSuggestion(command, item as SuggestionItem, change)} />;
      case "preference": return <NextPreference item={item} categories={inbox.categories.map(row => row.name)} agents={inbox.agentNames} busy={busy} error={error}
        answer={(command, edit) => void inbox.answerPreference(command, item, edit)} />;
      case "proposal": return <NextProposal proposal={(item as ProposalItem).proposal} busy={busy} error={error}
        apply={args => void inbox.answerProposal("apply", item as ProposalItem, args)} dismiss={() => void inbox.answerProposal("dismiss", item as ProposalItem)} />;
      case "collection_scope": return <NextScopeItem item={item} selected={selected.includes(item.id)} busy={busy}
        toggle={checked => inbox.setSelection(item.id, checked)}
        decide={value => void inbox.decideScopes([{ id: item.id, action: value }], `「${label}」`)} />;
      case "verification": return <NextVerification item={item as VerificationItem} busy={busy} error={error} timeZone={timeZone} openCard={openCard}
        answer={(command, reason) => inbox.submitVerification(command, item as VerificationItem, reason)} />;
      default: {
        const candidate = item as CandidateItem;
        return <NextCandidate item={candidate} draft={inbox.draftOf(candidate)} cards={inbox.cards} categories={inbox.categories} timeZone={timeZone}
          busy={busy} error={error} editing={editing === candidate.id} selected={selected.includes(candidate.id)} ignoreReason={ignoreReasons[candidate.id] || ""}
          toggleSelected={checked => inbox.setSelection(candidate.id, checked)} toggleEditing={() => setEditing(current => current === candidate.id ? "" : candidate.id)}
          change={patch => inbox.change(candidate, patch)} setField={(key, value) => inbox.setField(candidate, key, value)}
          setIgnoreReason={value => setIgnoreReasons(current => ({ ...current, [candidate.id]: value }))}
          confirm={() => void inbox.submit("confirm", [candidate])} ignore={() => void inbox.submit("ignore", [candidate], ignoreReasons)}
          restore={() => void inbox.submit("restore", [candidate])} openCard={openCard} openEntry={openEntry} />;
      }
    }
  }

  return <section className="ui-inbox-next" aria-label="待我处理">
    {headerSlot ? createPortal(importButton, headerSlot) : <div className="next-inbox-inline-import">{importButton}</div>}

    <div className="next-inbox-toolbar" data-feature="INBOX-01.01">
      <NextTabs aria-label="收件箱状态" value={state} onValueChange={value => inbox.setState(value as "pending" | "handled")}
        tabs={[{ id: "pending", label: `待处理${pendingTotal ? ` ${pendingTotal}` : ""}`, panelId: "next-inbox-panel" }, { id: "handled", label: "已处理", panelId: "next-inbox-panel" }]} />
      {!!filters.length && <div className="next-inbox-filters" role="group" aria-label="条目类型" data-feature="INBOX-01.01">
        <NextButton size="sm" variant="ghost" aria-pressed={type === ""} className="next-inbox-pill" onClick={() => inbox.setType("")}>
          全部{state === "pending" ? ` ${pendingTotal}` : ""}
        </NextButton>
        {filters.map(row => <NextButton key={row.type} size="sm" variant="ghost" aria-pressed={type === row.type} className="next-inbox-pill"
          onClick={() => inbox.setType(row.type)}>{row.label}{state === "pending" ? ` ${row.count}` : ""}</NextButton>)}
      </div>}
    </div>

    {state === "pending" && (!!picked.length || !!scopePicked.length) && <div className="next-inbox-bulk">
      {!!picked.length && <div className="next-inbox-bulkrow" role="group" aria-label="批量处理" data-feature="INBOX-01.02">
        <NextCheckbox label="全选" checked={picked.length === pickable.length} onCheckedChange={checked => inbox.setSelected(current => [
          ...current.filter(id => !pickable.some(item => item.id === id)), ...(checked ? pickable.map(item => item.id) : [])])} />
        <span className="next-inbox-meta">已选 {picked.length} 项</span>
        <NextButton size="sm" variant="primary" disabled={busy} onClick={() => void inbox.submit("confirm", picked)}>确认所选</NextButton>
        <NextButton size="sm" disabled={busy} onClick={() => void inbox.submit("ignore", picked, ignoreReasons)}>忽略所选</NextButton>
        <NextButton size="sm" variant="ghost" onClick={() => inbox.setSelected(current => current.filter(id => !picked.some(item => item.id === id)))}>取消选择</NextButton>
      </div>}
      {!!scopePicked.length && <div className="next-inbox-bulkrow" role="group" aria-label="批量确认新会话" data-feature="INBOX-01.03">
        <NextCheckbox label="全选新会话" checked={scopePicked.length === scopeItems.length} onCheckedChange={checked => inbox.setSelected(current => [
          ...current.filter(id => !scopeItems.some(item => item.id === id)), ...(checked ? scopeItems.map(item => item.id) : [])])} />
        <span className="next-inbox-meta">已选 {scopePicked.length} 个会话</span>
        {scopeChoices.map(([value, label]) => <NextButton key={value} size="sm" variant={value === "collect" ? "primary" : "secondary"} disabled={busy}
          onClick={() => void inbox.decideScopes(scopePicked.map(item => ({ id: item.id, action: value })), `所选 ${scopePicked.length} 个会话`)}>{label}</NextButton>)}
      </div>}
    </div>}

    <div id="next-inbox-panel" role="tabpanel" aria-labelledby={`next-tab-${state}`} className="next-inbox-queue">
      {state === "pending" && inbox.backfill && <NextBackfill status={inbox.backfill} busy={busy} run={command => void inbox.backfillCommand(command)} />}
      {inbox.receipt && <NextNotice tone="success" aria-label="操作回执">{inbox.receipt}</NextNotice>}
      {(inbox.loadError || action.error) && <NextNotice tone="danger" action={inbox.loadError ? <NextButton size="sm" onClick={inbox.retry}>重试</NextButton> : undefined}>
        {inbox.loadError || action.error}</NextNotice>}
      {items && !items.length && !inbox.loadError && (state === "pending"
        ? <NextEmpty variant="card" action={<NextButton data-feature="INBOX-06.01" variant="primary" size="sm" aria-haspopup="dialog" onClick={() => setImportOpen(true)}>
          <Download className="size-4" aria-hidden="true" />导入</NextButton>}>
          没有待处理的事项。点「导入」可粘贴文本或采集微信。</NextEmpty>
        : <NextEmpty variant="card">暂无处理记录。</NextEmpty>)}
      {!items && !inbox.loadError && <NextEmpty variant="plain">正在读取收件箱…</NextEmpty>}
      {items?.map(item => <article key={`${item.type}:${item.id}`} aria-label={item.title || "未命名条目"} className={`next-inbox-item is-${item.type}`}>
        {renderItem(item)}
      </article>)}
    </div>

    <NextDrawer open={importOpen} title="导入" onClose={() => setImportOpen(false)}>
      <NextInboxImport open={importOpen} overview={overview} setup={setup} refresh={refresh}
        openSettings={() => { setImportOpen(false); openSettings(); }}
        notify={message => { inbox.setReceipt(message); inbox.retry(); void refresh().catch(() => undefined); }}
        openCandidates={message => {
          setImportOpen(false);
          if (message) inbox.setReceipt(message);
          inbox.retry();
          void refresh().catch(() => undefined);
        }} />
    </NextDrawer>
  </section>;
}

registerNextPage("inbox", NextInboxPage);
