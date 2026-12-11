/** 新版日历的纯逻辑：分类色、隐藏过滤、逾期待办（含重复待办的逾期发生）、定位重复待办、日期时间拆合。 */
import { shiftDate, type CalendarEntry } from "./calendarWeek.ts";
import type { Category } from "./model.ts";
import { nextCategoryColorVar } from "./nextBoardHelpers.ts";

/** 逾期列表向前回看的天数：重复待办的逾期发生只列这个窗口内的。 */
export const OVERDUE_LOOKBACK_DAYS = 60;
/** 定位重复待办时，向前向后各看多少天找「最近一次未完成发生」。 */
export const LOCATE_WINDOW_DAYS = 60;

/** 分类 id → 颜色变量；与新版看板同一套 8 个分类色（含旧色名映射与按序号兜底）。 */
export function categoryColors(categories: Category[]): Map<string, string> {
  return new Map(categories.map((item, index) => [item.id, nextCategoryColorVar(item.color, index)]));
}

/** 未分类或分类已不存在时用中性色。 */
export function entryColor(colors: Map<string, string>, category: string): string {
  return colors.get(category) ?? "var(--next-text-muted)";
}

/** 隐藏列表按「分类 id（未知分类算未分类）」过滤，与旧版一致。 */
export function isHiddenEntry(hidden: string[], known: Set<string>, category: string): boolean {
  return hidden.includes(known.has(category) ? category : "");
}

export function hiddenCount(hidden: string[], known: Set<string>): number {
  return new Set(hidden.filter(id => known.has(id))).size;
}

export interface OverdueItem { entry: CalendarEntry; overdueDays: number; day: string }

const dayDiff = (from: string, to: string) => Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000);

/**
 * 逾期的待办：普通待办（来自全部日程，按截止日）+ 重复待办已过期未完成的发生（来自 [今天-60 天, 今天) 的展开结果）。
 * 逾期天数大的在前；同天数按标题。
 */
export function overdueItems({ entries, occurrences, today, hidden, known, dayOf }: {
  entries: CalendarEntry[]; occurrences: CalendarEntry[]; today: string; hidden: string[]; known: Set<string>;
  dayOf?: (entry: CalendarEntry) => string;
}): OverdueItem[] {
  const due = dayOf ?? ((entry: CalendarEntry) => entry.due_at.slice(0, 10));
  const items: OverdueItem[] = [];
  for (const entry of entries) {
    if (entry.kind !== "todo" || entry.status !== "open" || entry.recurrence || isHiddenEntry(hidden, known, entry.category)) continue;
    const day = due(entry);
    if (day && day < today) items.push({ entry, overdueDays: dayDiff(day, today), day });
  }
  for (const entry of occurrences) {
    if (entry.kind !== "todo" || !entry.occurrence_id || entry.status !== "open" || isHiddenEntry(hidden, known, entry.category)) continue;
    const day = entry.occurrence_date || due(entry);
    if (day && day < today) items.push({ entry, overdueDays: dayDiff(day, today), day });
  }
  return items.sort((a, b) => b.overdueDays - a.overdueDays || a.entry.title.localeCompare(b.entry.title));
}

/** 从行动卡「关联日程」或收件箱打开重复待办：最近一次未完成发生（今天及之前取最近，没有就取之后最早）。 */
export function pickOccurrence(occurrences: CalendarEntry[], seriesId: string, today: string): CalendarEntry | undefined {
  const open = occurrences.filter(item => item.id === seriesId && item.occurrence_date && item.status === "open");
  const past = open.filter(item => (item.occurrence_date as string) <= today)
    .sort((a, b) => (b.occurrence_date as string).localeCompare(a.occurrence_date as string));
  if (past.length) return past[0];
  return open.sort((a, b) => (a.occurrence_date as string).localeCompare(b.occurrence_date as string))[0];
}

export function locateRange(today: string): { start: string; end: string } {
  return { start: shiftDate(today, -LOCATE_WINDOW_DAYS), end: shiftDate(today, LOCATE_WINDOW_DAYS) };
}

export function splitDateTime(value: string): { date: string; time: string } {
  return { date: value.slice(0, 10), time: /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(value) ? value.slice(11, 16) : "" };
}

export function joinDateTime(date: string, time: string): string {
  return date && time ? `${date}T${time}` : date;
}

export function addMinutesLocal(value: string, minutes: number): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(value.slice(0, 16));
  if (!m) return "";
  const dt = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5]) + minutes));
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${dt.getUTCFullYear()}-${pad(dt.getUTCMonth() + 1)}-${pad(dt.getUTCDate())}T${pad(dt.getUTCHours())}:${pad(dt.getUTCMinutes())}`;
}

/** 周一为 0。 */
export function weekdayIndex(day: string): number {
  return (new Date(day + "T00:00:00Z").getUTCDay() + 6) % 7;
}
