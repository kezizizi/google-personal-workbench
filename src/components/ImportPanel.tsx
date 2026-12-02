import { useEffect, useState } from "react";
import { apiGet, apiPost } from "@/lib/api";
import type { Overview, Project, Setup } from "@/lib/model";
import { uiText } from "@/lib/utils";
import { Badge, Button, Checkbox, ScrollArea, Textarea } from "./ui/controls";
import { Tabs } from "./ui/overlays";
import { Notice, useAction } from "./shared";

type Proposal = { summary?: string; name?: string; title?: string; goal?: string; kind?: string; project_id?: string };
type Adoption = {
  adopted: { id: string; summary: string }[]; adopted_indices: number[];
  errors: string[]; created_projects: Project[]; updated_projects: Project[];
};
type Progress = { completed: number; total: number; failed: number; unit: string };
type Stage = { stage: string; state: string; error_detail?: string; progress?: Progress };
type Run = { run_id: string; state: string; stage: string; stages: Stage[]; elapsed_seconds: number; error?: string; progress?: Progress };
type Runs = { active_runs: Run[]; last_run?: Run; recent_runs: Run[] };
type Log = { filename: string; md_path: string; mtime: string };
const stageNames = { prepare: "准备", discover: "发现会话", history: "读取历史", archive: "写入归档", attachments: "处理附件",
  isolated: "隔离归档", upload: "上传", binding: "绑定附件", watermark: "推进水位线", analysis: "分析提案", apply: "自动落地", brief: "生成简报" };
