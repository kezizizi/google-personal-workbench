import { useCallback, useEffect, useMemo, useState } from "react";
import type { BackfillStatus, CollectionScopeItem, ScopeDecision, SuggestionItem, SuggestionAction, PreferenceItem, ReviewItem, PreferenceScope, CandidateItem, AssistantProposal, ProposalItem, ImportCandidate, InboxAction, InboxItem, InboxResult, InboxTypeCount, Landing, LandingAction, VerificationItem, VerificationResult } from "@/lib/apiTypes";
import { api } from "@/lib/api";
import { cardStates, scheduleDateTime, type Overview } from "@/lib/model";
import { publishInboxSelection } from "@/lib/paletteContext";
import { LearningSuggestionCard } from "./LearningSuggestion";
import { ProposalCard } from "./ProposalCard";
import { ScopePicker, scopeLabel } from "./DispatchPreferences";
import { DateTimeField } from "./BoardForms";
import { Badge, Button, Checkbox, Input, Select, Tabs, Textarea } from "@/components/ui";
import { Field, Notice, Status, useAction } from "./shared";

export const landingNames: Record<LandingAction, string> = { entry: "建为日程", append: "追加到某张卡" };
export const resultNames: Record<LandingAction, string> = { entry: "已建为日程", append: "已追加到行动卡" };
export const openStatuses = ["pending", "in_progress", "blocked", "needs_verification"];
export const backfillStages: Record<string, string> = {
  preparing: "准备请求", sending: "已发送，等待模型", thinking: "模型正在思考", writing: "模型正在作答", reviewing: "核对原文证据",
};
export const scopeChoices = [["archive_only", "保留仅归档"], ["collect", "采集并分析"], ["exclude", "今后不采集"]] as const;
const fileName = (path: string) => path.split(/[\\/]/).filter(Boolean).pop() || path;

/** 用户在卡片上的选择：落地方式、目标卡、改过的字段、保留哪些附件。没改的字段由服务端用候选自己的内容。 */
export type Draft = { action: LandingAction | ""; cardId: string; fields: Record<string, string>; progress?: string; sourceText?: string; dropped: string[] };

export function initialDraft(item: CandidateItem): Draft {
  const suggestion = item.suggestion;
  return { action: suggestion?.action || "", cardId: suggestion?.card_id || "", fields: {}, dropped: [] };
}

export function landingOf(item: CandidateItem, draft: Draft): Landing | undefined {
  if (!draft.action) return undefined;
  const landing: Landing = { action: draft.action };
  if (Object.keys(draft.fields).length) landing.fields = draft.fields;
  if (draft.action === "append") {
    landing.card_id = draft.cardId;
    if (draft.progress !== undefined) landing.progress = draft.progress;
  }
  if (draft.sourceText !== undefined) landing.source_text = draft.sourceText;
  if (draft.dropped.length) landing.attachments = item.candidate.attachments.filter(path => !draft.dropped.includes(path));
  return landing;
}

