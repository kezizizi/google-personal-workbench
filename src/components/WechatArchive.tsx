import { uiText } from "@/lib/utils";
import type { ArchiveAnalysis, ArchiveDetail, ArchiveWindow, Run } from "@/lib/apiTypes";
import { type Overview } from "@/lib/model";
import { Badge } from "@/components/ui";
import { Notice } from "./shared";

export const stageNames = { prepare: "准备", discover: "发现会话", history: "读取历史", archive: "写入归档", attachments: "处理附件",
  isolated: "隔离归档", binding: "绑定附件", watermark: "推进水位线", analysis: "分析提案", brief: "生成简报" };
export const runStates: Record<string, string> = { running: "运行中", stalled: "进展停滞", success: "成功", partial: "部分完成", failed: "失败", interrupted: "已中断", skipped: "跳过" };
export const watermarkStates: Record<string, string> = { success: "已推进", skipped: "未推进", running: "正在写入", failed: "写入失败", interrupted: "写入中断" };
const incompleteReasons: Record<string, string> = {
  budget: "时间预算用完", model_unavailable: "模型连续超时",
};
export function windowText(window?: ArchiveWindow | null) {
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
export function ArchiveDetailView({ detail, overview }: { detail: ArchiveDetail; overview?: Overview }) {
  const { archive, analysis } = detail;
  return <article className="grid gap-3 rounded-md bg-secondary p-4">
    <section className="grid gap-1">
      <h3 className="text-xs font-medium text-ink-secondary">这份归档是什么</h3>
      <p className="text-sm font-medium tabular-nums">{windowText(archive.window)}</p>
      <p className="text-xs text-ink-secondary">{archive.messages} 条消息 · 扫描到 {archive.chats_count} 个会话{archive.attachments ? " · 另有附件归档" : ""}</p>
      {!!archive.chats.length && <p className="text-xs text-ink-secondary">会话分布：{archive.chats.slice(0, 8).map(row => `${row.chat} ${row.count}`).join(" · ")}{archive.chats.length > 8 ? ` 等 ${archive.chats.length} 个` : ""}</p>}
      <p className="break-all text-xs text-ink-secondary">{archive.md_path}</p>
    </section>
    <section className="grid gap-1">
      <h3 className="text-xs font-medium text-ink-secondary">分析了什么</h3>
      {analysis ? <>
        <p className="text-xs text-ink-secondary">{coverageText(analysis)}</p>
        <p className="text-xs text-ink-secondary">归档正文 {analysis.archive_chars} 字{analysis.excluded_sessions ? `，按「仅归档」规则跳过 ${analysis.excluded_sessions} 个会话后` : ""}本轮读了 {analysis.analyzed_chars} 字。</p>
        {analysis.truncated && <p className="text-xs text-danger">只读了其中一部分：输入上限 {analysis.input_chars} 字。</p>}
        {!!analysis.unresolved_off_model_rules && <p className="text-xs text-danger">另有 {analysis.unresolved_off_model_rules} 条按会话 ID 或关键词写的规则在归档这一层判断不了，没有生效。</p>}
        {!!analysis.chunk_failures.length && <ul className="list-disc pl-5 text-xs text-danger">
          {analysis.chunk_failures.map(row => <li key={row.chunk}>{`第 ${row.chunk} 个分片：${uiText(row.reason)}`}</li>)}
        </ul>}
        {analysis.proposals.length ? <ul className="grid gap-1">{analysis.proposals.map((proposal, index) => <li key={index} className="rounded-md bg-card p-2 text-xs">
          <span className="font-medium">{uiText(proposal.summary)}</span>
          <span className="block text-ink-secondary">{proposal.kind === "event" ? "活动" : proposal.kind === "task" ? "待办" : "类型待确认"} · {overview?.categories.find(category => category.id === proposal.category)?.name || "未指定分类"}
            {proposal.start_at ? ` · ${proposal.start_at}` : ""}{proposal.due_at ? ` · 截止 ${proposal.due_at}` : ""}
            {proposal.mode === "append" ? " · 追加进展" : ""}</span>
          {!!proposal.goal && <span className="block text-ink-secondary">{uiText(proposal.goal)}</span>}
        </li>)}</ul> : <p className="text-xs text-ink-secondary">这一轮没有提出候选卡片。</p>}
      </> : <p className="text-xs text-ink-secondary">这份归档还没有分析结果。</p>}
    </section>
  </article>;
}
export function RunSummary({ run }: { run: Run }) {
  const active = run.state === "running" || run.state === "stalled";
  return <article className="grid gap-2 rounded-md bg-secondary p-4">
    <p className="break-all text-xs text-ink-muted">采集轮次编号 {run.run_id}</p>
    <div className="flex flex-wrap items-center gap-2"><Badge tone={run.state === "failed" || run.state === "interrupted" ? "danger" : "success"}>{runStates[run.state] || run.state}</Badge><span className="text-xs tabular-nums text-ink-secondary">{run.elapsed_seconds} 秒</span></div>
    {active && <p className="text-sm" role="status">当前阶段 · {stageNames[run.stage as keyof typeof stageNames] || run.stage}
      {run.last_progress_at && ` · 最近更新 ${new Date(run.last_progress_at).toLocaleTimeString()}`}</p>}
    {run.outcomes && <p className="text-xs text-ink-secondary">本地已归档 {run.outcomes.messages} 条 · 水位线 {run.outcomes.watermark_before ?? "未建立"} → {run.outcomes.watermark_after ?? "未建立"}</p>}
    <ol className="grid grid-cols-2 gap-1 text-xs">{Object.entries(stageNames).filter(([key]) => active || run.stages.some(stage => stage.stage === key)).map(([key, label]) => {
      const stage = run.stages.find(item => item.stage === key);
      const progress = stage?.progress || (run.stage === key ? run.progress : undefined);
      return <li key={key} className="rounded-md bg-card p-2"><span className="font-medium">{label}</span>
        <span className="block text-ink-secondary">{stage ? runStates[stage.state] || stage.state : "未开始"}</span>
        {progress && <span className="block tabular-nums">已处理 {progress.completed}/{progress.total} {progress.unit === "sessions" ? "个会话" : progress.unit === "chunks" ? "个分片" : "项"}{progress.failed > 0 && ` · 失败 ${progress.failed} 项`}</span>}
        {stage?.skip_reason && <span className="block text-ink-secondary">{stage.skip_reason}</span>}
        {stage?.error_detail && <span className="block break-words text-danger">{stage.error_detail}</span>}
        {stage?.error_detail?.includes("找不到聊天对象") && <p className="mt-1 text-ink-secondary">采集工具无法在联系人索引中解析该会话，部分消息可能未采到。</p>}
      </li>;
    })}</ol>
    {run.error && <Notice error>{run.error}</Notice>}
  </article>;
}
