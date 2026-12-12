import { useEffect, useMemo, useRef, useState } from "react";
import { CircleHelp, RefreshCw, Send } from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api } from "@/lib/api";
import type { AgentEvent, AssistantProposal, ChatMessage, VerificationItem } from "@/lib/apiTypes";
import type { Overview } from "@/lib/model";
import { paletteShortcuts, readPaletteContext, readSettingsTab } from "@/lib/paletteContext";
import { useRuns } from "@/hooks/useRuns";
import { useAction } from "./shared";
import { sections } from "./AssistantPanels";
import { openQuestion } from "./DispatchCopilot";
import { NextProposal } from "./NextInboxSuggestions";
import { InboxTag } from "./NextInboxParts";
import { NextButton, NextDisabledReason, NextEmpty, NextNotice } from "./next-ui";

/** 助手与简报的 Markdown：只换样式，渲染规则与旧版一致（外链新窗口打开）。 */
export function NextMarkdown({ content }: { content: string }) {
  return <div className="nov-md">
    <ReactMarkdown remarkPlugins={[remarkGfm]}
      components={{ a: ({ href, children }) => <a href={href} target="_blank" rel="noreferrer">{children}</a> }}>{content}</ReactMarkdown>
  </div>;
}

/** 每日简报（SHELL-03）：标准五段按区块展示，否则整段 Markdown；手动刷新 30 秒内只提示不重复生成。 */
export function NextBriefPanel({ overview, model, refresh }: { overview?: Overview; model?: string; refresh: () => Promise<void> }) {
  const action = useAction();
  const [message, setMessage] = useState("");
  const [brief, setBrief] = useState<Pick<Overview, "human_brief" | "brief_generation">>();
  const current = brief || overview;
  const content = current?.human_brief?.content || "";
  const markdown = new Map(content.split(/^##[ \t]+/m).slice(1).map(part => {
    const [heading, ...body] = part.split("\n");
    return [heading.trim(), body.join("\n").trim()];
  }));
  const isStructured = sections.every(title => markdown.has(title));
  return <div className="nov-stack">
    <div className="nov-row">
      {current?.human_brief?.filename && <InboxTag>{current.human_brief.filename.split("_")[0]}</InboxTag>}
      <NextButton data-feature="SHELL-03.02" variant="secondary" size="sm" className="nov-push" disabled={action.busy} onClick={() => void action.run(async () => {
        setMessage("");
        const result = await api.refreshBrief();
        if (result.skipped === "recent_attempt") { setMessage("30 秒内已有刷新请求，请稍后再试。"); return; }
        if (result.human_brief) setBrief(result);
        if (result.ok === false) throw new Error(result.error || "简报暂未生成。");
        await refresh();
      })}><RefreshCw className={`size-4${action.busy ? " nov-spin" : ""}`} aria-hidden="true" />{action.busy ? "正在生成" : "手动刷新"}</NextButton>
    </div>
    <p className="nov-hint">基于当前行动卡、日程与待办生成。服务商与模型 · {model || "未配置"}</p>
    {action.error && <NextNotice tone="danger">{action.error}</NextNotice>}
    {message && !action.error && <NextNotice>{message}</NextNotice>}
    {current?.brief_generation?.mode === "local_fallback" && <NextNotice tone="attention">
      {`当前使用本地简报模板${current.brief_generation.error ? ` · ${current.brief_generation.error}` : ""}`}</NextNotice>}
    {!content && <NextEmpty variant="card">今天还没有简报。可以从本地日程和行动卡生成。</NextEmpty>}
    {content && (isStructured ? sections.map(title => <section className="nov-card" key={title}>
      <h3 className="nov-card-title">{title}</h3>
      <NextMarkdown content={markdown.get(title) || "暂无"} />
    </section>) : <NextMarkdown content={content} />)}
  </div>;
}

type Turn = ChatMessage & { proposals?: AssistantProposal[] };

