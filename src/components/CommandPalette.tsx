import { useEffect, useRef, useState } from "react";
import { Send } from "lucide-react";
import { api } from "@/lib/api";
import type { ChatMessage, AssistantProposal } from "@/lib/apiTypes";
import { readPaletteContext } from "@/lib/paletteContext";
import { Badge, Button, ScrollArea, Textarea } from "@/components/ui";
import { Notice, useAction } from "./shared";
import { Markdown } from "./AssistantPanels";
import { ProposalCard } from "./ProposalCard";
import { DispatchCopilot } from "./DispatchCopilot";

type Turn = ChatMessage & { proposals?: AssistantProposal[] };

/**
 * 命令面板（ADR 0027）：任何页面用 Ctrl/⌘+K 唤出，每次提问附带当前上下文；助手想改任何数据都以提议卡呈现。
 * 打开时先把上次遗留在面板里的提议转入收件箱；关闭时仍未答复的也转入收件箱。
 */
export function CommandPalette({ view, cardId, refresh }: { view: string; cardId?: string; refresh: () => Promise<void> }) {
  const [message, setMessage] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [model, setModel] = useState("");
  const [fallback, setFallback] = useState("");
  const [thinking, setThinking] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const bottomRef = useRef<HTMLDivElement>(null);
  const load = useAction();
  const action = useAction();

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
        if (command === "apply" && proposal.tool === "save_identity_profile") {
          window.dispatchEvent(new Event("identity-profile-changed"));
        }
        await refresh();
      }
    });
  }

  return <div className="grid gap-3">
    <div className="flex items-center justify-between gap-2">
      <Badge tone={model ? "success" : "neutral"}>{model || "模型未配置"}</Badge>
      {view === "settings" && <Button size="sm" variant="secondary" disabled={action.busy}
        onClick={() => send("请帮我起草身份档案。只写简短具体的身份。请先问我缺少的称呼、角色或单位，也可以请我贴上本人发过的消息供参考。")}>起草身份档案</Button>}
      <Button size="sm" variant="ghost" disabled={action.busy || !turns.length} onClick={() => void action.run(async () => {
        await api.clearChat(); setTurns([]); setFallback("");
      })}>清空对话</Button>
    </div>
    {fallback && <Notice>{fallback}</Notice>}
    <p className="text-xs text-ink-muted">服务商与模型见上方。查询微信时，助手可使用采集规则允许分析的归档消息。</p>
    {(load.error || action.error) && <Notice error>{load.error || action.error}</Notice>}
    {cardId && <>
      <div className="flex flex-wrap gap-2" aria-label="派单副驾驶">
        <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => send("帮我给这张卡派单：先检查完成标准是否齐全，再预览提示词，由我确认后再派。")}>派单这张卡</Button>
        <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => send("总结这张卡最近一次派单的结果，并带我处理待核验的进展。")}>总结最近派单</Button>
      </div>
      <DispatchCopilot cardId={cardId} refresh={refresh} />
    </>}
    {!cardId && <Button size="sm" variant="secondary" className="justify-self-start" disabled={action.busy}
      onClick={() => send("帮我设置微信采集范围。先问我各类会话里的角色和应如何处理，再给出一组规则供我确认。")}>设置微信采集范围</Button>}
    <ScrollArea className="grid max-h-scroll gap-3" aria-label="对话">
      {!turns.length && !thinking && <Notice>直接说想做的事，例如“下周三下午三点组会”。助手只会给出提议卡，由你决定是否应用。</Notice>}
      {turns.slice(-30).map((turn, index) => <article className="grid gap-2 rounded-md bg-secondary p-3" key={index}>
        <span className="text-xs font-semibold text-ink-secondary">{turn.role === "user" ? "你" : "助手"}</span>
        {turn.role === "assistant" ? <Markdown content={turn.content} /> : <p className="whitespace-pre-wrap break-words text-sm leading-relaxed">{turn.content}</p>}
        {turn.proposals?.map(proposal => <ProposalCard key={proposal.id} proposal={proposal} busy={action.busy} error={errors[proposal.id]}
          apply={args => void answer("apply", proposal, args)} dismiss={() => void answer("dismiss", proposal)} />)}
      </article>)}
      {thinking && <article className="grid gap-1 rounded-md bg-secondary p-3" aria-live="polite">
        <span className="text-xs font-semibold text-ink-secondary">助手</span>
        <p className="animate-pulse text-sm leading-relaxed text-ink-secondary">助手正在思考中...</p>
      </article>}
      <div ref={bottomRef} />
    </ScrollArea>
    <form className="grid gap-2" onSubmit={event => { event.preventDefault(); send(); }}>
      <Textarea value={message} onChange={event => setMessage(event.target.value)} rows={3} maxLength={4000} aria-label="消息" placeholder="问点什么，或说一件要记的事…"
        onKeyDown={event => { if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); send(); } }} />
      <Button type="submit" className="justify-self-end" disabled={action.busy || !message.trim()}><Send className="size-4" />发送</Button>
    </form>
  </div>;
}
