import { useEffect, useState } from "react";
import { RefreshCw, Send } from "lucide-react";
import { apiGet, apiPost } from "@/lib/api";
import type { Overview } from "@/lib/model";
import { uiText } from "@/lib/utils";
import { Badge, Button, ScrollArea, Separator, Textarea } from "./ui/controls";
import { Tabs } from "./ui/overlays";
import { Field, Notice, useAction } from "./shared";

const sections = ["① 今日与 48h 日程速览", "② 今日行动建议", "③ 需你拍板 / 回复", "④ 新增硬 DDL / 突发变动", "⑤ 自动执行回执"];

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
      <h3 className="text-sm font-semibold">{uiText(title)}</h3>
      <p className="whitespace-pre-wrap break-words text-sm leading-relaxed text-slate">{uiText(markdown.get(title) || "暂无")}</p>
    </section>) : <p className="whitespace-pre-wrap break-words text-sm leading-relaxed text-slate">{content}</p>)}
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
  const action = useAction();
  useEffect(() => { void action.run(async () => { setHistory(await apiGet<History>("/api/llm/chat/history")); }); }, []);
  const openTab = (value: string) => {
    setTab(value);
    if (value === "memory" && memory === undefined) void action.run(async () => {
      setMemory((await apiGet<{ content: string }>("/api/memory")).content);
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
          {!history?.messages.length && <Notice>可以询问行动卡、日程、简报和已采集消息。</Notice>}
          {history?.messages.slice(-30).map((row, index) => <article className="grid gap-1 rounded-node bg-secondary p-3" key={index}>
            <span className="text-xs font-semibold text-slate">{row.role === "user" ? "你" : "助手"}</span>
            <p className="whitespace-pre-wrap break-words text-sm leading-relaxed">{uiText(row.content)}</p>
          </article>)}
        </ScrollArea>
        <Separator />
        <form className="grid gap-2" onSubmit={event => {
          event.preventDefault();
          void action.run(async () => {
            setFallback("");
            const result = await apiPost<{ ok: boolean; mode: string; reply: string; error?: string; fallback_reason?: string }>("/api/llm/chat", { message: message.trim() });
            if (result.mode === "unavailable" || !result.ok) throw new Error(result.error || result.reply || "助手暂不可用。");
            if (result.mode === "context_fallback") setFallback("当前使用上下文降级模式" + (result.fallback_reason ? ` · ${result.fallback_reason}` : ""));
            setHistory(current => ({ ...current, messages: [...(current?.messages || []), { role: "user", content: message.trim() }, { role: "assistant", content: result.reply }] }));
            setMessage("");
          });
        }}>
          <Textarea value={message} onChange={event => setMessage(event.target.value)} rows={3} maxLength={4000} aria-label="消息" placeholder="给助手发消息…" />
          <Button type="submit" className="justify-self-end" disabled={action.busy || !message.trim()}><Send className="size-4" />发送</Button>
        </form>
      </>}
    </div>
  </Tabs>;
}