/** 命令面板（SHELL-04，ADR 0027）：与旧版相同的对话、提议卡与关闭时转入收件箱规则，只换样式；快捷指令按所在页面显示。 */
export function NextCommandPalette({ view, cardId, routeTab, refresh }: { view: string; cardId?: string; routeTab?: string; refresh: () => Promise<void> }) {
  const [message, setMessage] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [model, setModel] = useState("");
  const [fallback, setFallback] = useState("");
  const [thinking, setThinking] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const bottomRef = useRef<HTMLDivElement>(null);
  const load = useAction();
  const action = useAction();
  const [settingsTab] = useState(() => readSettingsTab(routeTab)); // 面板是模态的，打开期间标签不会变
  const shortcuts = paletteShortcuts(view, cardId, settingsTab, true);

  useEffect(() => {
    void load.run(async () => {
      await api.inboxProposals({ action: "defer" });
      const history = await api.chatHistory();
      setModel(history.model_label || "");
      setTurns(history.messages);
    });
    return () => { void api.inboxProposals({ action: "defer" }).then(refresh).catch(() => undefined); };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { bottomRef.current?.scrollIntoView?.({ behavior: "smooth", block: "end" }); }, [turns.length, thinking]);

  const replace = (proposal: AssistantProposal) => setTurns(current => current.map(turn =>
    turn.proposals ? { ...turn, proposals: turn.proposals.map(item => item.id === proposal.id ? proposal : item) } : turn));

  function send(preset?: string) {
    const text = (preset ?? message).trim();
    if (!text || action.busy) return;
    setFallback("");
    if (preset === undefined) setMessage("");
    setThinking(true);
    setTurns(current => [...current, { role: "user", content: text }]);
    void action.run(async () => {
      try {
        const result = await api.chat({ message: text, context: readPaletteContext(view, cardId) });
        if (result.mode === "unavailable" || !result.ok) throw new Error(result.error || result.reply || "助手暂不可用。");
        if (result.mode === "context_fallback") setFallback("当前使用上下文降级模式" + (result.fallback_reason ? ` · ${result.fallback_reason}` : ""));
        setTurns(current => [...current, { role: "assistant", content: result.reply, proposals: result.proposals }]);
      } finally { setThinking(false); }
    });
  }

  async function answer(command: "apply" | "dismiss", proposal: AssistantProposal, args?: Record<string, unknown>) {
    await action.run(async () => {
      const { results } = await api.inboxProposals({ action: command, items: [
        { id: proposal.id, expected_revision: proposal.revision, ...(args ? { arguments: args } : {}) }] });
      const result = results[0];
      if (result.proposal) replace(result.proposal);
      setErrors(current => ({ ...current, [proposal.id]: result.ok ? "" : result.error || "处理失败" }));
      if (result.ok) {
        if (command === "apply" && proposal.tool === "save_identity_profile") window.dispatchEvent(new Event("identity-profile-changed"));
        await refresh();
      }
    });
  }

  const reason = "message-send-reason";
  const clearReason = "chat-clear-reason";
  return <div className="nov-stack">
    <div className="nov-row">
      <InboxTag tone={model ? "success" : "muted"}>{model || "模型未配置"}</InboxTag>
      <div className="nov-row nov-push">
        {shortcuts.identity && <NextButton data-feature="SHELL-04.04" size="sm" disabled={action.busy}
          onClick={() => send("请帮我起草身份档案。只写简短具体的身份。请先问我缺少的称呼、角色或单位，也可以请我贴上本人发过的消息供参考。")}>起草身份档案</NextButton>}
        {!turns.length && <NextDisabledReason id={clearReason}>还没有对话</NextDisabledReason>}
        <NextButton data-feature="SHELL-04.03" size="sm" variant="ghost" disabled={action.busy || !turns.length} aria-describedby={!turns.length ? clearReason : undefined} onClick={() => void action.run(async () => {
          await api.clearChat(); setTurns([]); setFallback("");
        })}>清空对话</NextButton>
      </div>
    </div>
    {fallback && <NextNotice>{fallback}</NextNotice>}
    <p className="nov-hint">服务商与模型见上方。查询微信时，助手可使用采集规则允许分析的归档消息。</p>
    {(load.error || action.error) && <NextNotice tone="danger">{load.error || action.error}</NextNotice>}
    {shortcuts.dispatch && cardId && <>
      <div className="nov-row" role="group" aria-label="派单副驾驶" data-feature="SHELL-04.04">
        <NextButton size="sm" disabled={action.busy} onClick={() => send("帮我给这张卡派单：先检查完成标准是否齐全，再预览提示词，由我确认后再派。")}>派单这张卡</NextButton>
        <NextButton size="sm" disabled={action.busy} onClick={() => send("总结这张卡最近一次派单的结果，并带我处理待核验的进展。")}>总结最近派单</NextButton>
      </div>
      <NextDispatchCopilot cardId={cardId} refresh={refresh} />
    </>}
    {shortcuts.scope && <NextButton data-feature="SHELL-04.04" size="sm" className="nov-self-start" disabled={action.busy}
      onClick={() => send("帮我设置微信采集范围。先问我各类会话里的角色和应如何处理，再给出一组规则供我确认。")}>设置微信采集范围</NextButton>}
    <div role="region" aria-label="对话" tabIndex={0} className="nov-log">
      {!turns.length && !thinking && <NextEmpty variant="card">直接说想做的事，例如“下周三下午三点组会”。助手只会给出提议卡，由你决定是否应用。</NextEmpty>}
      {turns.slice(-30).map((turn, index) => <article className={`nov-turn${turn.role === "user" ? " is-user" : ""}`} key={index}>
        <span className="nov-turn-who">{turn.role === "user" ? "你" : "助手"}</span>
        {turn.role === "assistant" ? <NextMarkdown content={turn.content} /> : <p className="nov-turn-text">{turn.content}</p>}
        {turn.proposals?.map(proposal => <div key={proposal.id} data-feature="SHELL-04.05">
          <NextProposal proposal={proposal} busy={action.busy} error={errors[proposal.id]}
            apply={args => void answer("apply", proposal, args)} dismiss={() => void answer("dismiss", proposal)} /></div>)}
      </article>)}
      {thinking && <article className="nov-turn" aria-live="polite">
        <span className="nov-turn-who">助手</span>
        <p className="nov-turn-text nov-pulse">助手正在思考中...</p>
      </article>}
      <div ref={bottomRef} />
    </div>
    <form className="nov-form" onSubmit={event => { event.preventDefault(); send(); }}>
      <textarea data-feature="SHELL-04.02" className="next-field-textarea" value={message} onChange={event => setMessage(event.target.value)} rows={3} maxLength={4000}
        aria-label="消息" placeholder="问点什么，或说一件要记的事…" aria-describedby={!message.trim() ? reason : undefined}
        onKeyDown={event => { if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); send(); } }} />
      <div className="nov-row nov-end">
        {!message.trim() && <NextDisabledReason id={reason}>请先输入消息</NextDisabledReason>}
        <NextButton type="submit" variant="primary" disabled={action.busy || !message.trim()} aria-describedby={!message.trim() ? reason : undefined}><Send className="size-4" aria-hidden="true" />发送</NextButton>
      </div>
    </form>
  </div>;
}

