import { useId, useState } from "react";
import { Play } from "lucide-react";
import type { ArchiveDetail, Log, Run } from "@/lib/apiTypes";
import type { Overview, Setup } from "@/lib/model";
import { wechatPrerequisite } from "@/lib/setup";
import {
  collectStateNames, currentStageSentence, failureSentence, fileNameOf, formatClock, formatMoment, friendlyWechatError, lastRunLine, overallPercent, stalledHint,
} from "@/lib/nextInbox";
import { analysisStageText, useNextWechat } from "@/hooks/useNextWechat";
import { NextButton, NextCheckbox, NextDisabledReason, NextDisclosure, NextEmpty, NextNotice, NextProgress, NextTabs } from "./next-ui";

const windowLine = (window: { start?: string; end?: string; hours?: number | null } | null | undefined, tz?: string) =>
  !window?.end ? "没有写明时间范围" : `${window.start ? formatMoment(window.start, tz) : "未记录"} → ${formatMoment(window.end, tz)}${typeof window.hours === "number" ? `（${window.hours} 小时）` : ""}`;

/** 归档要点：时间范围、消息数、分析得到的提案；完整路径与分析细节收进「详情」。 */
function ArchiveSummary({ detail, overview }: { detail: ArchiveDetail; overview?: Overview }) {
  const tz = overview?.time_zone;
  const { archive, analysis } = detail;
  return <div className="next-inbox-archive-detail">
    <p className="next-inbox-body">{windowLine(archive.window, tz)}</p>
    <p className="next-inbox-meta">{archive.messages} 条消息 · {archive.chats_count} 个会话{archive.attachments ? " · 另有附件归档" : ""}</p>
    {analysis ? (analysis.proposals.length
      ? <ul className="next-inbox-changes" aria-label="分析得到的提案">{analysis.proposals.map((proposal, index) => <li key={index}>
        {proposal.summary}
        <span className="next-inbox-meta"> · {proposal.kind === "event" ? "活动" : proposal.kind === "task" ? "待办" : "类型待确认"} · {overview?.categories.find(category => category.id === proposal.category)?.name || "未指定分类"}{proposal.mode === "append" ? " · 追加进展" : ""}</span>
      </li>)}</ul>
      : <p className="next-inbox-meta">这一轮没有提出候选卡片。</p>)
      : <p className="next-inbox-meta">这份归档还没有分析结果。</p>}
    <NextDisclosure compact title="详情">
      <p className="next-inbox-meta">文件：{archive.filename}</p>
      <p className="next-inbox-meta next-inbox-path">完整路径：{archive.md_path}</p>
      {!!archive.chats.length && <p className="next-inbox-meta">会话分布：{archive.chats.slice(0, 8).map(row => `${row.chat} ${row.count}`).join(" · ")}{archive.chats.length > 8 ? ` 等 ${archive.chats.length} 个` : ""}</p>}
      {analysis && <>
        <p className="next-inbox-meta">归档正文 {analysis.archive_chars} 字{analysis.excluded_sessions ? `，按「仅归档」规则跳过 ${analysis.excluded_sessions} 个会话后` : ""}本轮读了 {analysis.analyzed_chars} 字。{analysis.generated_at ? `分析时间 ${formatMoment(analysis.generated_at, tz)}。` : ""}</p>
        {analysis.truncated && <p className="next-inbox-meta">只读了其中一部分：输入上限 {analysis.input_chars} 字。</p>}
        {!!analysis.unresolved_off_model_rules && <p className="next-inbox-meta">另有 {analysis.unresolved_off_model_rules} 条按会话 ID 或关键词写的规则在归档这一层判断不了，没有生效。</p>}
      </>}
    </NextDisclosure>
  </div>;
}

function RunRow({ run, tz }: { run: Run; tz?: string }) {
  const failed = run.state === "failed" || run.state === "interrupted" || run.state === "partial";
  const when = formatMoment(run.finished_at || run.started_at, tz);
  const count = run.outcomes ? `${run.outcomes.messages} 条消息` : "";
  return <NextDisclosure compact title={[when, collectStateNames[run.state] || run.state, count].filter(Boolean).join(" · ")}>
    <p className="next-inbox-meta">耗时 {run.elapsed_seconds} 秒{run.outcomes ? ` · 采集进度 ${run.outcomes.watermark_before ?? "未建立"} → ${run.outcomes.watermark_after ?? "未建立"}` : ""}</p>
    {failed && <p className="next-inbox-meta">{failureSentence(run)}</p>}
    <NextDisclosure compact title="详情"><p className="next-inbox-meta next-inbox-path">采集轮次编号：{run.run_id}</p></NextDisclosure>
  </NextDisclosure>;
}

