import { ArchiveDetailView, RunSummary, runStates, stageNames, watermarkStates, windowText } from "./WechatArchive";
import type { Runs, Log, ArchiveDetail, Analysis, Collection, Job } from "@/lib/apiTypes";
import { useEffect, useRef, useState } from "react";
import { ApiError, api } from "@/lib/api";
import { wechatPrerequisite } from "@/lib/setup";
import type { Overview, Setup } from "@/lib/model";
import { Button, Checkbox, Textarea } from "./ui/controls";
import { Tabs } from "./ui/overlays";
import { Notice, useAction } from "./shared";

export function ImportPanel({ overview, setup, refresh, openSettings, openCandidates }: { overview?: Overview; setup?: Setup; refresh: () => Promise<void>; openSettings: () => void; openCandidates: (message?: string) => void }) {
  const [tab, setTab] = useState("text");
  const [text, setText] = useState("");
  const [runs, setRuns] = useState<Runs>();
  const [runError, setRunError] = useState("");
  const [keepWatermark, setKeepWatermark] = useState(false);
  const [logs, setLogs] = useState<Log[]>();
  const [archive, setArchive] = useState("");
  const [message, setMessage] = useState("");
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
  const prerequisite = wechatPrerequisite(setup);
  const analysisId = analysis?.state === "running" ? analysis.job_id : undefined;
  const collectionId = collection?.state === "running" ? collection.job_id : undefined;

  function openDetail(path: string) {
    void detailLoad.run(async () => {
      const loaded = await api.wechatArchive(path, AbortSignal.timeout(10000));
      setDetail(loaded);
      setLogs(current => current ? current.map(row => row.md_path === path
        ? { ...row, analyzed: loaded.archive.analyzed, landed: loaded.archive.landed } : row) : current);
      requestAnimationFrame(() => detailRef.current?.scrollIntoView({ block: "nearest" }));
    }, path);
  }

  function showAnalysis(result: Analysis) {
    const items = result.proposals || [];
    const message = !result.ok ? result.error || "本次分析未完成，请检查模型设置后重试。" :
      result.status === "partial" ? `分析部分完成 · ${result.chunks?.failed ?? 0} 个分片失败 · 得到 ${items.length} 条提案` :
      items.length ? `分析完成 · 得到 ${items.length} 条提案` : "分析完成，没有发现可纳管的提案。";
    setAnalysisMessage(message);
    if (result.ok && items.length) openCandidates(message);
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
        const job = await api.analysisJob(analysisId, AbortSignal.timeout(8000));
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
        const job = await api.collectionJob(collectionId, AbortSignal.timeout(8000));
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
            applied.status === "failed" ? "分析或整理失败" : applied.status === "partial" ? "本轮结果待确认" : "",
            applied.new_count ? `自动接纳 ${applied.new_count} 项日程与待办` : "",
            applied.updated_count ? `追加 ${applied.updated_count} 条进展` : "",
            applied.skipped_count ? `${applied.skipped_count} 条候选待审` : "",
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
        const data = await api.wechatRuns(AbortSignal.timeout(8000));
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
      const job = await api.startAnalysis({ md_path: path }, AbortSignal.timeout(10000));
      sessionStorage.setItem("workbench-wechat-analysis", job.job_id);
      setAnalysis(job);
      if (job.state === "finished") showAnalysis(job.result ?? { ok: false });
    });
    return action.run(async () => {
      const result = await api.parseText({ text: text.trim() });
      if (!result.ok) throw new Error(result.error || "本次分析未生成提案。");
      const items = result.proposals || [];
      setMessage(items.length ? "" : "没有发现可纳管的提案。");
      if (items.length) openCandidates();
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
      setMessage("");
      setAnalysis(undefined);
      setAnalysisMessage("");
    }}>
    <div className="grid gap-3">
      {(action.error || runError) && <Notice error>{(action.error || runError).includes("restricted") ? "该归档位于受保护子树，工作台无法分析。" : action.error || runError}</Notice>}
      {message && <Notice>{message}</Notice>}
      {tab === "text" ? <>
        <Textarea rows={7} aria-label="待解析文本" placeholder="粘贴待整理的消息、会议纪要或笔记…" value={text} onChange={event => setText(event.target.value)} />
        <Button className="justify-self-start" disabled={action.busy || !text.trim()} onClick={() => void analyze()}>解析提案</Button>
      </> : <>
        {!enabled && prerequisite === "not_installed" ? <section aria-label="微信采集前置条件" className="grid gap-2 rounded-node border border-[var(--border-hairline)] bg-amber-soft/60 px-4 py-3">
          <p className="text-sm font-semibold">当前为手动模式，且尚未安装微信采集工具</p>
          <p className="text-xs leading-relaxed text-slate">采集微信消息前，需先在「设置 → 消息来源」安装采集工具并开启微信采集。也可以在「文本提案」粘贴聊天内容，由 AI 提取待办。</p>
          <Button variant="secondary" size="sm" className="justify-self-start" onClick={openSettings}>前往安装采集工具</Button>
        </section> : enabled && prerequisite === "not_installed" ? <section aria-label="微信采集前置条件" className="grid gap-2 rounded-node border border-[var(--border-hairline)] bg-amber-soft/60 px-4 py-3">
          <p className="text-sm font-semibold">已开启微信采集，但本机未检测到采集工具</p>
          <p className="text-xs leading-relaxed text-slate">采集可能失败。请在「设置 → 消息来源」重新安装或检测采集工具。</p>
          <Button variant="secondary" size="sm" className="justify-self-start" onClick={openSettings}>前往检测采集工具</Button>
        </section> : !enabled && <><Notice>微信采集未开启。可在「设置 → 消息来源」开启微信采集。</Notice><Button variant="secondary" className="justify-self-start" onClick={openSettings}>前往设置</Button></>}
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
                  const result = await api.undoWatermark({
                    end: confirmUndo.end, run_id: confirmUndo.runId,
                  });
                  setConfirmUndo(undefined);
                  setMessage(result.end ? `水位线已恢复到 ${result.end}` : "已撤销水位线推进");
                  setRuns(await api.wechatRuns(AbortSignal.timeout(8000)));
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
            const job = await api.startCollection({ mode: "since_last", no_advance: keepWatermark }, AbortSignal.timeout(10000));
            sessionStorage.setItem("workbench-wechat-collection", job.job_id);
            setCollection({ ...job, state: "running" });
          })}>{collecting ? "采集中…" : "采集增量消息"}</Button>
          {archive && <Button variant="secondary" disabled={analyzing} onClick={() => void analyze(archive)}>{analysisLabel(archive, "分析本轮提案")}</Button>}
          <Button variant="secondary" disabled={archiveList.busy} onClick={() => void archiveList.run(async () => {
            setLogs((await api.wechatLogs()).logs);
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
          <p className="text-xs text-slate">{log.analyzed ? "已分析" : "未分析"}{log.landed?.new_count ? ` · 接纳 ${log.landed.new_count} 项` : ""}{log.landed?.updated_count ? ` · 追加 ${log.landed.updated_count} 条进展` : ""}{log.landed?.pending_count ? ` · ${log.landed.pending_count} 项待审` : ""}</p>
          <p className="break-all text-xs text-slate" title={log.filename}>{log.filename}</p>
          <div className="flex flex-wrap items-center gap-1">
            <Button size="sm" variant="ghost" disabled={detailLoad.busy} onClick={() => openDetail(log.md_path)}>{detailLoad.operation === log.md_path ? "读取中…" : "查看分析结果"}</Button>
            {(log.drive_uploaded || uploaded.includes(log.filename)) ? <span className="text-xs text-slate">已上传 Drive</span> : uploadConfigured &&
              <Button size="sm" variant="ghost" disabled={archiveUpload.busy} onClick={() => void archiveUpload.run(async () => {
                await api.retryWechatUpload({ filename: log.filename });
                setUploaded(current => [...current, log.filename]);
              }, log.filename)}>{archiveUpload.operation === log.filename ? "上传中…" : "补传 Drive"}</Button>}
            <Button size="sm" variant="secondary" onClick={() => void analyze(log.md_path)} disabled={analyzing}>{analysisLabel(log.md_path)}</Button>
          </div>
          {detail?.archive.md_path === log.md_path && <div ref={detailRef}><ArchiveDetailView detail={detail} overview={overview} /></div>}
        </div>))}
        {detailLoad.error && <Notice error>{detailLoad.error}</Notice>}
        {analysisMessage && <div ref={resultRef} role="status"><Notice error={analysis?.result?.ok === false}>{analysisMessage}</Notice></div>}
      </>}
    </div>
  </Tabs>;
}