const stateLabel: Record<string, string> = { running: "运行中", done: "已结束", failed: "失败", interrupted: "已中断" };
const ORCA_POLL_MS = 3000;

/** 派单副驾驶的派单栏（SHELL-04.06/04.07）：Orca 提问回答，以及最近一次内置运行的回答与待核验处理。 */
function NextDispatchCopilot({ cardId, refresh }: { cardId: string; refresh: () => Promise<void> }) {
  return <>
    <NextOrcaQuestion cardId={cardId} />
    <NextRunBoard cardId={cardId} refresh={refresh} />
  </>;
}

function NextOrcaQuestion({ cardId }: { cardId: string }) {
  const [open, setOpen] = useState<{ dispatchId: string; question: string } | null>(null);
  const [answer, setAnswer] = useState("");
  const [sent, setSent] = useState(false);
  const action = useAction();

  const read = useMemo(() => async (signal?: AbortSignal) => {
    const { items } = await api.dispatchHistory({ project_id: cardId, limit: "10" }, signal);
    const orca = items.find(item => item.channel === "orca");
    if (!orca) return null;
    const status = await api.dispatchStatus({ project_id: cardId, dispatch_id: orca.id });
    return status.pending_question ? { dispatchId: orca.id, question: status.pending_question } : null;
  }, [cardId]);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      try { setOpen(await read(controller.signal)); } catch { /* 下一轮再读 */ }
      if (!controller.signal.aborted) timer = setTimeout(() => void tick(), ORCA_POLL_MS);
    };
    void tick();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [read]);

  if (!open) return sent ? <p role="status" className="nov-hint">回答已记下，助手下次读取卡片时会收到。</p> : null;
  const reply = () => action.run(async () => {
    await api.answerOrcaDispatch({ project_id: cardId, dispatch_id: open.dispatchId, text: answer.trim() });
    setAnswer("");
    setSent(true);
    setOpen(await read());
  });
  return <section aria-label="Orca 派单的提问" data-feature="SHELL-04.06" className="nov-card">
    <div className="nov-row">
      <h3 className="nov-card-title">Orca 派单 · 助手提问</h3>
      <InboxTag tone="attention">等你回答</InboxTag>
    </div>
    {action.error && <NextNotice tone="danger">{action.error}</NextNotice>}
    <p className="nov-question"><CircleHelp className="size-4" aria-hidden="true" />助手问：{open.question}</p>
    <textarea rows={2} aria-label="回答 Orca 助手的提问" className="next-field-textarea" value={answer} onChange={event => setAnswer(event.target.value)}
      placeholder="回答会记到卡片动态，助手通过回写通道读取" />
    <NextButton variant="primary" size="sm" className="nov-self-end" disabled={action.busy || !answer.trim()} onClick={() => void reply()}>转达给助手</NextButton>
  </section>;
}