function LogRow({ log, detail, busy, analyzing, openingPath, previewingPath, open, analyze, overview }: {
  log: Log; detail?: ArchiveDetail; busy: boolean; analyzing: boolean; openingPath?: string; previewingPath?: string; open: () => void; analyze: () => void; overview?: Overview;
}) {
  return <div className="next-inbox-log">
    <div className="next-inbox-item-head">
      <span className="next-inbox-item-title">{formatMoment(log.window?.end || log.mtime, overview?.time_zone)}</span>
      <span className="next-inbox-meta">{log.analyzed ? "已分析" : "未分析"}</span>
    </div>
    <p className="next-inbox-meta">{log.messages ? `${log.messages} 条消息` : "消息数未记录"}{log.chats_count ? ` · ${log.chats_count} 个会话` : ""} · {fileNameOf(log.filename)}</p>
    <div className="next-inbox-actions">
      <NextButton size="sm" variant="ghost" disabled={busy} onClick={open}>{openingPath === log.md_path ? "读取中…" : "查看分析结果"}</NextButton>
      <NextButton size="sm" disabled={analyzing || busy} onClick={analyze}>{previewingPath === log.md_path ? "读取中…" : "分析"}</NextButton>
    </div>
    {detail?.archive.md_path === log.md_path && <ArchiveSummary detail={detail} overview={overview} />}
  </div>;
}

