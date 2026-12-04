import { useEffect, useRef, useState } from "react";
import { ApiError, apiGet, apiPost } from "@/lib/api";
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
type Stage = { stage: string; state: string; error_detail?: string; skip_reason?: string; progress?: Progress };
type Run = { run_id: string; state: string; stage: string; stages: Stage[]; elapsed_seconds: number; error?: string;
  progress?: Progress; last_progress_at?: string; outcomes?: { messages: number; watermark_before: string | null; watermark_after: string | null; upload_status?: string } };
type Runs = { active_runs: Run[]; recent_runs: Run[]; watermark?: { end: string | null; source: "file" | "legacy_archive" | "unset"; undo_run_id?: string } };
type Log = { filename: string; md_path: string; mtime: string; drive_uploaded?: boolean;
  window?: ArchiveWindow | null; messages?: number; chats_count?: number; analyzed?: boolean;
  landed?: { new_count: number; updated_count: number } | null };
type ArchiveWindow = { start: string; end: string; hours?: number | null; backfilled?: boolean; nominal_start?: string };
type ArchiveAnalysis = {
  ok: boolean; status: string; model_used: string; generated_at: string;
  chunks: { total?: number; succeeded?: number; failed?: number };
  unprocessed_chunks: number; incomplete_reason: string;
  input_chars: number; analyzed_chars: number; archive_chars: number; truncated: boolean;
  excluded_sessions: number; unresolved_off_model_rules: number;
  chunk_failures: { chunk: number; reason: string; kind: string }[];
  proposals: { summary: string; kind: string; mode: string; container_name: string;
    due_at: string; start_at: string; goal: string }[];
};
type Landed = {
  status: string; model_ok: boolean; generated_at: string; new_count: number; updated_count: number;
  created: { name: string; card_id: string; kind: string; category: string; due_at: string }[];
  updated: { name: string; card_id: string; progress_line: string }[];
  skipped: { summary: string; reason: string }[];
  failures: { summary: string; reason: string; kind: string }[];
};
type ArchiveDetail = {
  archive: { filename: string; md_path: string; window: ArchiveWindow | null; messages: number;
    chats: { chat: string; count: number }[]; chats_count: number; attachments: boolean;
    analyzed: boolean; landed: { new_count: number; updated_count: number } | null };
  analysis: ArchiveAnalysis | null;
  landed: Landed | null;
};
type Analysis = { ok: boolean; proposals?: Proposal[]; error?: string; status?: string; chunks?: { total: number; failed: number } };
type Collection = { md_path?: string; total_messages?: number; watermark_advanced?: boolean; upload_status?: string; error?: string; message?: string;
  wechat_auto_apply?: { analyzed: boolean; status: string; new_count: number; updated_count: number;
    created: string[]; updated: string[]; skipped_count: number;
    failures: { reason: string; kind: string }[]; chunks?: { total?: number; succeeded?: number; failed?: number } } };
type Job<T> = { job_id: string; state: "running" | "finished"; archive?: string; elapsed_seconds: number; progress?: Progress; result?: T };
const stageNames = { prepare: "准备", discover: "发现会话", history: "读取历史", archive: "写入归档", attachments: "处理附件",
  isolated: "隔离归档", upload: "上传", binding: "绑定附件", watermark: "推进水位线", analysis: "分析提案", apply: "自动落地", brief: "生成简报" };