export function InboxQueue({ overview, message, refresh, openCard, openEntry }: {
  overview?: Overview; message?: string; refresh: () => Promise<void>;
  openCard: (id: string) => void; openEntry: (id: string) => void;
}) {
  const [state, setState] = useState<"pending" | "handled">("pending");
  const [type, setType] = useState("");
  const [items, setItems] = useState<InboxItem[]>();
  const [types, setTypes] = useState<InboxTypeCount[]>([]);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [selected, setSelected] = useState<string[]>([]);
  const [editing, setEditing] = useState("");
  const [returning, setReturning] = useState("");
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [ignoreReasons, setIgnoreReasons] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [receipt, setReceipt] = useState(message || "");
  const [agentNames, setAgentNames] = useState<string[]>([]);
  const [loadError, setLoadError] = useState("");
  const [backfill, setBackfill] = useState<BackfillStatus>();
  const action = useAction();
  useEffect(() => { api.setup().then(setup => setAgentNames(Object.keys(setup.assistants_catalog || {}))).catch(() => undefined); }, []);

  const reload = useCallback(async (signal?: AbortSignal) => {
    const response = await api.inbox(state, type, signal);
    if (signal?.aborted) return;
    setTypes(response.types);
    setItems(response.items);
    setBackfill(response.backfill);
    setSelected(current => current.filter(id => response.items.some(item => item.id === id)));
  }, [state, type]);

  useEffect(() => {
    const controller = new AbortController();
    setLoadError("");
    void reload(controller.signal).catch(error => {
      if (!controller.signal.aborted) setLoadError(error instanceof Error ? error.message : "无法读取收件箱");
    });
    return () => controller.abort();
  }, [reload]);
  useEffect(() => { if (message) setReceipt(message); }, [message]);
  const backfillRunning = backfill?.job?.state === "running";
  useEffect(() => { // 补分析在后台跑：运行期间每 2 秒刷新进度，结束后停下
    if (!backfillRunning) return;
    const timer = window.setInterval(() => { void reload().catch(() => undefined); }, 2000);
    return () => window.clearInterval(timer);
  }, [backfillRunning, reload]);

  useEffect(() => { // 命令面板提问时附带收件箱里选中的条目
    publishInboxSelection(selected);
    return () => publishInboxSelection(undefined);
  }, [selected]);
  async function answerProposal(command: "apply" | "dismiss", item: ProposalItem, args?: Record<string, unknown>) {
    await action.run(async () => {
      const { results } = await api.inboxProposals({ action: command, items: [
        { id: item.id, expected_revision: item.proposal.revision, ...(args ? { arguments: args } : {}) }] });
      const result = results[0];
      setErrors(current => ({ ...current, [item.id]: result.ok ? "" : result.error || "处理失败" }));
      if (result.ok) setReceipt(command === "apply" ? `已应用「${item.title}」` : `已拒绝「${item.title}」`);
      await reload();
      await refresh();
    });
  }

  async function startReview() {
    await action.run(async () => {
      const result = await api.reviewDispatches();
      setReceipt(result.created ? `回顾完成，给出 ${result.created} 条派单偏好建议，请在下方处理` : "回顾完成，这批派单里没有发现值得记录的习惯");
      await reload();
      await refresh();
    });
  }

  async function startLearningReview() {
    await action.run(async () => {
      const result = await api.reviewLearning();
      setReceipt(result.created ? `分析完成，给出 ${result.created} 条学习建议，请在下方处理` : "分析完成，暂时没有值得修改的地方");
      await reload();
      await refresh();
    });
  }

  async function answerSuggestion(command: "accept" | "dismiss", item: SuggestionItem, change?: SuggestionAction["change"]) {
    await action.run(async () => {
      const { results } = await api.inboxSuggestions({ action: command, items: [
        { id: item.id, expected_revision: item.suggestion.revision, ...(command === "accept" && change ? { change } : {}) }] });
      const result = results[0];
      setErrors(current => ({ ...current, [item.id]: result.ok ? "" : result.error || "处理失败" }));
      if (result.ok) setReceipt(command === "accept" ? "已采用，已写入你的档案或采集规则" : "已拒绝，不会再提议这一条");
      await reload();
      await refresh();
    });
  }

  async function answerPreference(command: "accept" | "dismiss", item: PreferenceItem, edit?: { scope: PreferenceScope; content: string }) {
    await action.run(async () => {
      const { results } = await api.inboxPreferences({ action: command, items: [
        { id: item.id, expected_revision: item.preference.revision, ...(command === "accept" ? edit : {}) }] });
      const result = results[0];
      setErrors(current => ({ ...current, [item.id]: result.ok ? "" : result.error || "处理失败" }));
      if (result.ok) setReceipt(command === "accept" ? "已加入派单偏好，下一次派单就会用上" : "已拒绝，不会再提议这一条");
      await reload();
    });
  }

  const categories = overview?.categories || [];
  const cards = useMemo(() => (overview?.projects || []).filter(card => openStatuses.includes(card.status)), [overview?.projects]);
  const timeZone = overview?.time_zone;
  const draftOf = (item: CandidateItem) => drafts[item.id] || initialDraft(item);
  const change = (item: CandidateItem, patch: Partial<Draft>) => setDrafts(current => ({ ...current, [item.id]: { ...draftOf(item), ...patch } }));
  const setField = (item: CandidateItem, key: string, value: string) =>
    change(item, { fields: { ...draftOf(item).fields, [key]: value } });

  async function submitVerification(command: "confirm" | "return", item: VerificationItem) {
    await action.run(async () => {
      const reason = (reasons[item.id] || "").trim();
      const { results } = await api.inboxVerifications({ action: command, items: [
        { id: item.id, expected_revision: item.verification.revision, ...(command === "return" ? { reason } : {}) }] });
      const result: VerificationResult = results[0];
      setErrors(current => {
        const next = { ...current };
        if (result.ok) delete next[item.id]; else next[item.id] = result.error || "处理失败";
        return next;
      });
      if (result.ok) {
        setReturning("");
        setReceipt(command === "confirm" ? `已确认「${item.title}」，已应用到行动卡` : `已退回「${item.title}」，行动卡保持不变`);
      }
      await reload();
      await refresh();
    });
  }

  async function submit(command: "confirm" | "ignore" | "restore", targets: CandidateItem[]) {
    const body: InboxAction[] = targets.map(item => ({
      id: item.id, expected_revision: item.candidate.revision,
      ...(command === "confirm" ? { landing: landingOf(item, draftOf(item)) } : {}),
      ...(command === "ignore" && ignoreReasons[item.id]?.trim() ? { reason: ignoreReasons[item.id].trim() } : {}),
    }));
    await action.run(async () => {
      const { results } = await api.inboxCandidates({ action: command, items: body });
      const failed = results.filter((result: InboxResult) => !result.ok);
      setErrors(current => {
        const next = { ...current };
        for (const result of results) { if (result.ok) delete next[result.id]; else next[result.id] = result.error || "处理失败"; }
        return next;
      });
      const verb = command === "confirm" ? "已确认" : command === "ignore" ? "已忽略" : "已恢复";
      setReceipt(`${verb} ${results.length - failed.length} 项${failed.length ? `，${failed.length} 项未处理，原因见各条目` : ""}`);
      await reload();
      await refresh();
    });
  }

  async function decideScopes(decisions: ScopeDecision[], names: string) {
    await action.run(async () => {
      await api.saveMessages({ scope_decision: decisions.length === 1 ? decisions[0] : decisions });
      setReceipt(`已保存${names}的采集设置`);
      setSelected(current => current.filter(id => !decisions.some(decision => decision.id === id)));
      await reload();
      await refresh();
    });
  }

  const scopeItems = (items || []).filter((item): item is CollectionScopeItem => item.type === "collection_scope" && item.state === "pending");
  const scopePicked = scopeItems.filter(item => selected.includes(item.id));
  const pickable = (items || []).filter((item): item is CandidateItem => item.type === "candidate" && item.state === "pending");
  const picked = pickable.filter(item => selected.includes(item.id));
  const queue = <div className="grid gap-3">
    {!!types.length && <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="条目类型">
      <Button size="sm" variant="ghost" aria-pressed={type === ""} className={type === "" ? "bg-fill font-semibold" : "text-ink-muted"} onClick={() => setType("")}>
        全部{state === "pending" ? ` ${types.reduce((sum, row) => sum + row.count, 0)}` : ""}
      </Button>
      {types.map(row => <Button key={row.type} size="sm" variant="ghost" aria-pressed={type === row.type}
        className={type === row.type ? "bg-fill font-semibold" : "text-ink-muted"} onClick={() => setType(row.type)}>
        {row.label}{state === "pending" ? ` ${row.count}` : ""}
      </Button>)}
    </div>}
    {state === "pending" && !!pickable.length && <div className="flex flex-wrap items-center gap-2" aria-label="批量处理">
      <Checkbox label="全选" checked={picked.length === pickable.length}
        onChange={checked => setSelected(checked ? pickable.map(item => item.id) : [])} />
      {!!picked.length && <>
        <span className="text-sm text-ink-muted">已选 {picked.length} 项</span>
        <Button size="sm" disabled={action.busy} onClick={() => void submit("confirm", picked)}>确认所选</Button>
        <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => void submit("ignore", picked)}>忽略所选</Button>
      </>}
    </div>}
    {state === "pending" && !!scopeItems.length && <div className="flex flex-wrap items-center gap-2" aria-label="批量确认新会话">
      <Checkbox label="全选新会话" checked={scopePicked.length === scopeItems.length}
        onChange={checked => setSelected(current => [...current.filter(id => !scopeItems.some(item => item.id === id)),
          ...(checked ? scopeItems.map(item => item.id) : [])])} />
      {!!scopePicked.length && <>
        <span className="text-sm text-ink-muted">已选 {scopePicked.length} 个会话</span>
        {scopeChoices.map(([value, label]) => <Button key={value} size="sm" variant={value === "collect" ? "primary" : "secondary"} disabled={action.busy}
          onClick={() => void decideScopes(scopePicked.map(item => ({ id: item.id, action: value })), `所选 ${scopePicked.length} 个会话`)}>{label}</Button>)}
      </>}
    </div>}
    {state === "pending" && backfill && <BackfillNotice status={backfill} busy={action.busy} run={command => void action.run(async () => {
      await api.wechatBackfill(command);
      await reload();
    })} />}
    {receipt && <Notice>{receipt}</Notice>}
    {(loadError || action.error) && <Notice error>{loadError || action.error}</Notice>}
    {items && !items.length && <Notice>{state === "pending" ? "收件箱里没有待处理的条目。" : "暂无处理记录。"}</Notice>}
    {!items && !loadError && <Notice>正在读取收件箱…</Notice>}
    {items?.map(item => <article key={`${item.type}:${item.id}`} aria-label={item.title || "未命名条目"} className="grid gap-2 rounded-md border border-hairline bg-secondary/55 p-3">
      {item.type === "review" ? <section className="flex flex-wrap items-center justify-between gap-2" aria-label="派单回顾">
        <div className="grid gap-0.5">
          <span className="font-semibold">{item.title}</span>
          <span className="text-xs text-muted-foreground">对比生成稿与发出稿、助手选择和结果，给出派单偏好建议；建议由你决定是否采用。</span>
        </div>
        <Button size="sm" disabled={action.busy} onClick={() => void startReview()}>开始回顾</Button>
      </section>
      : item.type === "learning_review" ? <section className="flex flex-wrap items-center justify-between gap-2" aria-label="学习回顾">
        <div className="grid gap-0.5">
          <span className="font-semibold">{item.title}</span>
          <span className="text-xs text-muted-foreground">根据你确认或忽略候选的记录、忽略原因和你发给助手的话，给出档案或采集范围的修改建议；由你决定是否采用。</span>
        </div>
        <Button size="sm" disabled={action.busy} onClick={() => void startLearningReview()}>开始分析</Button>
      </section>
      : item.type === "suggestion" ? <LearningSuggestionCard suggestion={(item as SuggestionItem).suggestion} busy={action.busy}
        error={errors[item.id]} answer={(command, change) => void answerSuggestion(command, item as SuggestionItem, change)} />
      : item.type === "preference" ? <PreferenceSuggestion item={item as PreferenceItem} categories={categories.map(row => row.name)}
        agents={agentNames} busy={action.busy} error={errors[item.id]}
        answer={(command, edit) => void answerPreference(command, item as PreferenceItem, edit)} />
      : item.type === "proposal" ? <ProposalCard proposal={item.proposal as AssistantProposal} busy={action.busy} error={errors[item.id]}
        apply={args => void answerProposal("apply", item, args)} dismiss={() => void answerProposal("dismiss", item)} />
      : item.type === "collection_scope" ? (item.state === "handled" ? <div className="grid gap-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-semibold">{item.title}</span>
          <Badge tone={item.action === "collect" ? "success" : "neutral"}>
            {scopeChoices.find(([value]) => value === item.action)?.[1] || "已处理"}
          </Badge>
          <span className="text-xs text-ink-muted">{item.kind === "group" ? "群聊" : "私聊"}</span>
        </div>
        {item.reason && <p className="text-xs text-ink-secondary">{item.reason}</p>}
      </div> : <>
        <Checkbox label={item.title} checked={selected.includes(item.id)}
          onChange={checked => setSelected(current => checked ? [...current, item.id] : current.filter(id => id !== item.id))} />
        <p className="text-xs text-ink-muted">{item.kind === "group" ? "群聊" : "私聊"} · 消息已保存在本机。确认为“采集并分析”后，已经保存的消息会补分析；其他选择不会分析这些消息</p>
        <div className="flex flex-wrap gap-2">
          {scopeChoices.map(([value, label]) =>
            <Button key={value} size="sm" variant="secondary" disabled={action.busy}
              onClick={() => void decideScopes([{ id: item.id, action: value }], `「${item.title}」`)}>{label}</Button>)}
        </div>
      </>) : item.type === "verification" ? <Verifying item={item} cards={overview?.projects || []} busy={action.busy} error={errors[item.id]}
        returning={returning === item.id} reason={reasons[item.id] || ""}
        setReason={value => setReasons(current => ({ ...current, [item.id]: value }))}
        toggleReturning={() => setReturning(current => current === item.id ? "" : item.id)}
        confirm={() => void submitVerification("confirm", item)} giveBack={() => void submitVerification("return", item)}
        openCard={openCard} /> : <Candidate item={item} state={state} draft={draftOf(item)} cards={cards} categories={categories} timeZone={timeZone}
        busy={action.busy} error={errors[item.id]} editing={editing === item.id} selected={selected.includes(item.id)}
        toggleSelected={checked => setSelected(current => checked ? [...current, item.id] : current.filter(id => id !== item.id))}
        toggleEditing={() => setEditing(current => current === item.id ? "" : item.id)}
        change={patch => change(item, patch)} setField={(key, value) => setField(item, key, value)}
        ignoreReason={ignoreReasons[item.id] || ""}
        setIgnoreReason={value => setIgnoreReasons(current => ({ ...current, [item.id]: value }))}
        confirm={() => void submit("confirm", [item])} ignore={() => void submit("ignore", [item])}
        restore={() => void submit("restore", [item])} openCard={openCard} openEntry={openEntry} />}
    </article>)}
  </div>;

  return <Tabs label="收件箱状态" items={[{ value: "pending", label: "待处理" }, { value: "handled", label: "已处理" }]}
    value={state} onChange={value => { setState(value as "pending" | "handled"); setItems(undefined); }}>{queue}</Tabs>;
}

