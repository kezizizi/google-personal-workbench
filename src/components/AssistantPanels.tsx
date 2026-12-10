import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { api } from "@/lib/api";
import type { Overview } from "@/lib/model";
import { Badge, Button, Textarea } from "@/components/ui";
import { Field, Notice, useAction } from "./shared";

const sections = ["① 今日与 48h 日程速览", "② 今日行动建议", "③ 需你拍板 / 回复", "④ 新增硬 DDL / 突发变动", "⑤ 自动执行回执"];

const markdownComponents: Components = {
  h1: ({ children }) => <h3 className="mt-1 text-base font-semibold">{children}</h3>,
  h2: ({ children }) => <h3 className="mt-1 text-base font-semibold">{children}</h3>,
  h3: ({ children }) => <h4 className="mt-1 text-sm font-semibold">{children}</h4>,
  p: ({ children }) => <p className="whitespace-pre-wrap break-words">{children}</p>,
  strong: ({ children }) => <strong className="font-semibold text-foreground">{children}</strong>,
  em: ({ children }) => <em className="italic">{children}</em>,
  ul: ({ children }) => <ul className="list-disc space-y-1 pl-5">{children}</ul>,
  ol: ({ children }) => <ol className="list-decimal space-y-1 pl-5">{children}</ol>,
  li: ({ children }) => <li className="break-words">{children}</li>,
  blockquote: ({ children }) => <blockquote className="border-l-2 border-primary/40 pl-3 text-ink-secondary">{children}</blockquote>,
  a: ({ href, children }) => <a href={href} target="_blank" rel="noreferrer" className="break-all text-primary underline underline-offset-2">{children}</a>,
  code: ({ className, children }) => <code className={`rounded bg-muted px-1 py-0.5 font-mono text-sm ${className || ""}`}>{children}</code>,
  pre: ({ children }) => <pre className="overflow-x-auto rounded-md bg-muted p-3 text-xs leading-relaxed [&>code]:bg-transparent [&>code]:p-0">{children}</pre>,
  table: ({ children }) => <div className="overflow-x-auto"><table className="w-full border-collapse text-left text-xs">{children}</table></div>,
  thead: ({ children }) => <thead className="bg-muted">{children}</thead>,
  th: ({ children }) => <th className="border border-hairline px-2 py-1 font-semibold">{children}</th>,
  td: ({ children }) => <td className="border border-hairline px-2 py-1 align-top">{children}</td>,
  hr: () => <hr className="border-hairline" />,
};

export function Markdown({ content }: { content: string }) {
  return <div className="grid gap-2 break-words text-sm leading-relaxed text-ink-secondary">
    <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>{content}</ReactMarkdown>
  </div>;
}

export function BriefPanel({ overview, model, refresh }: { overview?: Overview; model?: string; refresh: () => Promise<void> }) {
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
        const result = await api.refreshBrief();
        if (result.skipped === "recent_attempt") { setMessage("30 秒内已有刷新请求，请稍后再试。"); return; }
        if (result.human_brief) setBrief(result);
        if (result.ok === false) throw new Error(result.error || "简报暂未生成。");
        await refresh();
      })}><RefreshCw className="size-4" />{action.busy ? "正在生成" : "手动刷新"}</Button>
    </div>
    <p className="text-xs text-ink-muted">生成简报可使用近期归档中允许分析的微信消息。服务商与模型 · {model || "未配置"}</p>
    {(message || action.error) && <Notice error={!!action.error}>{action.error || message}</Notice>}
    {current?.brief_generation?.mode === "local_fallback" && <Notice>{`当前使用本地简报模板${current.brief_generation.error ? ` · ${current.brief_generation.error}` : ""}`}</Notice>}
    {!content && <Notice>今天还没有简报。可以从本地日程和行动卡生成。</Notice>}
    {content && (isStructured ? sections.map(title => <section className="grid gap-2 rounded-md bg-secondary p-4" key={title}>
      <h3 className="text-sm font-semibold">{title}</h3>
      <Markdown content={markdown.get(title) || "暂无"} />
    </section>) : <Markdown content={content} />)}
  </div>;
}

/** 个人记忆：助手只能提议写入，这里是随时可手动整理的完整文本。 */
export function MemoryPanel() {
  const [memory, setMemory] = useState<string>();
  const [notice, setNotice] = useState("");
  const action = useAction();
  useEffect(() => { void action.run(async () => { setMemory((await api.memory()).content); }); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return <div className="grid gap-3">
    {action.error && <Notice error>{action.error}</Notice>}
    <p className="text-xs leading-relaxed text-muted-foreground">助手发现值得记住的内容时会在命令面板里给出提议卡，你确认后才会写到这里；你也可以直接编辑。</p>
    <Field label="个人记忆"><Textarea rows={13} value={memory || ""} disabled={memory === undefined} maxLength={16000}
      onChange={event => { setMemory(event.target.value); setNotice(""); }} /></Field>
    <Button className="justify-self-start" disabled={action.busy || memory === undefined} onClick={() => void action.run(async () => {
      await api.saveMemory({ content: memory });
      setNotice("记忆已保存");
    })}>保存记忆</Button>
    {notice && <Notice>{notice}</Notice>}
  </div>;
}
