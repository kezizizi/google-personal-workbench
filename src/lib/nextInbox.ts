/** 新版收件箱的纯函数：大白话文案、采集进度与时间格式。无副作用，由 nextInbox.test.mjs 覆盖。 */

import { scheduleDateTime } from "./model.ts";

export const COLLECT_STAGE_ORDER = [
  "prepare", "discover", "history", "archive", "attachments", "isolated", "binding", "watermark", "analysis", "brief",
] as const;

/** 当前阶段一句话里用的名字；不向用户展示内部的「绑定附件」「水位线」。 */
const stageSentenceNames: Record<string, string> = {
  prepare: "准备", discover: "发现会话", history: "读取历史消息", archive: "写入归档", attachments: "处理附件",
  isolated: "整理归档", binding: "整理附件", watermark: "记录采集进度", analysis: "分析提案", brief: "生成简报",
};

export const collectStateNames: Record<string, string> = {
  running: "运行中", stalled: "进展停滞", success: "成功", partial: "部分完成", failed: "失败", interrupted: "已中断", skipped: "已跳过",
};

export const sourceLabel = (source?: string) => !source ? "手动" : source === "wechat" ? "微信" : source;

const toolNames: Record<string, string> = {
  update_card: "修改行动卡", upsert_schedule: "日程", create_calendar_entry: "新建日程", create_entry: "新建日程",
  save_memory: "记为偏好 / 档案", refresh_brief: "刷新简报", collect_wechat: "微信采集", start_dispatch: "派单",
  inbox_batch: "整理收件箱", propose_collection_scope: "微信采集范围", save_identity_profile: "身份档案",
};
/** 助手提议的动作名；没登记的一律写「助手建议」，不外露工具名。 */
export const toolLabel = (tool: string) => toolNames[tool] || "助手建议";

const pad = (value: number) => String(value).padStart(2, "0");

/** 24 小时制 HH:MM:SS（本机时区）；无法解析时返回空字符串。 */
export function formatClock(value?: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return "";
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

/** YYYY-MM-DD HH:MM；带时区的时间按工作台时区换算（没有指定时才用浏览器时区），不带时区的只做截断。 */
export function formatMoment(value?: string | null, timeZone?: string | null): string {
  if (!value) return "";
  return scheduleDateTime(value, timeZone).replace("T", " ");
}

/** 后端的英文错误换成中文；没登记的原样返回。 */
export function friendlyWechatError(text: string): string {
  if (!text) return text;
  if (/restricted/i.test(text)) return "该归档位于受保护子树，工作台无法分析。";
  if (/not found/i.test(text)) return "找不到这份归档，可能已被移动或删除。";
  return text;
}

export const fileNameOf = (path: string) => path.split(/[\\/]/).filter(Boolean).pop() || path;

export type RunLike = {
  state: string; stage: string; error?: string | null; error_detail?: string | null; elapsed_seconds: number;
  progress?: { completed: number; total: number } | null;
  stages: { stage: string; state: string; error_detail?: string | null }[];
  started_at?: string | null; finished_at?: string | null; last_progress_at?: string | null;
};

/** 总体进度 0–100：已完成的阶段数加上当前阶段的子进度，除以 10。 */
export function overallPercent(run: RunLike): number {
  const index = Math.max(0, COLLECT_STAGE_ORDER.indexOf(run.stage as (typeof COLLECT_STAGE_ORDER)[number]));
  const sub = run.progress && run.progress.total > 0 ? Math.min(1, run.progress.completed / run.progress.total) : 0;
  return Math.min(100, Math.round(((index + sub) / COLLECT_STAGE_ORDER.length) * 100));
}

export const currentStageSentence = (run: RunLike) => `当前阶段：${stageSentenceNames[run.stage] || "处理中"}`;

/** 失败时写清失败在哪一阶段和原因（只写一次）。 */
export function failureSentence(run: RunLike): string {
  const failed = run.stages.find(row => row.state === "failed" || row.state === "interrupted")
    || run.stages.find(row => row.state === "partial");
  const stage = failed?.stage || run.stage;
  const reason = failed?.error_detail || run.error_detail || run.error || "原因未记录";
  return `在「${stageSentenceNames[stage] || "采集"}」阶段${run.state === "interrupted" ? "中断" : "失败"}：${reason}`;
}

/** 顶部一行状态：上次采集时间、结果、耗时。 */
export function lastRunLine(run?: RunLike, timeZone?: string | null): string {
  if (!run) return "还没有采集记录";
  const when = formatMoment(run.finished_at || run.started_at, timeZone);
  return `上次采集${when ? ` ${when}` : ""} · ${collectStateNames[run.state] || run.state} · 耗时 ${run.elapsed_seconds} 秒`;
}

/** 停滞时的提示：几分钟没有进展，以及去哪里排查。 */
export function stalledHint(run: RunLike, now = Date.now()): string {
  const last = run.last_progress_at ? new Date(run.last_progress_at).getTime() : NaN;
  const minutes = Number.isFinite(last) ? Math.max(1, Math.round((now - last) / 60000)) : undefined;
  return `${minutes ? `已 ${minutes} 分钟没有进展，` : "进展停滞，"}可以到「设置 → 诊断」里查看这一轮的记录。`;
}

/** 采集结束后的一句话结果。 */
export function collectionResultLine(result: {
  total_messages?: number; watermark_advanced?: boolean; error?: string; message?: string;
  analysis?: { status: string; pending_count: number; error?: string };
} | undefined): string {
  if (!result) return "采集已结束，请查看近期采集轮次。";
  const count = typeof result.total_messages === "number" ? `已归档 ${result.total_messages} 条消息` : "";
  const progress = result.watermark_advanced === true ? "采集进度已前移" : result.watermark_advanced === false ? "采集进度没有前移" : "";
  const chain = result.analysis ? [
    result.analysis.status === "failed" ? `分析失败：${result.analysis.error || "未知原因"}` : "",
    result.analysis.pending_count ? `${result.analysis.pending_count} 条候选待审` : "",
  ].filter(Boolean).join("，") : "";
  return [[count, progress].filter(Boolean).join("，"), chain, result.error || result.message].filter(Boolean).join("。") || "采集已结束，请查看近期采集轮次。";
}

/** 要显示的类型筛选：待处理里数量为 0 的隐藏；已处理里只留有记录的类型；当前选中的始终保留。 */
export function visibleTypes<T extends { type: string; count: number }>(
  types: T[], state: "pending" | "handled", handledTypes: string[], selected: string,
): T[] {
  return types.filter(row => row.type === selected
    || (state === "pending" ? row.count > 0 : handledTypes.includes(row.type)));
}
