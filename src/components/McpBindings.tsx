import { Copy } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { McpBindingRow } from "@/lib/apiTypes";
import { Badge, Button } from "./ui/controls";
import { useToast } from "./ui/toast";
import { Notice } from "./shared";

export function McpBindings() {
  const [rows, setRows] = useState<McpBindingRow[]>();
  const [server, setServer] = useState<{ name: string; command?: string }>();
  const [unsupported, setUnsupported] = useState<string[]>([]);
  const [prompt, setPrompt] = useState("");
  const [showPrompt, setShowPrompt] = useState(false);
  const [pending, setPending] = useState("");
  const [error, setError] = useState("");
  const toast = useToast();
  useEffect(() => {
    void api.mcpBindings()
      .then(result => {
        setServer(result.server);
        setRows(result.bindings || []);
        setUnsupported(result.unsupported || []);
        setPrompt(result.prompt || "");
      })
      .catch(reason => setError(reason instanceof Error ? reason.message : String(reason)));
  }, []);
  const copyPrompt = async () => {
    try {
      await navigator.clipboard.writeText(prompt);
      toast("已复制：给任意 Agent 的 MCP 接入提示词", "success");
    } catch {
      toast("复制失败，请检查浏览器剪贴板权限", "error");
    }
  };
  const toggle = async (row: McpBindingRow, enabled: boolean) => {
    setPending(row.agent);
    setError("");
    try {
      const result = await api.saveMcpBinding({ agent: row.agent, enabled });
      setRows(current => (current || []).map(item => item.agent === row.agent ? { ...item, ...result.binding } : item));
      toast(enabled ? `已给 ${row.agent} 装载工作台 MCP` : `已从 ${row.agent} 移除工作台 MCP`, enabled ? "success" : "info");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setPending("");
    }
  };
  return <section className="grid grid-cols-1 gap-2.5 rounded-node border border-[var(--border-hairline)] bg-secondary p-3.5 text-sm">
    <div className="flex items-center justify-between gap-2">
      <span className="font-semibold">给 Agent 装载工作台 MCP</span>
      {server?.name && <Badge tone="neutral">{server.name}</Badge>}
    </div>
    <p className="text-xs leading-relaxed text-muted-foreground">
      装载后该助手下次启动就会带上工作台的行动卡片工具（列卡片、取派单上下文、回写步骤与进展），不必再手工粘贴配置；卸载只删这一条服务器，其它 MCP 配置与其余内容原样保留。
    </p>
    <div className="flex flex-wrap items-center gap-2">
      <Button size="sm" variant="secondary" disabled={!prompt} onClick={() => void copyPrompt()}>
        <Copy className="size-3.5" />一键复制给任意 Agent 的提示词
      </Button>
      <Button size="sm" variant="ghost" disabled={!prompt} onClick={() => setShowPrompt(value => !value)}>
        {showPrompt ? "收起提示词" : "看看这段提示词"}
      </Button>
      <span className="text-xs text-muted-foreground">粘给任意支持 MCP 的助手（Codex / Claude / Gemini / Cursor / DSH…），它就能自己接上同样的工具（路径已按本机写好）。</span>
    </div>
    {showPrompt && <pre className="max-h-60 overflow-auto whitespace-pre-wrap rounded-input bg-card p-3 text-xs leading-relaxed text-slate">{prompt}</pre>}
    {error && <Notice error>{error}</Notice>}
    {!rows ? <p className="text-xs text-slate">正在读取各助手的 MCP 配置…</p> : <div className="grid grid-cols-1 gap-1.5">
      {rows.map(row => <div key={row.agent} className="flex items-center justify-between gap-3 rounded-input bg-card px-3 py-2 shadow-paper">
        <div className="min-w-0">
          <p className="flex flex-wrap items-center gap-2 font-medium">{row.agent}{row.installed && <Badge tone="sage">已装载</Badge>}</p>
          <p className="truncate text-xs text-muted-foreground">{row.available ? row.path : row.note || row.path}</p>
        </div>
        {row.available
          ? <Button size="sm" variant="secondary" disabled={pending === row.agent}
            onClick={() => void toggle(row, !row.installed)}>{pending === row.agent ? "处理中…" : row.installed ? "卸载" : "装载"}</Button>
          : <span className="shrink-0 text-xs text-muted-foreground">不可用</span>}
      </div>)}
    </div>}
    {!!unsupported.length && <p className="text-xs leading-relaxed text-muted-foreground">
      {unsupported.join("、")} 没有稳定的 MCP 配置文件约定，这里不提供一键装载；可以用上面的提示词让它们自己接。
    </p>}
  </section>;
}
