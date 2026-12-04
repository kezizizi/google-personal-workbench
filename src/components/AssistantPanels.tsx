import { useEffect, useRef, useState } from "react";
import { RefreshCw, Send } from "lucide-react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { apiGet, apiPost } from "@/lib/api";
import type { Overview } from "@/lib/model";
import { Badge, Button, ScrollArea, Separator, Textarea } from "./ui/controls";
import { Tabs } from "./ui/overlays";
import { Field, Notice, useAction } from "./shared";

const sections = ["① 今日与 48h 日程速览", "② 今日行动建议", "③ 需你拍板 / 回复", "④ 新增硬 DDL / 突发变动", "⑤ 自动执行回执"];

const markdownComponents: Components = {
  h1: ({ children }) => <h3 className="mt-1 text-base font-semibold">{children}</h3>,
  h2: ({ children }) => <h3 className="mt-1 text-[15px] font-semibold">{children}</h3>,
  h3: ({ children }) => <h4 className="mt-1 text-sm font-semibold">{children}</h4>,
  p: ({ children }) => <p className="whitespace-pre-wrap break-words">{children}</p>,
  strong: ({ children }) => <strong className="font-semibold text-foreground">{children}</strong>,
  em: ({ children }) => <em className="italic">{children}</em>,
  ul: ({ children }) => <ul className="list-disc space-y-1 pl-5">{children}</ul>,
  ol: ({ children }) => <ol className="list-decimal space-y-1 pl-5">{children}</ol>,
  li: ({ children }) => <li className="break-words">{children}</li>,
  blockquote: ({ children }) => <blockquote className="border-l-2 border-primary/40 pl-3 text-slate">{children}</blockquote>,
  a: ({ href, children }) => <a href={href} target="_blank" rel="noreferrer" className="break-all text-primary underline underline-offset-2">{children}</a>,
  code: ({ className, children }) => <code className={`rounded bg-muted px-1 py-0.5 font-mono text-[0.85em] ${className || ""}`}>{children}</code>,
  pre: ({ children }) => <pre className="overflow-x-auto rounded-input bg-muted p-3 text-xs leading-relaxed [&>code]:bg-transparent [&>code]:p-0">{children}</pre>,
  table: ({ children }) => <div className="overflow-x-auto"><table className="w-full border-collapse text-left text-xs">{children}</table></div>,
  thead: ({ children }) => <thead className="bg-muted">{children}</thead>,
  th: ({ children }) => <th className="border border-[var(--border-hairline)] px-2 py-1 font-semibold">{children}</th>,
  td: ({ children }) => <td className="border border-[var(--border-hairline)] px-2 py-1 align-top">{children}</td>,
  hr: () => <hr className="border-[var(--border-hairline)]" />,
};

function Markdown({ content }: { content: string }) {
  return <div className="grid gap-2 break-words text-sm leading-relaxed text-slate">
    <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>{content}</ReactMarkdown>
  </div>;
}

export function BriefPanel({ overview, refresh }: { overview?: Overview; refresh: () => Promise<void> }) {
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
  return <div className="grid gap-4">
    <div className="flex flex-wrap items-center justify-between gap-2">
      {current?.human_brief?.filename && <Badge>{current.human_brief.filename.split("_")[0]}</Badge>}
      <Button variant="secondary" className="ml-auto" disabled={action.busy} onClick={() => void action.run(async () => {
        setMessage("");
        const result = await apiPost<Pick<Overview, "human_brief" | "brief_generation"> & { ok?: boolean; skipped?: string; error?: string }>("/api/brief/refresh");
        if (result.skipped === "recent_attempt") { setMessage("30 秒内已有刷新请求，请稍后再试。"); return; }
        if (result.human_brief) setBrief(result);
        if (result.ok === false) throw new Error(result.error || "简报暂未生成。");
        await refresh();
      })}><RefreshCw className="size-4" />{action.busy ? "正在生成" : "手动刷新"}</Button>
    </div>
    {(message || action.error) && <Notice error={!!action.error}>{action.error || message}</Notice>}
    {current?.brief_generation?.mode === "local_fallback" && <Notice>{`当前使用本地简报模板${current.brief_generation.error ? ` · ${current.brief_generation.error}` : ""}`}</Notice>}
    {!content && <Notice>今天还没有简报。可以从本地日程和行动卡生成。</Notice>}
    {content && (isStructured ? sections.map(title => <section className="grid gap-2 rounded-node bg-secondary p-4" key={title}>
      <h3 className="text-sm font-semibold">{title}</h3>
      <Markdown content={markdown.get(title) || "暂无"} />
    </section>) : <Markdown content={content} />)}
  </div>;
}
type Message = { role: "user" | "assistant"; content: string };
type History = { messages: Message[]; model_label?: string };