export function NextInboxImport({ open, overview, setup, refresh, openSettings, openCandidates, notify }: {
  open: boolean; overview?: Overview; setup?: Setup; refresh: () => Promise<void>; openSettings: () => void; openCandidates: (message?: string) => void; notify?: (message: string) => void;
}) {
  const [tab, setTab] = useState("text");
  const wechat = useNextWechat(open && tab === "wechat", refresh, openCandidates, notify);
  const textReason = useId();
  const collectReason = useId();
  const confirmReason = useId();
  const keepReason = useId();
  const { runs, text, preview } = wechat;
  const enabled = !!setup?.settings.wechat || (!!overview?.messages_mode && overview.messages_mode !== "manual");
  const prerequisite = wechatPrerequisite(setup);
  const activeRun = runs?.active_runs[0];
  const lastRun = runs?.recent_runs[0];
  const collectBlock = !enabled ? "微信采集未开启，请先到设置里开启" : prerequisite === "not_installed" ? "未检测到采集工具，请先到设置里检测" : wechat.collecting ? "正在采集，请等待完成" : "";
  const progress = runs?.watermark;
  const progressText = wechat.runError ? "暂时无法读取" : progress?.end ? formatMoment(progress.end, overview?.time_zone) : (progress ? "尚未建立" : runs ? "重启工作台后可读取" : "读取中…");
  const previewBlock = !preview?.model_scope?.sessions.length ? "本轮没有可发送的会话消息" : !preview.model_scope.model_label ? "请先在设置里配置模型" : wechat.analyzing ? "正在分析" : "";
  const analysisLine = wechat.analysis?.progress
    ? `正在分析归档 · ${wechat.analysis.progress.total > 1 ? `第 ${Math.min(wechat.analysis.progress.completed + 1, wechat.analysis.progress.total)}/${wechat.analysis.progress.total} 批 · ` : ""}${analysisStageText(wechat.analysis.stage)}`
    : "正在准备分析归档…";
  const errorText = wechat.collectionStart.error || wechat.archiveList.error || wechat.analysisStart.error || wechat.jobError || wechat.progressUndo.error || wechat.detailLoad.error || wechat.previewLoad.error;

  return <div className="next-inbox-import">
    <NextTabs aria-label="导入方式" value={tab} onValueChange={next => { if (wechat.textAction.busy) return;
      wechat.resetNotices();
      setTab(next); }}
      tabs={[{ id: "text", label: "文本提案", panelId: "next-import-text" }, { id: "wechat", label: "微信采集", panelId: "next-import-wechat" }]} />
    {tab === "text" ? <section id="next-import-text" role="tabpanel" aria-labelledby="next-tab-text" className="next-inbox-stack">
      {wechat.textAction.error && <NextNotice tone="danger">{friendlyWechatError(wechat.textAction.error)}</NextNotice>}
      {wechat.message && <NextNotice>{wechat.message}</NextNotice>}
      <textarea rows={8} aria-label="待解析文本" className="next-field-textarea" placeholder="粘贴待整理的消息、会议纪要或笔记…" value={text}
        onChange={event => wechat.setText(event.target.value)} />
      <div className="next-inbox-actions">
        <NextButton data-feature="INBOX-06.01" variant="primary" disabled={wechat.textAction.busy || !text.trim()} aria-describedby={!text.trim() ? textReason : undefined}
          onClick={() => void wechat.parseText()}>{wechat.textAction.busy ? "解析中…" : "解析提案"}</NextButton>
        {!text.trim() && <NextDisabledReason id={textReason}>请先粘贴文本</NextDisabledReason>}
      </div>
    </section> : <section id="next-import-wechat" role="tabpanel" aria-labelledby="next-tab-wechat" className="next-inbox-stack">
      {!enabled && prerequisite === "not_installed" && <NextNotice data-feature="INBOX-07.01" aria-label="微信采集前置条件" tone="attention"
        action={<NextButton size="sm" onClick={openSettings}>前往安装采集工具</NextButton>}>
        <strong>当前为手动模式，且尚未安装微信采集工具。</strong> 采集前需先在「设置 → 消息来源」安装采集工具并开启微信采集；也可以在「文本提案」粘贴聊天内容，由 AI 提取待办。
      </NextNotice>}
      {enabled && prerequisite === "not_installed" && <NextNotice data-feature="INBOX-07.01" aria-label="微信采集前置条件" tone="attention"
        action={<NextButton size="sm" onClick={openSettings}>前往检测采集工具</NextButton>}>
        <strong>已开启微信采集，但本机未检测到采集工具。</strong> 请在「设置 → 消息来源」重新安装或检测采集工具。
      </NextNotice>}
      {!enabled && prerequisite !== "not_installed" && <NextNotice data-feature="INBOX-07.01" aria-label="微信采集前置条件"
        action={<NextButton size="sm" onClick={openSettings}>前往设置</NextButton>}>微信采集未开启。可在「设置 → 消息来源」开启微信采集。</NextNotice>}

      <div className="next-inbox-statusline" aria-label="采集状态">
        <p className="next-inbox-body">{wechat.runError ? wechat.runError : activeRun ? "这一轮采集进行中" : runs ? lastRunLine(lastRun, overview?.time_zone) : "读取采集状态中…"}</p>
        <div className="next-inbox-actions">
          <NextButton data-feature="INBOX-07.03" variant="primary" disabled={!!collectBlock} aria-describedby={collectBlock ? collectReason : undefined}
            onClick={() => void wechat.startCollect()}><Play className="size-4" aria-hidden="true" />{wechat.collecting ? "采集中…" : "采集新消息"}</NextButton>
          {collectBlock && <NextDisabledReason id={collectReason}>{collectBlock}</NextDisabledReason>}
        </div>
        <p className="next-inbox-meta">将用<a href="#/settings/models">设置里的模型</a>分析</p>
      </div>

      {errorText && <NextNotice tone="danger">{friendlyWechatError(errorText)}</NextNotice>}
      {wechat.message && <NextNotice>{wechat.message}</NextNotice>}
      {wechat.collectionId && !activeRun && <p role="status" className="next-inbox-meta">正在确认采集任务状态…</p>}
      {activeRun && <div className="next-inbox-running" aria-label="采集进行中">
        <NextProgress aria-label="采集总体进度" value={overallPercent(activeRun)} max={100} />
        <p role="status" className="next-inbox-meta">{currentStageSentence(activeRun)} · 已用 {activeRun.elapsed_seconds} 秒{activeRun.last_progress_at && formatClock(activeRun.last_progress_at) ? ` · 最近更新 ${formatClock(activeRun.last_progress_at)}` : ""}</p>
        {activeRun.state === "stalled" && <NextNotice tone="attention">{stalledHint(activeRun)}</NextNotice>}
      </div>}
      {!wechat.collecting && lastRun && (lastRun.state === "failed" || lastRun.state === "interrupted" || lastRun.state === "partial") &&
        <NextNotice tone="danger" aria-label="上次采集失败">上次采集{failureSentence(lastRun)}</NextNotice>}
      {archiveSummaryButton(wechat)}

      <NextDisclosure data-feature="INBOX-07.02" title="更多选项" summary={<span className="next-inbox-meta">这次采集后不前移进度：{wechat.keepProgress ? "是" : "否"}</span>}>
        <p className="next-inbox-meta">当前采集进度：{progressText}{!wechat.runError && progress?.end ? "（下次采集从此时间开始，采集电脑时间）" : ""}{!wechat.runError && progress && !progress.end ? "（首次手动采集最近 3 天）" : ""}</p>
        {enabled && progress && <div className="next-inbox-actions">
          <NextCheckbox checked={wechat.keepProgress} onCheckedChange={wechat.setKeepProgress} disabled={wechat.collecting}
            aria-describedby={wechat.collecting ? keepReason : undefined} label="这次采集后不前移进度" />
          {wechat.collecting && <NextDisabledReason id={keepReason}>采集进行中，结束后可修改</NextDisabledReason>}
        </div>}
        {!!progress?.undo_run_id && !wechat.collecting && <div className="next-inbox-stack">
          {wechat.confirmUndo && <p className="next-inbox-meta">撤销后采集进度回到 {wechat.confirmUndo.end}。下次采集会重新读取这一轮的时间段，本机归档和已生成的结果会保留。</p>}
          <div className="next-inbox-actions">
            <NextButton size="sm" variant={wechat.confirmUndo ? "danger-outline" : "secondary"} disabled={wechat.progressUndo.busy} onClick={wechat.undoProgress}>
              {wechat.confirmUndo ? "确认撤销" : "撤销上次采集进度"}</NextButton>
            {wechat.confirmUndo && <NextButton size="sm" variant="ghost" onClick={() => wechat.setConfirmUndo(undefined)}>取消</NextButton>}
          </div>
        </div>}
      </NextDisclosure>

      {preview && <section aria-label="确认发送范围" className="next-inbox-preview">
        <h3 className="next-inbox-subtitle">确认发送范围</h3>
        <p className="next-inbox-meta">将使用的模型：{preview.model_scope?.model_label || "未配置"}</p>
        {preview.model_scope?.sessions.length ? <>
          <p className="next-inbox-meta">本轮将发送以下会话的消息，以及相关卡片、日程和待确认提案。</p>
          <ul className="next-inbox-list next-inbox-scroll">{preview.model_scope.sessions.map(name => <li key={name}>{name}</li>)}</ul>
        </> : <NextNotice>本轮没有可发送的会话消息。</NextNotice>}
        <div className="next-inbox-actions" data-feature="INBOX-07.05">
          <NextButton size="sm" variant="primary" disabled={!!previewBlock} aria-describedby={previewBlock ? confirmReason : undefined}
            onClick={() => void wechat.analyze(preview.archive.md_path)}>确认分析</NextButton>
          <NextButton size="sm" variant="ghost" onClick={() => wechat.setPreview(undefined)}>取消</NextButton>
          {previewBlock && <NextDisabledReason id={confirmReason}>{previewBlock}</NextDisabledReason>}
        </div>
      </section>}
      {wechat.analyzing && <div className="next-inbox-actions" data-feature="INBOX-07.05">
        <p role="status" className="next-inbox-meta">{analysisLine}{wechat.analysis ? ` · 已用 ${wechat.analysis.elapsed_seconds} 秒` : ""}</p>
        {wechat.analysisId && <NextButton size="sm" disabled={wechat.cancelRequest.busy} onClick={() => wechat.cancelAnalysis(wechat.analysisId!)}>
          {wechat.cancelRequest.busy ? "正在取消…" : "取消分析"}</NextButton>}
      </div>}
      {wechat.analysisMessage && <NextNotice tone={wechat.analysis?.result?.ok === false ? "danger" : "info"}>{wechat.analysisMessage}</NextNotice>}

      <section aria-label="近期采集轮次" className="next-inbox-stack">
        <h3 className="next-inbox-subtitle">近期采集轮次</h3>
        {runs && !runs.active_runs.length && !runs.recent_runs.length && <NextEmpty>暂无采集记录。</NextEmpty>}
        {runs?.recent_runs.map(run => <RunRow key={run.run_id} run={run} tz={overview?.time_zone} />)}
      </section>

      <section aria-label="近期归档" className="next-inbox-stack" data-feature="INBOX-07.04">
        <div className="next-inbox-item-head">
          <h3 className="next-inbox-subtitle">近期归档</h3>
          <NextButton size="sm" disabled={wechat.archiveList.busy} onClick={() => void wechat.loadLogs()}>{wechat.archiveList.busy ? "读取归档列表…" : "查看近期归档"}</NextButton>
        </div>
        {wechat.logs && !wechat.logs.length && <NextEmpty>暂无可分析的近期归档。</NextEmpty>}
        {wechat.logs?.map(log => <LogRow key={log.md_path} log={log} detail={wechat.detail} busy={wechat.detailLoad.busy || wechat.previewLoad.busy} analyzing={wechat.analyzing}
          openingPath={wechat.detailLoad.operation} previewingPath={wechat.previewLoad.operation} open={() => wechat.openDetail(log.md_path)} analyze={() => wechat.previewAnalysis(log.md_path)} overview={overview} />)}
      </section>
    </section>}
  </div>;
}

function archiveSummaryButton(wechat: ReturnType<typeof useNextWechat>) {
  if (!wechat.archive) return null;
  return <div className="next-inbox-actions">
    <NextButton disabled={wechat.analyzing || wechat.previewLoad.busy} onClick={() => wechat.previewAnalysis(wechat.archive)}>
      {wechat.analysisId && wechat.analysis?.archive === wechat.archive ? "分析中…" : "分析本轮提案"}</NextButton>
  </div>;
}
