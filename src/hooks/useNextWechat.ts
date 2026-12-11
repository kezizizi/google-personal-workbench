import { useEffect, useRef, useState } from "react";
import type { Analysis, ArchiveDetail, Collection, Job, Log, Runs } from "@/lib/apiTypes";
import { ApiError, api } from "@/lib/api";
import { collectionResultLine } from "@/lib/nextInbox";
import { useAction } from "@/components/shared";

const analysisStageNames: Record<string, string> = {
  preparing: "准备请求", sending: "已发送，等待模型", thinking: "模型正在思考", writing: "模型正在作答", reviewing: "核对原文证据",
};
export const analysisStageText = (stage?: string) => analysisStageNames[stage ?? ""] || "准备中";

/**
 * 「导入」抽屉里微信采集与文本提案的数据与动作：接口、轮询（采集任务 2 秒、采集状态 2.5 秒、分析任务 2 秒）、
 * sessionStorage 续接与旧版 ImportPanel 一致，只是文案与流程按新版决定改写。
 * active 为 false（抽屉关闭或不在「微信采集」标签页）时停止轮询。
 */
export function useNextWechat(active: boolean, refresh: () => Promise<void>, openCandidates: (message?: string) => void, notify?: (message: string) => void) {
  const [text, setText] = useState("");
  const [runs, setRuns] = useState<Runs>();
  const [runError, setRunError] = useState("");
  const [keepProgress, setKeepProgress] = useState(false);
  const [logs, setLogs] = useState<Log[]>();
  const [archive, setArchive] = useState("");
  const [message, setMessage] = useState("");
  const [analysis, setAnalysis] = useState<Job<Analysis>>();
  const [collection, setCollection] = useState<Job<Collection>>();
  const [jobError, setJobError] = useState("");
  const [analysisMessage, setAnalysisMessage] = useState("");
  const [detail, setDetail] = useState<ArchiveDetail>();
  const [preview, setPreview] = useState<ArchiveDetail>();
  const [confirmUndo, setConfirmUndo] = useState<{ end: string; runId: string }>();
  const textAction = useAction();
  const analysisStart = useAction();
  const cancelRequest = useAction();
  const collectionStart = useAction();
  const archiveList = useAction();
  const progressUndo = useAction();
  const detailLoad = useAction<string>();
  const previewLoad = useAction<string>();
  const notifyRef = useRef(notify);
  notifyRef.current = notify;
  const statusListener = useRef(refresh);
  statusListener.current = refresh;
  const openCandidatesRef = useRef(openCandidates);
  openCandidatesRef.current = openCandidates;
  const analysisId = analysis?.state === "running" ? analysis.job_id : undefined;
  const collectionId = collection?.state === "running" ? collection.job_id : undefined;

  function openDetail(path: string) {
    void detailLoad.run(async () => {
      const loaded = await api.wechatArchive(path, AbortSignal.timeout(10000));
      setDetail(loaded);
      setLogs(current => current ? current.map(row => row.md_path === path ? { ...row, analyzed: loaded.archive.analyzed } : row) : current);
    }, path);
  }
  function showAnalysis(result: Analysis) {
    const items = result.proposals || [];
    const note = result.status === "cancelled" ? "已取消分析，旧的候选不受影响。" : !result.ok ? `分析失败：${result.error || "未知原因"}。可以重试，旧的候选不受影响。` :
      items.length ? `分析完成 · 得到 ${items.length} 条提案` : "分析完成，没有发现可纳管的提案。";
    setAnalysisMessage(note);
    if (result.ok && items.length) openCandidatesRef.current(note);
    else notifyRef.current?.(note);
  }

  useEffect(() => { // 刷新页面后续接进行中的任务（不依赖抽屉是否打开）
    const saved = sessionStorage.getItem("workbench-wechat-analysis");
    if (saved) setAnalysis(value => value ?? { job_id: saved, state: "running", elapsed_seconds: 0 });
    const savedCollection = sessionStorage.getItem("workbench-wechat-collection");
    if (savedCollection) setCollection(value => value ?? { job_id: savedCollection, state: "running", elapsed_seconds: 0 });
  }, []);

  useEffect(() => {
    if (!analysisId) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const job = await api.analysisJob(analysisId, AbortSignal.timeout(8000));
        if (stopped) return;
        setAnalysis(job);
        setJobError("");
        if (job.state === "finished") {
          sessionStorage.removeItem("workbench-wechat-analysis");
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
  }, [analysisId]);

  useEffect(() => {
    if (!collectionId) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const job = await api.collectionJob(collectionId, AbortSignal.timeout(8000));
        if (stopped) return;
        setCollection(job);
        if (job.state === "finished") {
          sessionStorage.removeItem("workbench-wechat-collection");
          setArchive(job.result?.md_path || "");
          setMessage(collectionResultLine(job.result));
          if (job.result?.md_path) openDetail(job.result.md_path);
          void statusListener.current().catch(() => {});
          notifyRef.current?.(collectionResultLine(job.result));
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
  }, [collectionId]);

  useEffect(() => {
    if (!active) return;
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
  }, [active]);

  const collecting = collectionStart.busy || !!collectionId || !!runs?.active_runs.length;
  const analyzing = analysisStart.busy || !!analysisId;

  return {
    text, setText, runs, runError, keepProgress, setKeepProgress, logs, archive, message, setMessage, analysis, collection,
    jobError, analysisMessage, detail, preview, setPreview, confirmUndo, setConfirmUndo,
    textAction, analysisStart, cancelRequest, collectionStart, archiveList, progressUndo, detailLoad, previewLoad,
    resetNotices() { setMessage(""); setPreview(undefined); setAnalysisMessage(""); },
    collecting, analyzing, analysisId, collectionId, openDetail,
    parseText() {
      return textAction.run(async () => {
        const result = await api.parseText({ text: text.trim() });
        if (!result.ok) throw new Error(result.error || "本次分析未生成提案。");
        const items = result.proposals || [];
        setMessage(items.length ? "" : "没有发现可纳管的提案。");
        if (items.length) openCandidatesRef.current();
      });
    },
    analyze(path: string) {
      return analysisStart.run(async () => {
        setPreview(undefined);
        setAnalysisMessage("");
        setJobError("");
        const job = await api.startAnalysis({ md_path: path }, AbortSignal.timeout(10000));
        if (job.state === "finished") {
          sessionStorage.removeItem("workbench-wechat-analysis");
          setAnalysis(job);
          showAnalysis(job.result ?? { ok: false });
          return;
        }
        sessionStorage.setItem("workbench-wechat-analysis", job.job_id);
        setAnalysis(job);
      });
    },
    previewAnalysis(path: string) {
      void previewLoad.run(async () => { setPreview(await api.wechatArchive(path, AbortSignal.timeout(10000))); }, path);
    },
    cancelAnalysis(jobId: string) {
      void cancelRequest.run(async () => { await api.cancelAnalysis({ job_id: jobId }, AbortSignal.timeout(8000)); });
    },
    startCollect() {
      return collectionStart.run(async () => {
        setMessage("");
        setArchive("");
        const job = await api.startCollection({ mode: "since_last", no_advance: keepProgress }, AbortSignal.timeout(10000));
        sessionStorage.setItem("workbench-wechat-collection", job.job_id);
        setCollection({ ...job, state: "running" });
      });
    },
    loadLogs() {
      return archiveList.run(async () => { setLogs((await api.wechatLogs()).logs); });
    },
    undoProgress() {
      if (!confirmUndo) {
        const { end, undo_run_id: runId } = runs?.watermark ?? {};
        if (end && runId) setConfirmUndo({ end, runId });
        return;
      }
      void progressUndo.run(async () => {
        const result = await api.undoWatermark({ end: confirmUndo.end, run_id: confirmUndo.runId });
        setConfirmUndo(undefined);
        setMessage(result.end ? `采集进度已恢复到 ${result.end}` : "已撤销上次采集进度");
        setRuns(await api.wechatRuns(AbortSignal.timeout(8000)));
      });
    },
  };
}