export function AssistantPanel() {
  const [tab, setTab] = useState("chat");
  const [message, setMessage] = useState("");
  const [history, setHistory] = useState<History>();
  const [memory, setMemory] = useState<string>();
  const [memoryNotice, setMemoryNotice] = useState("");
  const [fallback, setFallback] = useState("");
  const [thinking, setThinking] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);
  const action = useAction();
  useEffect(() => { void action.run(async () => { setHistory(await apiGet<History>("/api/llm/chat/history")); }); }, []);
  useEffect(() => {
    bottomRef.current?.scrollIntoView?.({ behavior: "smooth", block: "end" });
  }, [history?.messages.length, thinking]);
  const openTab = (value: string) => {
    setTab(value);
    if (value === "memory" && memory === undefined) void action.run(async () => {
      setMemory((await apiGet<{ content: string }>("/api/memory")).content);
    });
  };
  const send = () => {
    const text = message.trim();
    if (!text || action.busy) return;
    setFallback("");
    setMessage("");
    setThinking(true);
    setHistory(current => ({ ...current, messages: [...(current?.messages || []), { role: "user", content: text }] }));
    void action.run(async () => {
      try {
        const result = await apiPost<{ ok: boolean; mode: string; reply: string; error?: string; fallback_reason?: string }>("/api/llm/chat", { message: text });
        if (result.mode === "unavailable" || !result.ok) throw new Error(result.error || result.reply || "助手暂不可用。");
        if (result.mode === "context_fallback") setFallback("当前使用上下文降级模式" + (result.fallback_reason ? ` · ${result.fallback_reason}` : ""));
        setHistory(current => ({ ...current, messages: [...(current?.messages || []), { role: "assistant", content: result.reply }] }));
      } finally {
        setThinking(false);
      }
    });
  };
  return <Tabs items={[{ value: "chat", label: "对话" }, { value: "memory", label: "个人记忆" }]} value={tab} onChange={openTab}>
    <div className="grid gap-3">
      {action.error && <Notice error>{action.error}</Notice>}
      {tab === "memory" ? <>
        <Field label="个人记忆"><Textarea rows={13} value={memory || ""} disabled={memory === undefined} maxLength={16000} onChange={event => { setMemory(event.target.value); setMemoryNotice(""); }} /></Field>
        <Button className="justify-self-start" disabled={action.busy || memory === undefined} onClick={() => void action.run(async () => {
          await apiPost("/api/memory", { content: memory });
          setMemoryNotice("记忆已保存");
        })}>保存记忆</Button>
        {memoryNotice && <Notice>{memoryNotice}</Notice>}
      </> : <>
        <div className="flex items-center justify-between gap-2"><Badge tone={history?.model_label ? "sage" : "neutral"}>{history?.model_label || "模型未配置"}</Badge>
          <Button size="sm" variant="ghost" disabled={action.busy || !history?.messages.length} onClick={() => void action.run(async () => {
            await apiPost("/api/llm/chat/clear");
            setHistory(current => ({ ...current, messages: [] }));
            setFallback("");
          })}>清空对话</Button></div>
        {fallback && <Notice>{fallback}</Notice>}
        <ScrollArea className="grid max-h-[60dvh] gap-3">
          {!history?.messages.length && !thinking && <Notice>可以询问行动卡、日程、简报和已采集消息。</Notice>}
          {history?.messages.slice(-30).map((row, index) => <article className="grid gap-1 rounded-node bg-secondary p-3" key={index}>
            <span className="text-xs font-semibold text-slate">{row.role === "user" ? "你" : "助手"}</span>
            {row.role === "assistant" ? <Markdown content={row.content} /> :
              <p className="whitespace-pre-wrap break-words text-sm leading-relaxed">{row.content}</p>}
          </article>)}
          {thinking && <article className="grid gap-1 rounded-node bg-secondary p-3" aria-live="polite">
            <span className="text-xs font-semibold text-slate">助手</span>
            <p className="animate-pulse text-sm leading-relaxed text-slate">助手正在思考中...</p>
          </article>}
          <div ref={bottomRef} />
        </ScrollArea>
        <Separator />
        <form className="grid gap-2" onSubmit={event => { event.preventDefault(); send(); }}>
          <Textarea value={message} onChange={event => setMessage(event.target.value)} rows={3} maxLength={4000} aria-label="消息" placeholder="给助手发消息…" />
          <Button type="submit" className="justify-self-end" disabled={action.busy || !message.trim()}><Send className="size-4" />发送</Button>
        </form>
      </>}
    </div>
  </Tabs>;
}