function NextRunBoard({ cardId, refresh }: { cardId: string; refresh: () => Promise<void> }) {
  const [selected, setSelected] = useState("");
  const { runs, events, reload } = useRuns(selected);
  const run = useMemo(() => runs.filter(item => item.card_id === cardId)[0], [runs, cardId]);
  const [answer, setAnswer] = useState("");
  const [pending, setPending] = useState<VerificationItem[]>([]);
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const action = useAction();
  const question = run ? run.open_question || openQuestion(events as AgentEvent[]) : "";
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

  return <section aria-label="派单进展" data-feature="SHELL-04.07" className="nov-card">
    <div className="nov-row">
      <h3 className="nov-card-title">最近一次派单 · {run.agent}</h3>
      <InboxTag tone={run.state === "running" ? "success" : run.state === "failed" ? "danger" : "muted"}>{stateLabel[run.state] || run.state}</InboxTag>
    </div>
    {action.error && <NextNotice tone="danger">{action.error}</NextNotice>}
    {question && <div className="nov-stack">
      <p className="nov-question"><CircleHelp className="size-4" aria-hidden="true" />助手问：{question}</p>
      <textarea rows={2} aria-label="回答助手的提问" className="next-field-textarea" value={answer} onChange={event => setAnswer(event.target.value)} placeholder="回答会直接送到助手" />
      <NextButton variant="primary" size="sm" className="nov-self-end" disabled={action.busy || !answer.trim()} onClick={() => void reply()}>送达助手</NextButton>
    </div>}
    {finished && !question && <div className="nov-stack" role="group" aria-label="派单结果">
      {run.error && <NextNotice tone="danger">{run.error}</NextNotice>}
      <p className="nov-turn-text">{conclusion || "助手没有给出结论。"}</p>
      {pending.length > 0 ? <div className="nov-stack">
        <span className="nov-hint">待核验进展（{pending.length}）：助手回写的内容确认后才会写进卡片</span>
        {pending.map(item => <div key={item.id} className="nov-sub">
          <p className="nov-turn-text">{item.title}</p>
          <textarea rows={1} aria-label="退回原因" className="next-field-textarea" value={reasons[item.id] ?? ""} placeholder="退回时写明原因（可不填）"
            onChange={event => setReasons(current => ({ ...current, [item.id]: event.target.value }))} />
          <div className="nov-row nov-end">
            <NextButton size="sm" variant="ghost" disabled={action.busy} onClick={() => void settle(item, "return")}>退回</NextButton>
            <NextButton size="sm" variant="primary" disabled={action.busy} onClick={() => void settle(item, "confirm")}>确认</NextButton>
          </div>
        </div>)}
      </div> : <p className="nov-hint">这次派单没有待核验的进展。</p>}
    </div>}
  </section>;
}
