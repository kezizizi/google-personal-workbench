import type { DispatchRecord, DispatchStatus } from "@/lib/apiTypes";
import { useEffect, useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import { dateLabel, outcomeStates } from "@/lib/model";
import { Notice, useAction } from "./shared";
import { Button } from "@/components/ui";

const channelNames: Record<string, string> = {
  orca: "Orca", local_cli: "本机 CLI", pachat: "Pachat", direct_chat: "直接对话",
  deeplink: "快捷链接", copy_pack: "任务包",
};
const dispatchStates: Record<string, string> = {
  ...outcomeStates, launched: "已启动", manual: "手动派单", unknown: "未知",
  working: "运行中", blocked: "受阻", waiting: "等待输入", expired: "授权已到期",
  coordinating: "编排中", awaiting_plan: "待确认方案", awaiting_review: "待验收",
};

function LogText({ label, children }: { label: string; children: ReactNode }) {
  return <div className="min-w-0 rounded-md bg-secondary p-3">
    <pre tabIndex={0} aria-label={label}
      className="max-h-[19.5em] overflow-auto whitespace-pre-wrap text-xs leading-relaxed [overflow-wrap:anywhere]">{children}</pre>
  </div>;
}

function DispatchLog({ projectId, item }: { projectId: string; item: DispatchRecord }) {
  const [status, setStatus] = useState<DispatchStatus>();
  const action = useAction<"end">();

  function refresh() {
    void action.run(async () => {
      setStatus(undefined);
      setStatus(await api.dispatchStatus({ project_id: projectId, dispatch_id: item.id }));
    });
  }

  useEffect(refresh, [projectId, item.id, item.outcome?.state]);

  function end() {
    void action.run(async () => {
      const result = await api.endOrcaDispatch({ project_id: projectId, dispatch_id: item.id });
      setStatus(previous => ({ ...previous, state: result.state }));
    }, "end");
  }

  return <div data-feature="DISPATCH-04.02" className="grid min-w-0 gap-2 border-t border-hairline pt-2">
    <p className="break-all text-xs text-ink-muted">派单编号 {item.id}</p>
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <span className="text-muted-foreground">派单状态</span>
      <span role="status">{action.busy ? "读取中…" : status ? dispatchStates[status.state] || status.state : "未读取"}</span>
      <Button size="sm" variant="ghost" disabled={action.busy} onClick={refresh}>刷新状态</Button>
      {item.channel === "orca" && (status?.state === "launched" || status?.state === "unknown") &&
        <Button size="sm" variant="secondary" disabled={action.busy} onClick={end}>结束 Orca 派单</Button>}
    </div>
    {action.error && <Notice error>{action.error}</Notice>}
    {status?.warning && <Notice>{status.warning}</Notice>}
    {status?.orca_launch?.outcome?.handle && <p className="break-all text-xs text-muted-foreground">
      Orca 会话 <span>{status.orca_launch.outcome.handle}</span>
    </p>}
    {status?.orca_launch?.receipt?.detail && <p className="break-words text-xs text-muted-foreground">{status.orca_launch.receipt.detail}</p>}
    {!!item.recommended_agents?.length && <p className="text-xs text-muted-foreground">
      建议助手 · {item.recommended_agents.join("、")}
    </p>}
    {item.outcome?.last_summary && <LogText label="派单结论">{item.outcome.last_summary}</LogText>}
    {item.generated_prompt && <>
      <h4 className="text-xs font-semibold">生成稿</h4>
      <LogText label="派单生成稿">{item.generated_prompt}</LogText>
    </>}
    <h4 className="text-xs font-semibold">派单终稿</h4>
    <LogText label="派单终稿">{item.final_prompt || "暂无终稿"}</LogText>
  </div>;
}

export function DispatchHistory({ projectId, revision }: { projectId: string; revision: number }) {
  const [open, setOpen] = useState(false);
  return <section aria-label="派单历史" className="grid min-w-0 gap-2">
    <Button data-feature="DISPATCH-04.01" size="sm" variant="secondary" className="justify-self-start"
      aria-expanded={open} onClick={() => setOpen(!open)}>派单历史</Button>
    {open && <HistoryList key={projectId} projectId={projectId} revision={revision} />}
  </section>;
}

function HistoryList({ projectId, revision }: { projectId: string; revision: number }) {
  const [items, setItems] = useState<DispatchRecord[]>();
  const [selected, setSelected] = useState<string>();
  const [refreshCount, setRefreshCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    api.dispatchHistory({ project_id: projectId }, controller.signal).then(result => {
      if (!controller.signal.aborted) setItems(result.items);
    }).catch(reason => {
      if (!controller.signal.aborted) setError(String(reason));
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [projectId, revision, refreshCount]);

  return <div className="grid min-w-0 gap-2 rounded-md border border-hairline p-3.5 [overflow-wrap:anywhere]">
    <Button data-feature="DISPATCH-04.01" size="sm" variant="ghost" className="justify-self-start" disabled={loading}
      onClick={() => setRefreshCount(value => value + 1)}>刷新历史</Button>
    {error && <Notice error>{`读取历史失败：${error}`}</Notice>}
    {loading && !items && <Notice>正在读取派单历史…</Notice>}
    {!loading && items?.length === 0 && <Notice>暂无派单记录</Notice>}
    {items?.map(item => <article key={item.id} className="grid min-w-0 gap-2 rounded-md bg-secondary/50 p-3">
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 break-words text-sm">
          <span className="font-medium">{channelNames[item.channel] || item.channel || "未知渠道"}</span>
          <p className="text-xs text-muted-foreground">{[dateLabel(item.timestamp), item.group_name,
            item.agents?.join("、"), item.user_edited && "终稿已编辑"].filter(Boolean).join(" · ")}</p>
        </div>
        <Button data-feature="DISPATCH-04.02" size="sm" variant="ghost" aria-expanded={selected === item.id}
          onClick={() => setSelected(selected === item.id ? undefined : item.id)}>
          {selected === item.id ? "收起派单日志" : "查看派单日志"}
        </Button>
      </div>
      {selected === item.id && <DispatchLog projectId={projectId} item={item} />}
    </article>)}
  </div>;
}