/** 新会话确认后补分析（ADR 0043）：等待数量 → 进度 → 结果；失败可重试。 */
function BackfillNotice({ status, busy, run }: { status: BackfillStatus; busy: boolean; run: (command: "start" | "dismiss") => void }) {
  const { job, last } = status;
  const running = job?.state === "running";
  const failed = !running && last && !last.ok;
  const skipped = (last?.skipped_old ?? status.skipped_old) ? `；另有 ${last?.skipped_old ?? status.skipped_old} 条超过 30 天，已跳过` : "";
  return <section aria-label="新会话补分析" aria-live="polite" className="grid gap-1.5 rounded-md border border-hairline bg-card p-3 text-sm">
    {!!status.messages && <p className="font-semibold">已保存的 {status.messages} 条消息等待补分析</p>}
    {running && <p className="text-ink-secondary">{job?.progress && job.progress.total > 1 ? `第 ${Math.min(job.progress.completed + 1, job.progress.total)}/${job.progress.total} 批 · ` : ""}{backfillStages[job?.stage ?? ""] || "准备中"} · 已用 {job?.elapsed_seconds ?? 0} 秒</p>}
    {failed && <p className="break-words text-ink-secondary">补分析失败：{last?.error || "未知原因"}。没有登记任何结果，消息仍在等待。</p>}
    {!running && last?.ok && <p className="text-ink-secondary">补分析完成：分析了 {last.messages ?? 0} 条消息，生成 {last.candidates ?? 0} 个候选{skipped}。</p>}
    {!running && !last?.ok && !failed && !!status.skipped_old && <p className="text-xs text-ink-muted">另有 {status.skipped_old} 条超过 30 天的消息，将被跳过。</p>}
    {!running && <div className="flex flex-wrap gap-2">
      {!!status.messages && <Button size="sm" variant={failed ? "primary" : "secondary"} disabled={busy} onClick={() => run("start")}>{failed ? "重试补分析" : "开始补分析"}</Button>}
      {last && <Button size="sm" variant="ghost" disabled={busy} onClick={() => run("dismiss")}>收起</Button>}
    </div>}
  </section>;
}