const runStates: Record<string, string> = { running: "运行中", stalled: "进展停滞", success: "成功", partial: "部分完成", failed: "失败", interrupted: "已中断", skipped: "跳过" };
const watermarkStates: Record<string, string> = { success: "已推进", skipped: "未推进", running: "正在写入", failed: "写入失败", interrupted: "写入中断" };
const incompleteReasons: Record<string, string> = {
  budget: "时间预算用完", model_unavailable: "模型连续超时",
};
function windowText(window?: ArchiveWindow | null) {
  if (!window?.end) return "归档抬头没有写时间范围";
  const hours = typeof window.hours === "number" ? `（${window.hours} 小时）` : "";
  const nominal = window.nominal_start && window.nominal_start !== window.start
    ? ` · 标称窗口 ${window.nominal_start} 起` : "";
  return `${window.start || "未记录"} → ${window.end}${hours}${window.backfilled ? " · 含补扫" : ""}${nominal}`;
}
function coverageText(analysis: ArchiveAnalysis) {
  const total = analysis.chunks.total ?? 0;
  const succeeded = analysis.chunks.succeeded ?? 0;
  const parts = [`分片 ${succeeded}/${total} 成功`];
  if (analysis.unprocessed_chunks) parts.push(`${analysis.unprocessed_chunks} 个分片没有分析${incompleteReasons[analysis.incomplete_reason] ? `（${incompleteReasons[analysis.incomplete_reason]}）` : ""}`);
  else if (analysis.chunks.failed) parts.push(`${analysis.chunks.failed} 个分片失败`);
  if (analysis.model_used) parts.push(`模型 ${analysis.model_used}`);
  if (analysis.generated_at) parts.push(analysis.generated_at);
  return parts.join(" · ");
}
function landedRow(key: string, name: string, detail: string, card?: string) {
  return <li key={key} className="rounded-input bg-card p-2 text-xs">
    <span className="font-medium">{uiText(name)}</span>
    <span className="block text-slate">{uiText(detail)}{card ? ` · 卡片 ${card}` : ""}</span>
  </li>;
}
function ArchiveDetailView({ detail }: { detail: ArchiveDetail }) {
  const { archive, analysis, landed } = detail;
  const applied = landed ? landed.created.length + landed.updated.length + landed.skipped.length + landed.failures.length : 0;
  return <article className="grid gap-3 rounded-node bg-secondary p-4">
    <section className="grid gap-1">
      <h3 className="text-xs font-medium text-slate">这份归档是什么</h3>
      <p className="text-sm font-medium tabular-nums">{windowText(archive.window)}</p>
      <p className="text-xs text-slate">{archive.messages} 条消息 · 扫描到 {archive.chats_count} 个会话{archive.attachments ? " · 另有附件归档" : ""}</p>
      {!!archive.chats.length && <p className="text-xs text-slate">会话分布：{archive.chats.slice(0, 8).map(row => `${row.chat} ${row.count}`).join(" · ")}{archive.chats.length > 8 ? ` 等 ${archive.chats.length} 个` : ""}</p>}
      <p className="break-all text-xs text-slate">{archive.md_path}</p>
    </section>
    <section className="grid gap-1">
      <h3 className="text-xs font-medium text-slate">分析了什么</h3>
      {analysis ? <>
        <p className="text-xs text-slate">{coverageText(analysis)}</p>
        <p className="text-xs text-slate">归档正文 {analysis.archive_chars} 字{analysis.excluded_sessions ? `，按「仅归档」规则跳过 ${analysis.excluded_sessions} 个会话后` : ""}本轮读了 {analysis.analyzed_chars} 字。</p>
        {analysis.truncated && <p className="text-xs text-clay">只读了其中一部分：输入上限 {analysis.input_chars} 字。</p>}
        {!!analysis.unresolved_off_model_rules && <p className="text-xs text-clay">另有 {analysis.unresolved_off_model_rules} 条按会话 ID 或关键词写的规则在归档这一层判断不了，没有生效。</p>}
        {!!analysis.chunk_failures.length && <ul className="list-disc pl-5 text-xs text-clay">
          {analysis.chunk_failures.map(row => <li key={row.chunk}>{`第 ${row.chunk} 个分片：${uiText(row.reason)}`}</li>)}
        </ul>}
        {analysis.proposals.length ? <ul className="grid gap-1">{analysis.proposals.map((proposal, index) => <li key={index} className="rounded-input bg-card p-2 text-xs">
          <span className="font-medium">{uiText(proposal.summary)}</span>
          <span className="block text-slate">{proposal.kind === "event" ? "日程" : "待办"} · {proposal.container_name || "未指定分类"}
            {proposal.start_at ? ` · ${proposal.start_at}` : ""}{proposal.due_at ? ` · 截止 ${proposal.due_at}` : ""}
            {proposal.mode === "append" ? " · 追加到已有卡片" : ""}</span>
          {!!proposal.goal && <span className="block text-slate">{uiText(proposal.goal)}</span>}
        </li>)}</ul> : <p className="text-xs text-slate">这一轮没有提出候选卡片。</p>}
      </> : <p className="text-xs text-slate">这份归档还没有分析结果。</p>}
    </section>
    <section className="grid gap-1">
      <h3 className="text-xs font-medium text-slate">落地了什么</h3>
      {landed ? applied ? <>
        <p className="text-xs text-slate">新建 {landed.new_count} 张 · 更新 {landed.updated_count} 张 · 跳过 {landed.skipped.length} 项{landed.failures.length ? ` · 失败 ${landed.failures.length} 项` : ""}{landed.generated_at ? ` · ${landed.generated_at}` : ""}</p>
        <ul className="grid gap-1">
          {landed.created.map((row, index) => landedRow(`created-${index}`, row.name || "未命名卡片", `新建${row.kind === "event" ? "日程" : "待办"}${row.due_at ? ` · 截止 ${row.due_at}` : ""}`, row.card_id))}
          {landed.updated.map((row, index) => landedRow(`updated-${index}`, row.name || row.card_id, `追加进展：${row.progress_line}`, row.card_id))}
          {landed.skipped.map((row, index) => landedRow(`skipped-${index}`, row.summary || "未命名候选", `跳过：${row.reason}`))}
          {landed.failures.map((row, index) => landedRow(`failed-${index}`, row.summary || `失败项 ${index + 1}`, `失败：${row.reason}`))}
        </ul>
      </> : <p className="text-xs text-slate">这一轮没有需要落地的候选。</p>
        : <p className="text-xs text-slate">没有自动落地记录。手动分析不会自动建卡，勾选后点「纳管所选」才会落到工作台。</p>}
    </section>
  </article>;
}
function RunSummary({ run }: { run: Run }) {
  const active = run.state === "running" || run.state === "stalled";
  return <article className="grid gap-2 rounded-node bg-secondary p-4">
    <div className="flex flex-wrap items-center gap-2"><Badge tone={run.state === "failed" || run.state === "interrupted" ? "clay" : "sage"}>{runStates[run.state] || run.state}</Badge><span className="text-xs tabular-nums text-slate">{run.elapsed_seconds} 秒</span></div>
    {active && <p className="text-sm" role="status">当前阶段 · {stageNames[run.stage as keyof typeof stageNames] || run.stage}
      {run.last_progress_at && ` · 最近更新 ${new Date(run.last_progress_at).toLocaleTimeString()}`}</p>}
    {run.outcomes && <p className="text-xs text-slate">本地已归档 {run.outcomes.messages} 条 · 水位线 {run.outcomes.watermark_before ?? "未建立"} → {run.outcomes.watermark_after ?? "未建立"}</p>}
    <ol className="grid grid-cols-2 gap-1 text-xs">{Object.entries(stageNames).filter(([key]) => active || run.stages.some(stage => stage.stage === key)).map(([key, label]) => {
      const stage = run.stages.find(item => item.stage === key);
      const progress = stage?.progress || (run.stage === key ? run.progress : undefined);
      return <li key={key} className="rounded-input bg-card p-2"><span className="font-medium">{label}</span>
        <span className="block text-slate">{stage ? runStates[stage.state] || stage.state : "未开始"}</span>
        {progress && <span className="block tabular-nums">已处理 {progress.completed}/{progress.total} {progress.unit === "sessions" ? "个会话" : progress.unit === "chunks" ? "个分片" : "项"}{progress.failed > 0 && ` · 失败 ${progress.failed} 项`}</span>}
        {stage?.skip_reason && <span className="block text-slate">{stage.skip_reason}</span>}
        {stage?.error_detail && <span className="block break-words text-clay">{stage.error_detail}</span>}
        {stage?.error_detail?.includes("找不到聊天对象") && <p className="mt-1 text-slate">采集工具无法在联系人索引中解析该会话，部分消息可能未采到。</p>}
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
  const [keepWatermark, setKeepWatermark] = useState(false);
  const [logs, setLogs] = useState<Log[]>();
  const [archive, setArchive] = useState("");
  const [message, setMessage] = useState("");
  const [adoptionErrors, setAdoptionErrors] = useState<string[]>([]);
  const action = useAction();
  const analysisStart = useAction();
  const collectionStart = useAction();
  const archiveList = useAction();
  const archiveUpload = useAction<string>();
  const watermarkUndo = useAction();
  const [confirmUndo, setConfirmUndo] = useState<{ end: string; runId: string }>();
  const [uploaded, setUploaded] = useState<string[]>([]);
  const [analysis, setAnalysis] = useState<Job<Analysis>>();
  const [collection, setCollection] = useState<Job<Collection>>();
  const [jobError, setJobError] = useState("");
  const [analysisMessage, setAnalysisMessage] = useState("");
  const [detail, setDetail] = useState<ArchiveDetail>();
  const detailLoad = useAction<string>();
  const resultRef = useRef<HTMLDivElement>(null);
  const detailRef = useRef<HTMLDivElement>(null);
  const statusListener = useRef(refresh);
  statusListener.current = refresh;
  const enabled = !!setup?.settings.wechat || (!!overview?.messages_mode && overview.messages_mode !== "manual");
  const analysisId = analysis?.state === "running" ? analysis.job_id : undefined;
  const collectionId = collection?.state === "running" ? collection.job_id : undefined;

  function openDetail(path: string) {
    void detailLoad.run(async () => {
      const loaded = await apiGet<ArchiveDetail>(`/api/wechat/archive?md_path=${encodeURIComponent(path)}`, AbortSignal.timeout(10000));
      setDetail(loaded);
      setLogs(current => current ? current.map(row => row.md_path === path
        ? { ...row, analyzed: loaded.archive.analyzed, landed: loaded.archive.landed } : row) : current);
      requestAnimationFrame(() => detailRef.current?.scrollIntoView({ block: "nearest" }));
    }, path);
  }

  function showAnalysis(result: Analysis) {
    const items = result.proposals || [];
    setProposals(items);
    setSelection(items.map((_, index) => index));
    const message = !result.ok ? result.error || "本次分析未完成，请检查模型设置后重试。" :
      result.status === "partial" ? `分析部分完成 · ${result.chunks?.failed ?? 0} 个分片失败 · 得到 ${items.length} 条提案` :
      items.length ? `分析完成 · 得到 ${items.length} 条提案` : "分析完成，没有发现可纳管的提案。";
    setAnalysisMessage(message);
    requestAnimationFrame(() => resultRef.current?.scrollIntoView({ block: "nearest" }));
  }

  useEffect(() => {
    if (tab !== "wechat") return;
    const saved = sessionStorage.getItem("workbench-wechat-analysis");
    if (saved) setAnalysis(value => value ?? { job_id: saved, state: "running", elapsed_seconds: 0 });
    const savedCollection = sessionStorage.getItem("workbench-wechat-collection");
    if (savedCollection) setCollection(value => value ?? { job_id: savedCollection, state: "running", elapsed_seconds: 0 });
  }, [tab]);

  useEffect(() => {
    if (tab !== "wechat" || !analysisId) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const job = await apiGet<Job<Analysis>>(`/api/wechat/jobs/${analysisId}`, AbortSignal.timeout(8000));
        if (stopped) return;
        setAnalysis(job);
        setJobError("");
        if (job.state === "finished") {
          showAnalysis(job.result ?? { ok: false });
          if (job.archive) openDetail(job.archive);
          return;
        }
      } catch (error) {
        if (stopped) return;
        if (error instanceof ApiError && error.status === 404) {
          sessionStorage.removeItem("workbench-wechat-analysis");
          setAnalysis(undefined);
          setJobError("");
          setAnalysisMessage(error.message);
          return;
        }
        setJobError("暂时无法读取分析进度，正在重连。");
      }
      timer = setTimeout(poll, 2000);
    };
    void poll();
    return () => { stopped = true; clearTimeout(timer); };
  }, [tab, analysisId]);

  useEffect(() => {
    if (tab !== "wechat" || !collectionId) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const job = await apiGet<Job<Collection>>(`/api/wechat/jobs/${collectionId}`, AbortSignal.timeout(8000));
        if (stopped) return;
        setCollection(job);
        if (job.state === "finished") {
          sessionStorage.removeItem("workbench-wechat-collection");
          const result = job.result;
          setArchive(result?.md_path || "");
          const count = result?.total_messages;
          const watermark = result?.watermark_advanced === true ? " · 水位线已推进" : result?.watermark_advanced === false ? " · 水位线未推进" : "";
          const uploadStatus = result?.upload_status;
          const upload = uploadStatus === "success" ? " · 已上传 Drive" :
            uploadStatus?.startsWith("skipped:") ? ` · ${uploadStatus.slice("skipped:".length).trim()}` :
              uploadStatus?.startsWith("failed:") ? " · Drive 上传失败，可在近期归档补传" : "";
          const applied = result?.wechat_auto_apply;
          const chain = applied ? [
            applied.analyzed ? `分析 ${applied.chunks?.succeeded ?? 0}/${applied.chunks?.total ?? 0} 个分片` : "",
            applied.status === "failed" ? "自动落地失败" : "",
            applied.new_count ? `自动新建 ${applied.new_count} 张卡` : "",
            applied.updated_count ? `更新 ${applied.updated_count} 张卡` : "",
            applied.skipped_count ? `跳过 ${applied.skipped_count} 项` : "",
            applied.failures?.length ? `${applied.failures.length} 项失败` : "",
          ].filter(Boolean).join(" · ") : "";
          setMessage([typeof count === "number" ? `已归档 ${count} 条消息${watermark}${upload}` : "", chain, result?.error || result?.message].filter(Boolean).join("。") || "采集已结束，请查看采集记录。");
          if (result?.md_path) openDetail(result.md_path);
          void statusListener.current().catch(() => {});
          return;
        }
      } catch (error) {
        if (stopped) return;
        if (error instanceof ApiError && error.status === 404) {
          setCollection(undefined);
          sessionStorage.removeItem("workbench-wechat-collection");
          setMessage(error.message);
          return;
        }
        setMessage("暂时无法读取采集请求状态，正在重连。");
      }
      timer = setTimeout(poll, 2000);
    };
    void poll();
    return () => { stopped = true; clearTimeout(timer); };
  }, [tab, collectionId]);

  useEffect(() => {
    if (tab !== "wechat") return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const read = async () => {
      try {
        const data = await apiGet<Runs>("/api/wechat/collect/status?limit=10", AbortSignal.timeout(8000));
        if (!stopped) { setRuns(data); setRunError(""); }
      } catch { if (!stopped) setRunError("暂时无法读取采集状态，正在重连。"); }
      if (!stopped) timer = setTimeout(read, 2500);
    };
    void read();
    return () => { stopped = true; clearTimeout(timer); };
  }, [tab]);
  function analyze(path?: string) {
    if (path) return analysisStart.run(async () => {
      setAnalysisMessage("");
      setJobError("");
      setAdoptionErrors([]);
      setProposals([]);
      setSelection([]);
      const job = await apiPost<Job<Analysis>>("/api/wechat/analyze/start", { md_path: path }, AbortSignal.timeout(10000));
      sessionStorage.setItem("workbench-wechat-analysis", job.job_id);
      setAnalysis(job);
      if (job.state === "finished") showAnalysis(job.result ?? { ok: false });
    });
    return action.run(async () => {
      setAdoptionErrors([]);
      const result = await apiPost<Analysis>("/api/llm/parse-text-proposals", { text: text.trim() });
      if (!result.ok) throw new Error(result.error || "本次分析未生成提案。");
      const items = result.proposals || [];
      setMessage(items.length ? "" : "没有发现可纳管的提案。");
      setProposals(items);
      setSelection(items.map((_, index) => index));
    });
  }
  const collecting = collectionStart.busy || !!collectionId || !!runs?.active_runs.length;
  const analyzing = analysisStart.busy || !!analysisId;
  const analysisLabel = (path: string, label = "分析") => analysisId && analysis?.archive === path ? "分析中…" : label;
  const uploadConfigured = !!setup?.wechat_filters?.drive_archive_enabled && !!setup.wechat_filters.drive_archive_folder;
  return <Tabs items={[{ value: "text", label: "文本提案" }, { value: "wechat", label: "微信采集" }]} value={tab}
    onChange={value => {
      if (action.busy) return;
      setTab(value);
      setProposals([]);
      setSelection([]);
      setMessage("");
      setAnalysis(undefined);
      setAnalysisMessage("");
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
        <section aria-label="当前水位线" className="grid gap-1 rounded-node bg-secondary px-4 py-3">
          <h3 className="text-xs font-medium text-slate">当前水位线</h3>
          <p className="text-base font-semibold tabular-nums">
            {runError ? "暂时无法读取" : runs?.watermark?.end ?? (runs?.watermark ? "尚未建立" : runs ? "重启工作台后可读取" : "读取中…")}
          </p>
          {!runError && runs?.watermark && <p className="text-xs text-slate">
            {runs.watermark.end ? `下次增量采集从此时间开始（采集电脑时间）${runs.watermark.source === "legacy_archive" ? " · 来自旧归档" : ""}` : "首次手动采集最近 3 天。"}
          </p>}
          {!!runs?.watermark?.undo_run_id && !collecting && <div className="grid gap-1 justify-items-start">
            {confirmUndo && <p className="text-xs text-slate">撤销推进到 {confirmUndo.end}。下次采集会重新读取这一轮的时间段，本机归档和已生成的结果会保留。</p>}
            <div className="flex gap-2">
              <Button size="sm" variant="secondary" disabled={watermarkUndo.busy} onClick={() => {
                if (!confirmUndo) {
                  const { end, undo_run_id: runId } = runs.watermark ?? {};
                  if (end && runId) setConfirmUndo({ end, runId });
                  return;
                }
                void watermarkUndo.run(async () => {
                  const result = await apiPost<{ end: string | null }>("/api/wechat/collect/undo-watermark", {
                    end: confirmUndo.end, run_id: confirmUndo.runId,
                  });
                  setConfirmUndo(undefined);
                  setMessage(result.end ? `水位线已恢复到 ${result.end}` : "已撤销水位线推进");
                  setRuns(await apiGet<Runs>("/api/wechat/collect/status?limit=10", AbortSignal.timeout(8000)));
                });
              }}>{confirmUndo ? "确认撤销推进" : "撤销最近一次推进"}</Button>
              {confirmUndo && <Button size="sm" variant="ghost" onClick={() => setConfirmUndo(undefined)}>取消</Button>}
            </div>
          </div>}
        </section>
        {typeof setup?.wechat_filters?.drive_archive_enabled === "boolean" && <div className="flex flex-wrap items-center gap-x-2 text-xs text-slate">
          <span>{uploadConfigured ? (overview?.google_capabilities?.drive ? "聊天原文 · 本机和 Drive" : "Drive 不可用 · 原文归档先保存在本机") :
            setup.wechat_filters.drive_archive_enabled ? "已开启原文上传 · 尚未设置 Drive 归档目录" : "聊天原文 · 仅保存在本机"}</span>
          <Button size="sm" variant="ghost" onClick={openSettings}>归档设置</Button>
        </div>}
        {enabled && runs?.watermark && <Checkbox checked={keepWatermark} onChange={setKeepWatermark} disabled={collecting} label="本次采集保留当前水位线" />}
        {(collectionStart.error || archiveList.error || analysisStart.error || jobError || archiveUpload.error || watermarkUndo.error) &&
          <Notice error>{collectionStart.error || archiveList.error || analysisStart.error || jobError || archiveUpload.error || watermarkUndo.error}</Notice>}
        <div className="flex flex-wrap gap-2">
          <Button disabled={!enabled || collecting} onClick={() => void collectionStart.run(async () => {
            setMessage("");
            setArchive("");
            const job = await apiPost<Job<Collection>>("/api/wechat/collect/start", { mode: "since_last", no_advance: keepWatermark }, AbortSignal.timeout(10000));
            sessionStorage.setItem("workbench-wechat-collection", job.job_id);
            setCollection({ ...job, state: "running" });
          })}>{collecting ? "采集中…" : "采集增量消息"}</Button>
          {archive && <Button variant="secondary" disabled={analyzing} onClick={() => void analyze(archive)}>{analysisLabel(archive, "分析本轮提案")}</Button>}
          <Button variant="secondary" disabled={archiveList.busy} onClick={() => void archiveList.run(async () => {
            setLogs((await apiGet<{ logs: Log[] }>("/api/wechat/recent-logs")).logs);
          })}>{archiveList.busy ? "读取归档列表…" : "查看近期归档"}</Button>
        </div>
        {collectionId && !runs?.active_runs.length && <p role="status" className="text-sm text-slate">正在确认采集任务状态…</p>}
        {analyzing && <p role="status" className="text-sm text-slate">{analysis?.progress ? `正在分析归档 · 已处理 ${analysis.progress.completed}/${analysis.progress.total} 个分片` : "正在准备分析归档…"}{analysis ? ` · ${analysis.elapsed_seconds} 秒` : ""}</p>}
        {runs && !runs.active_runs.length && !runs.recent_runs.length && <Notice>暂无采集记录。</Notice>}
        {runs?.active_runs.map(run => <RunSummary key={run.run_id} run={run} />)}
        {runs?.recent_runs.map(run => {
          const mark = run.stages.find(stage => stage.stage === "watermark");
          const label = mark && watermarkStates[mark.state];
          return <details key={run.run_id}><summary className="cursor-pointer py-1 text-sm">{runStates[run.state] || run.state} · {label ? `水位线${label}` : stageNames[run.stage as keyof typeof stageNames] || run.stage} · {run.elapsed_seconds} 秒</summary><RunSummary run={run} /></details>;
        })}
        {logs && (!logs.length ? <Notice>暂无可分析的近期归档。</Notice> : logs.map(log => <div key={log.md_path} className="grid gap-2 rounded-node bg-secondary p-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <span className="text-sm font-medium tabular-nums">{log.window?.end || log.mtime}</span>
            <span className="text-xs text-slate">{log.mtime} 写入归档</span>
          </div>
          <p className="text-xs text-slate">{windowText(log.window)}{log.messages ? ` · ${log.messages} 条消息` : ""}{log.chats_count ? ` · ${log.chats_count} 个会话` : ""}</p>
          <p className="text-xs text-slate">{log.analyzed ? "已分析" : "未分析"}{log.landed ? ` · 已落地 新建 ${log.landed.new_count} / 更新 ${log.landed.updated_count}` : ""}</p>
          <p className="break-all text-xs text-slate" title={log.filename}>{log.filename}</p>
          <div className="flex flex-wrap items-center gap-1">
            <Button size="sm" variant="ghost" disabled={detailLoad.busy} onClick={() => openDetail(log.md_path)}>{detailLoad.operation === log.md_path ? "读取中…" : "查看分析结果"}</Button>
            {(log.drive_uploaded || uploaded.includes(log.filename)) ? <span className="text-xs text-slate">已上传 Drive</span> : uploadConfigured &&
              <Button size="sm" variant="ghost" disabled={archiveUpload.busy} onClick={() => void archiveUpload.run(async () => {
                await apiPost("/api/wechat/drive/retry", { filename: log.filename });
                setUploaded(current => [...current, log.filename]);
              }, log.filename)}>{archiveUpload.operation === log.filename ? "上传中…" : "补传 Drive"}</Button>}
            <Button size="sm" variant="secondary" onClick={() => void analyze(log.md_path)} disabled={analyzing}>{analysisLabel(log.md_path)}</Button>
          </div>
          {detail?.archive.md_path === log.md_path && <div ref={detailRef}><ArchiveDetailView detail={detail} /></div>}
        </div>))}
        {detailLoad.error && <Notice error>{detailLoad.error}</Notice>}
        {analysisMessage && <div ref={resultRef} role="status"><Notice error={analysis?.result?.ok === false}>{analysisMessage}</Notice></div>}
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