const runStates: Record<string, string> = { running: "运行中", stalled: "进展停滞", success: "成功", partial: "部分完成", failed: "失败", interrupted: "已中断", skipped: "跳过" };
function RunSummary({ run }: { run: Run }) {
  return <article className="grid gap-2 rounded-node bg-secondary p-4">
    <div className="flex flex-wrap items-center gap-2"><Badge tone={run.state === "failed" || run.state === "interrupted" ? "clay" : "sage"}>{runStates[run.state] || run.state}</Badge><span className="text-xs tabular-nums text-slate">{run.elapsed_seconds} 秒</span></div>
    <ol className="grid grid-cols-2 gap-1 text-xs">{Object.entries(stageNames).map(([key, label]) => {
      const stage = run.stages.find(item => item.stage === key);
      const progress = stage?.progress || (run.stage === key ? run.progress : undefined);
      return <li key={key} className="rounded-input bg-card p-2"><span className="font-medium">{label}</span>
        <span className="block text-slate">{stage ? runStates[stage.state] || stage.state : "未开始"}</span>
        {progress && <span className="block tabular-nums">已处理 {progress.completed} 项 · 共 {progress.total} 项{progress.failed > 0 && ` · 失败 ${progress.failed} 项`}</span>}
        {stage?.error_detail && <span className="block break-words text-clay">{stage.error_detail}</span>}
      </li>;
    })}</ol>
    {run.error && <Notice error>{run.error}</Notice>}
  </article>;
}
export function ImportPanel({ overview, setup, refresh, openSettings }: { overview?: Overview; setup?: Setup; refresh: () => Promise<void>; openSettings: () => void }) {
  const [tab, setTab] = useState("text");
  const [text, setText] = useState("");
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [selection, setSelection] = useState<number[]>([]);
  const [runs, setRuns] = useState<Runs>();
  const [runError, setRunError] = useState("");
  const [logs, setLogs] = useState<Log[]>();
  const [archive, setArchive] = useState("");
  const [message, setMessage] = useState("");
  const [adoptionErrors, setAdoptionErrors] = useState<string[]>([]);
  const action = useAction();
  const enabled = !!setup?.settings.wechat || (!!overview?.messages_mode && overview.messages_mode !== "manual");
  useEffect(() => {
    if (tab !== "wechat") return;
    let stopped = false;
    const read = async () => {
      try {
        const data = await apiGet<Runs>("/api/wechat/collect/status?limit=10");
        if (!stopped) { setRuns(data); setRunError(""); }
      } catch (error) { if (!stopped) setRunError((error as Error).message); }
    };
    void read();
    const timer = setInterval(read, 2500);
    return () => { stopped = true; clearInterval(timer); };
  }, [tab]);
  function analyze(path?: string) {
    return action.run(async () => {
      setAdoptionErrors([]);
      const result = path ? await apiPost<{ ok: boolean; proposals?: Proposal[]; error?: string }>("/api/wechat/analyze-proposals", { md_path: path }) :
        await apiPost<{ ok: boolean; proposals?: Proposal[]; error?: string }>("/api/llm/parse-text-proposals", { text: text.trim() });
      if (!result.ok) throw new Error(result.error || "本次分析未生成提案。");
      const items = result.proposals || [];
      setMessage(items.length ? "" : "没有发现可纳管的提案。");
      setProposals(items);
      setSelection(items.map((_, index) => index));
    });
  }
  return <Tabs items={[{ value: "text", label: "文本提案" }, { value: "wechat", label: "微信采集" }]} value={tab}
    onChange={value => {
      if (action.busy) return;
      setTab(value);
      setProposals([]);
      setSelection([]);
      setMessage("");
      setAdoptionErrors([]);
    }}>
    <div className="grid gap-3">
      {(action.error || runError) && <Notice error>{(action.error || runError).includes("restricted") ? "该归档位于受保护子树，工作台无法分析。" : action.error || runError}</Notice>}
      {message && <Notice>{message}</Notice>}
      {!!adoptionErrors.length && <div role="alert" className="rounded-input bg-clay-soft px-3 py-2 text-sm text-clay">
        <p>纳管失败 {adoptionErrors.length} 项</p>
        <ul className="list-disc pl-5">{adoptionErrors.map((error, index) => <li key={index}>{uiText(error)}</li>)}</ul>
      </div>}
      {tab === "text" ? <>
        <Textarea rows={7} aria-label="待解析文本" placeholder="粘贴待整理的消息、会议纪要或笔记…" value={text} onChange={event => setText(event.target.value)} />
        <Button className="justify-self-start" disabled={action.busy || !text.trim()} onClick={() => void analyze()}>解析提案</Button>
      </> : <>
        {!enabled && <><Notice>微信采集未启用。</Notice><Button variant="secondary" className="justify-self-start" onClick={openSettings}>前往设置</Button></>}
        <div className="flex flex-wrap gap-2">
          <Button disabled={!enabled || action.busy || !!runs?.active_runs.length} onClick={() => void action.run(async () => {
            setMessage("");
            const result = await apiPost<{ md_path?: string; total_messages?: number; error?: string; message?: string }>("/api/wechat/collect", { since_last: true });
            if (!result.md_path || typeof result.total_messages !== "number") throw new Error(result.error || result.message || "采集未返回可用归档。");
            setArchive(result.md_path);
            setMessage(`已归档 ${result.total_messages} 条消息`);
            await refresh();
          })}>{action.busy ? "正在处理" : "采集增量消息"}</Button>
          {archive && <Button variant="secondary" disabled={action.busy} onClick={() => void analyze(archive)}>分析本轮提案</Button>}
          <Button variant="secondary" disabled={action.busy} onClick={() => void action.run(async () => {
            setLogs((await apiGet<{ logs: Log[] }>("/api/wechat/recent-logs")).logs);
          })}>查看近期归档</Button>
        </div>
        {!runs?.active_runs.length && !runs?.recent_runs.length && <Notice>暂无采集记录。</Notice>}
        {runs?.active_runs.map(run => <RunSummary key={run.run_id} run={run} />)}
        {runs?.recent_runs.map(run => <details key={run.run_id}><summary className="cursor-pointer py-1 text-sm">{runStates[run.state] || run.state} · {stageNames[run.stage as keyof typeof stageNames] || run.stage} · {run.elapsed_seconds} 秒</summary><RunSummary run={run} /></details>)}
        {logs && (!logs.length ? <Notice>暂无可分析的近期归档。</Notice> : logs.map(log => <div key={log.md_path} className="flex items-center justify-between gap-2 rounded-node bg-secondary p-3">
          <span className="min-w-0 break-all text-xs">{log.filename}<br />{log.mtime}</span><Button size="sm" variant="secondary" onClick={() => void analyze(log.md_path)} disabled={action.busy}>分析</Button>
        </div>))}
      </>}
      {!!proposals.length && <>
        <ScrollArea className="grid max-h-72 gap-2">{proposals.map((proposal, index) => <article key={index} className="grid gap-1 rounded-node bg-secondary p-3">
          <Checkbox checked={selection.includes(index)} onChange={checked => {
            if (!action.busy) setSelection(current => checked ? [...current, index] : current.filter(item => item !== index));
          }}
            label={proposal.summary || proposal.name || proposal.title || `提案 ${index + 1}`} />
          {proposal.goal && <p className="text-sm text-slate">{proposal.goal}</p>}
        </article>)}</ScrollArea>
        <Button className="justify-self-start" disabled={action.busy || !selection.length} onClick={() => void action.run(async () => {
          setAdoptionErrors([]);
          setMessage("");
          const picked = proposals.flatMap((_, index) => selection.includes(index) ? [index] : []);
          const result = await apiPost<Adoption>("/api/wechat/adopt-proposals", { proposals: picked.map(index => proposals[index]) });
          const succeeded = new Set(result.adopted_indices.map(index => picked[index]));
          const remaining = proposals.map((proposal, index) => ({ proposal, index })).filter(({ index }) => !succeeded.has(index));
          setProposals(remaining.map(({ proposal }) => proposal));
          setSelection(remaining.flatMap(({ index }, nextIndex) => selection.includes(index) ? [nextIndex] : []));
          setAdoptionErrors(result.errors);
          setMessage(result.adopted.length ? `已纳管 ${result.adopted.length} 项 · 新建 ${result.created_projects.length} 张卡 · 更新 ${result.updated_projects.length} 张卡` : "");
          if (result.adopted.length) await refresh();
        })}>纳管所选 {selection.length} 项</Button>
      </>}
    </div>
  </Tabs>;
}