function Candidate({ item, state, draft, cards, categories, timeZone, busy, error, editing, selected, toggleSelected, toggleEditing,
  change, setField, ignoreReason, setIgnoreReason, confirm, ignore, restore, openCard, openEntry }: {
  item: CandidateItem; state: string; draft: Draft; cards: Overview["projects"]; categories: Overview["categories"]; timeZone?: string;
  busy: boolean; error?: string; editing: boolean; selected: boolean; toggleSelected: (checked: boolean) => void; toggleEditing: () => void;
  change: (patch: Partial<Draft>) => void; setField: (key: string, value: string) => void;
  ignoreReason: string; setIgnoreReason: (value: string) => void;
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

  return <>
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div className="min-w-0 break-words font-semibold">
        {pending ? <Checkbox checked={selected} onChange={toggleSelected} label={row.summary || "未命名候选"} /> : row.summary || "未命名候选"}
      </div>
      <div className="flex flex-wrap gap-1">
        <Badge>{row.source || "手动"}</Badge>
        {!pending && <Badge tone={row.state === "applied" ? "success" : "neutral"}>
          {row.state === "applied" && row.result ? resultNames[row.result.kind] : row.state === "ignored" ? "已忽略" : "历史记录"}
        </Badge>}
      </div>
    </div>
    {when && <p className="text-xs text-ink-muted">{when}{row.location ? ` · ${row.location}` : ""}</p>}
    {row.goal && <p className="break-words text-sm text-ink-secondary">{row.goal}</p>}
    {row.state === "ignored" && row.ignore_reason && <p className="text-xs text-ink-secondary">忽略原因：{row.ignore_reason}</p>}
    {row.review_reason && pending && <p className="text-xs text-ink-secondary">{row.review_reason}</p>}
    {row.evidence && <details className="text-xs text-ink-secondary">
      <summary className="cursor-pointer">来源消息{row.source_day && ` · ${row.source_day}`}</summary>
      <p className="mt-1 whitespace-pre-wrap break-words">{row.evidence}</p>
    </details>}
    {pending && row.source_text_unmatched && !row.source_text && <p className="text-xs text-ink-muted">
      没能在归档里核对到他人的原话，落卡时只有上面的概括，请对照来源消息。
    </p>}
    {!!row.source_text && <Field label="原文（原样写入，确认前可修改；超 3000 字截断）">
      {pending ? <Textarea rows={Math.min(10, (draft.sourceText ?? row.source_text).split("\n").length + 2)} aria-label="原文" className="text-xs"
        value={draft.sourceText ?? row.source_text} onChange={event => change({ sourceText: event.target.value })} />
        : <p className="whitespace-pre-wrap break-words text-xs text-ink-secondary">{row.source_text}</p>}
    </Field>}
    {!!row.attachments.length && <ul className="grid gap-1 text-sm" aria-label="附件">
      {row.attachments.map(path => <li key={path} className="min-w-0">
        {pending ? <Checkbox label={`${fileName(path)}（随确认挂上）`} checked={!draft.dropped.includes(path)}
          onChange={checked => change({ dropped: checked ? draft.dropped.filter(item => item !== path) : [...draft.dropped, path] })} />
          : <span className="break-all text-ink-secondary">{fileName(path)}</span>}
      </li>)}
    </ul>}
    {error && <Notice error>{error}</Notice>}
    {pending && <div className="grid gap-2 rounded-md bg-card p-2 sm:grid-cols-2">
      <Field label="落地方式">
        <Select aria-label="落地方式" value={draft.action} onChange={event => change({ action: event.target.value as LandingAction | "" })}>
          <option value="" disabled>请选择</option>
          {(Object.keys(landingNames) as LandingAction[]).map(name => <option key={name} value={name}>{landingNames[name]}</option>)}
        </Select>
      </Field>
      {draft.action === "append" && <Field label="目标行动卡">
        <Select aria-label="目标行动卡" value={draft.cardId} onChange={event => change({ cardId: event.target.value })}>
          <option value="" disabled>选择行动卡</option>
          {cards.map(card => <option key={card.id} value={card.id}>{card.name}</option>)}
        </Select>
      </Field>}
      {suggestion?.reason && <p className="text-xs text-ink-muted sm:col-span-2">建议：{suggestion.reason}</p>}
      {!!suggestion?.similar_entries.length && <p className="text-xs text-ink-muted sm:col-span-2">
        已有相似日程：{suggestion.similar_entries.map(entry => `${entry.title} ${entry.when.slice(0, 16).replace("T", " ")}`).join("、")}
      </p>}
    </div>}
    {pending && editing && <fieldset disabled={busy} className="grid gap-3 border-t border-hairline pt-3 sm:grid-cols-2">
      {draft.action === "append" ? <div className="sm:col-span-2"><Field label="追加的进展">
        <Textarea rows={2} aria-label="追加的进展" value={draft.progress ?? (row.goal || row.summary)} onChange={event => change({ progress: event.target.value })} />
      </Field></div> : <>
        <Field label="标题">
          <Input aria-label="标题" value={value("title", row.summary)}
            onChange={event => setField("title", event.target.value)} />
        </Field>
        <Field label="分类">
          <Select aria-label="分类" value={value("category", categories.some(category => category.id === row.category) ? row.category : "")}
            onChange={event => setField("category", event.target.value)}>
            <option value="">不设分类</option>{categories.map(category => <option key={category.id} value={category.id}>{category.name}</option>)}
          </Select>
        </Field>
        {draft.action === "entry" && <>
          <Field label="日程类型">
            <Select aria-label="日程类型" value={entryKind} onChange={event => setField("kind", event.target.value)}>
              <option value="event">活动</option><option value="todo">待办</option>
            </Select>
          </Field>
          {entryKind === "event" ? <>
            <DateTimeField label="开始时间" value={scheduleDateTime(value("start_at", row.start_at), timeZone)} dateOnly={false} timeZone={timeZone}
              onChange={next => setField("start_at", next)} />
            <DateTimeField label="结束时间" value={scheduleDateTime(value("end_at", row.end_at), timeZone)} dateOnly={false} timeZone={timeZone}
              onChange={next => setField("end_at", next)} />
            <Field label="地点"><Input aria-label="地点" value={value("location", row.location)} onChange={event => setField("location", event.target.value)} /></Field>
          </> : <DateTimeField label="截止时间" value={scheduleDateTime(value("due_at", row.due_at), timeZone)} dateOnly={false} optionalTime timeZone={timeZone}
            onChange={next => setField("due_at", next)} />}
        </>}
      </>}
    </fieldset>}
    <div className="flex flex-wrap gap-2">
      {pending && <>
        <Button size="sm" variant="ghost" onClick={toggleEditing}>{editing ? "收起" : "编辑"}</Button>
        <Input aria-label="忽略原因（可选）" placeholder="忽略原因（可选）" maxLength={400} className="w-48" value={ignoreReason}
          onChange={event => setIgnoreReason(event.target.value)} />
        <Button size="sm" variant="ghost" disabled={busy} onClick={ignore}>忽略</Button>
        <Button size="sm" disabled={busy || !ready} onClick={confirm}>
          {draft.action ? `确认：${landingNames[draft.action]}` : "确认"}
        </Button>
      </>}
      {row.state === "ignored" && <Button size="sm" variant="secondary" disabled={busy} onClick={restore}>恢复待处理</Button>}
      {row.state === "applied" && row.result && <Button size="sm" variant="secondary" onClick={() => {
        const result = row.result!;
        if (result.kind === "entry") openEntry(result.id);
        else openCard(result.id);
      }}>查看结果</Button>}
    </div>
  </>;
}

const stepStateNames: Record<string, string> = { todo: "待办", in_progress: "进行中", done: "完成" };

/** 助手回写的待核验条目：看清拟变更、来源后确认（应用到卡片）或退回（写原因，助手可见）。 */
function Verifying({ item, cards, busy, error, returning, reason, setReason, toggleReturning, confirm, giveBack, openCard }: {
  item: VerificationItem; cards: Overview["projects"]; busy: boolean; error?: string; returning: boolean; reason: string;
  setReason: (value: string) => void; toggleReturning: () => void; confirm: () => void; giveBack: () => void; openCard: (id: string) => void;
}) {
  const row = item.verification;
  const pending = row.state === "pending";
  const changes = row.changes;
  const stepText = (step: { id: string; text?: string }) => step.text || step.id;
  return <>
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div className="min-w-0 break-words font-semibold">{row.summary || "助手的回写"}</div>
      <div className="flex flex-wrap gap-1">
        <Badge tone="info">{row.agent || "未标识助手"}</Badge>
        {!pending && <Badge tone={row.state === "confirmed" ? "success" : "neutral"}>{row.state === "confirmed" ? "已确认" : "已退回"}</Badge>}
      </div>
    </div>
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <span className="text-ink-muted">行动卡</span>
      {item.card ? <>
        <Button size="sm" variant="ghost" onClick={() => openCard(item.card!.id)}>{item.card.name}</Button>
        <Status value={item.card.status} />
      </> : <span className="text-ink-secondary">已删除</span>}
    </div>
    <ul className="grid gap-1 rounded-md bg-card p-2 text-sm" aria-label="拟变更内容">
      {changes.progress && <li className="break-words">追加进展：{changes.progress}</li>}
      {changes.status && <li>卡片状态改为：{cardStates[changes.status] || changes.status}{item.card && item.card.status !== changes.status ? `（现为${cardStates[item.card.status] || item.card.status}）` : ""}</li>}
      {changes.steps?.map(step => <li key={step.id} className="break-words">
        步骤「{stepText(step)}」{step.status ? `改为${stepStateNames[step.status] || step.status}` : ""}{step.blocker !== undefined ? `，卡点：${step.blocker || "已清除"}` : ""}
      </li>)}
      {changes.attachments?.map(path => <li key={path} className="break-all">随确认挂上附件：{path}</li>)}
    </ul>
    <p className="text-xs text-ink-muted">
      {[row.dispatch_id && `派单 ${row.dispatch_id}`, row.session_id && `来源会话 ${row.session_id}`, row.created_at && row.created_at.slice(0, 16).replace("T", " ")].filter(Boolean).join(" · ")}
    </p>
    {row.state === "returned" && <p className="text-xs text-ink-secondary">退回原因：{row.return_reason || "未写原因"}（助手可读取）</p>}
    {error && <Notice error>{error}</Notice>}
    {pending && returning && <Field label="退回原因（助手能看到）">
      <Textarea rows={2} aria-label="退回原因" value={reason} placeholder="例如：证据不足，请补充测试结果" onChange={event => setReason(event.target.value)} />
    </Field>}
    {pending && <div className="flex flex-wrap gap-2">
      {returning && <Button size="sm" variant="secondary" disabled={busy} onClick={giveBack}>确认退回</Button>}
      <Button size="sm" variant="ghost" disabled={busy} onClick={toggleReturning}>{returning ? "取消退回" : "退回"}</Button>
      <Button size="sm" disabled={busy} onClick={confirm}>确认：应用到行动卡</Button>
    </div>}
  </>;
}

function PreferenceSuggestion({ item, categories, agents, busy, error, answer }: {
  item: PreferenceItem; categories: string[]; agents: string[]; busy: boolean; error?: string;
  answer: (command: "accept" | "dismiss", edit?: { scope: PreferenceScope; content: string }) => void;
}) {
  const row = item.preference;
  const [editing, setEditing] = useState(false);
  const [scope, setScope] = useState<PreferenceScope>(row.scope);
  const [content, setContent] = useState(row.content);
  const pending = row.state === "suggested";
  const ready = !!content.trim() && (scope.kind === "global" || !!scope.value);
  return <section aria-label={`派单偏好建议：${row.content}`} className="grid gap-2">
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div className="min-w-0 break-words font-semibold">{row.content}</div>
      <Badge>{scopeLabel(row.scope)}</Badge>
    </div>
    {row.evidence && <p className="text-xs text-muted-foreground">依据：{row.evidence}</p>}
    {editing && <div className="grid gap-2">
      <ScopePicker scope={scope} categories={categories} agents={agents} onChange={setScope} />
      <Textarea rows={2} aria-label="偏好内容" value={content} onChange={event => setContent(event.target.value)} />
    </div>}
    {error && <Notice error>{error}</Notice>}
    {pending && <div className="flex flex-wrap justify-end gap-2">
      <Button size="sm" variant="secondary" disabled={busy} onClick={() => answer("dismiss")}>不要</Button>
      <Button size="sm" variant="secondary" disabled={busy} onClick={() => setEditing(value => !value)}>{editing ? "收起" : "修改"}</Button>
      <Button size="sm" disabled={busy || !ready} onClick={() => answer("accept", editing ? { scope, content } : undefined)}>
        {editing ? "采用修改后的偏好" : "采用"}</Button>
    </div>}
  </section>;
}
