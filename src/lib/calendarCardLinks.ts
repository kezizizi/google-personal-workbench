import type { CalendarEntry } from "./calendarWeek";
import { dateRangeLabel, scheduleDateTime, type Project } from "./model";

const RECURRENCE_LABELS: Record<string, string> = {
  daily: "每天",
  weekly: "每周",
  monthly: "每月",
};

export function deadlineCardsForDay(
  cards: Project[],
  day: string,
  hidden: string[],
  knownCategories: Set<string>,
  zone?: string,
): Project[] {
  return cards.filter(card => {
    if (card.status === "archived" || card.status === "deprecated") return false;
    if (!card.deadline_at) return false;
    const categoryKey = knownCategories.has(card.category) ? card.category : "";
    if (hidden.includes(categoryKey)) return false;
    return scheduleDateTime(card.deadline_at, zone).slice(0, 10) === day;
  });
}

export function formatEntrySchedule(entry: CalendarEntry, zone?: string): string {
  const base = entry.kind === "todo"
    ? (entry.due_at ? dateRangeLabel(entry.due_at, undefined, zone) : "无截止日期")
    : dateRangeLabel(entry.start_at, entry.end_at, zone);
  const repeat = entry.recurrence ? RECURRENCE_LABELS[entry.recurrence.frequency] : "";
  return repeat ? `${base} · ${repeat}` : base;
}
