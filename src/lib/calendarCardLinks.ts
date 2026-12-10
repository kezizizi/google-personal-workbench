import type { CalendarEntry } from "./calendarWeek";
import { dateRangeLabel } from "./model";

const RECURRENCE_LABELS: Record<string, string> = {
  daily: "每天",
  weekly: "每周",
  monthly: "每月",
};

export function formatEntrySchedule(entry: CalendarEntry, zone?: string): string {
  const base = entry.kind === "todo"
    ? (entry.due_at ? dateRangeLabel(entry.due_at, undefined, zone) : "无截止日期")
    : dateRangeLabel(entry.start_at, entry.end_at, zone);
  const repeat = entry.recurrence ? RECURRENCE_LABELS[entry.recurrence.frequency] : "";
  return repeat ? `${base} · ${repeat}` : base;
}
