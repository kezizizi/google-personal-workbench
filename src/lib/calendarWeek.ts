import { scheduleDateTime } from "./model.ts";

export type Recurrence = { until?: string } & (
  | { frequency: "daily" }
  | { frequency: "weekly"; weekdays: number[] }
  | { frequency: "monthly"; month_day: number }
);

export interface CalendarEntry {
  id: string;
  revision: number;
  kind: "event" | "todo";
  title: string;
  category: string;
  start_at: string;
  end_at: string;
  due_at: string;
  all_day: boolean;
  location: string;
  notes: string;
  status: "open" | "done" | "archived";
  card_id?: string;
  card_deleted?: boolean;
  recurrence?: Recurrence | null;
  occurrence_id?: string;
  occurrence_date?: string;
  completed_occurrence_dates?: string[];
}

type CalendarFields = Partial<Pick<CalendarEntry,
  "kind" | "title" | "category" | "start_at" | "end_at" | "due_at" | "location" | "notes" | "status" | "recurrence" | "card_id">>
  & { occurrence_completion?: { date: string; done: boolean } };
type Revision = { id: string; expected_revision: number };
export type CalendarWrite =
  | { op: "create"; fields: CalendarFields }
  | ({ op: "update"; fields: CalendarFields } & Revision)
  | ({ op: "create_card"; fields: CalendarFields } & Revision)
  | ({ op: "delete" } & Revision);

export const DAY_MINUTES = 24 * 60;

// Date-only arithmetic stays independent of the browser zone and DST.
export function shiftDate(day: string, offset: number) {
  const date = new Date(day + "T00:00:00Z");
  date.setUTCDate(date.getUTCDate() + offset);
  return date.toISOString().slice(0, 10);
}

export function weekStart(day: string) {
  const weekday = new Date(day + "T00:00:00Z").getUTCDay();
  return shiftDate(day, -((weekday + 6) % 7));
}

export function minuteOfDay(value: string) {
  return Number(value.slice(11, 13)) * 60 + Number(value.slice(14, 16));
}

type Segment = { entry: CalendarEntry; top: number; bottom: number; label: string };

export function calendarWeek(entries: CalendarEntry[], days: string[], zone?: string) {
  const week = days.map(day => ({ day, allDay: [] as CalendarEntry[], timed: [] as Segment[] }));
  const undated: CalendarEntry[] = [];
  for (const entry of entries) {
    const start = scheduleDateTime(entry.kind === "todo" ? entry.due_at : entry.start_at, zone);
    const end = scheduleDateTime(entry.end_at, zone);
    const firstDay = start.slice(0, 10);
    const lastDay = end.slice(0, 10);
    if (!start) {
      if (entry.kind === "todo") undated.push(entry);
      continue;
    }
    for (const column of week) {
      const { day } = column;
      if (day < firstDay) continue;
      if (entry.kind === "todo" || entry.all_day) {
        if (day === firstDay || (entry.all_day && day < lastDay)) column.allDay.push(entry);
        continue;
      }
      if (day !== firstDay && (!end || day > lastDay)) continue;
      const top = day === firstDay ? minuteOfDay(start) : 0;
      const actualEnd = !end ? top + 30 : day === lastDay ? minuteOfDay(end) : DAY_MINUTES;
      if (day !== firstDay && actualEnd === 0) continue;
      const label = day === firstDay ? start.slice(11) : "00:00";
      column.timed.push({
        entry,
        top: Math.min(top, DAY_MINUTES - 30),
        bottom: Math.min(DAY_MINUTES, Math.max(actualEnd, top + 30)),
        label,
      });
    }
  }
  return { week, undated };
}

export function timedLayout(segments: Segment[]) {
  const sorted = [...segments].sort((a, b) => a.top - b.top || b.bottom - a.bottom);
  const positioned: (Segment & { lane: number; lanes: number })[] = [];
  let ends: number[] = [];
  let groupStart = 0;
  const finishGroup = () => {
    for (let index = groupStart; index < positioned.length; index += 1) {
      positioned[index].lanes = ends.length;
    }
  };
  for (const segment of sorted) {
    if (ends.every(end => end <= segment.top)) {
      finishGroup();
      ends = [];
      groupStart = positioned.length;
    }
    const available = ends.findIndex(end => end <= segment.top);
    const lane = available < 0 ? ends.length : available;
    ends[lane] = segment.bottom;
    positioned.push({ ...segment, lane, lanes: ends.length });
  }
  finishGroup();
  return positioned;
}

export type CalendarView = "day" | "week" | "month";

export const SNAP_MINUTES = 15;
export const ALL_DAY_LIMIT = 3;

export const snapMinute = (minute: number) => Math.round(minute / SNAP_MINUTES) * SNAP_MINUTES;

export function monthStart(day: string) {
  return day.slice(0, 7) + "-01";
}

// Whole-month arithmetic clamps to the target month's length, so Jan 31 plus one month is Feb 28.
export function shiftMonth(day: string, offset: number) {
  const total = Number(day.slice(0, 4)) * 12 + Number(day.slice(5, 7)) - 1 + offset;
  const first = `${Math.floor(total / 12)}-${String(total % 12 + 1).padStart(2, "0")}-01`;
  const last = Number(shiftDate(shiftDate(first, 31).slice(0, 8) + "01", -1).slice(8));
  return first.slice(0, 8) + String(Math.min(Number(day.slice(8)), last)).padStart(2, "0");
}

// Six-row-free month grid: whole weeks from the Monday on or before the 1st to the Sunday on or after the last day.
export function monthWeeks(day: string) {
  const first = monthStart(day);
  const next = shiftDate(shiftDate(first, 31).slice(0, 8) + "01", 0);
  const start = weekStart(first);
  const weeks: string[][] = [];
  for (let cursor = start; cursor < next; cursor = shiftDate(cursor, 7)) {
    weeks.push(Array.from({ length: 7 }, (_, index) => shiftDate(cursor, index)));
  }
  return weeks;
}

// A minute at or past 24:00 rolls over to 00:00 of the next day.
export function localStamp(day: string, minute: number) {
  const date = minute >= DAY_MINUTES ? shiftDate(day, 1) : day;
  const rest = minute >= DAY_MINUTES ? minute - DAY_MINUTES : minute;
  return `${date}T${String(Math.floor(rest / 60)).padStart(2, "0")}:${String(rest % 60).padStart(2, "0")}`;
}

export function isRepeating(entry: CalendarEntry) {
  const loose = entry as unknown as { recurrence?: unknown; occurrence_id?: unknown };
  return !!loose.recurrence || !!loose.occurrence_id;
}

// Only a single-day, timed event can be dragged; the others are edited in the dialog.
export function dragSpan(entry: CalendarEntry, zone?: string) {
  if (entry.kind !== "event" || entry.all_day) return undefined;
  const start = scheduleDateTime(entry.start_at, zone);
  const end = scheduleDateTime(entry.end_at, zone);
  if (!start) return undefined;
  const day = start.slice(0, 10);
  const startMinute = minuteOfDay(start);
  if (!end) return { day, start: startMinute, end: startMinute + 30, hasEnd: false };
  if (end.slice(0, 10) !== day || end <= start) return undefined;
  return { day, start: startMinute, end: minuteOfDay(end), hasEnd: true };
}

export type DragMode = "create" | "move" | "resize";

// Pure geometry for one drag step so it can be tested without a browser.
export function dragRange(mode: DragMode, origin: { start: number; end: number }, anchor: number, pointer: number) {
  if (mode === "create") {
    const a = snapMinute(anchor);
    const b = Math.min(DAY_MINUTES, Math.max(0, snapMinute(pointer)));
    return { start: Math.min(a, b), end: Math.max(a, b) };
  }
  if (mode === "resize") {
    return { start: origin.start, end: Math.min(DAY_MINUTES, Math.max(origin.start + SNAP_MINUTES, snapMinute(pointer))) };
  }
  const length = origin.end - origin.start;
  const start = Math.min(DAY_MINUTES - length, Math.max(0, origin.start + snapMinute(pointer - anchor)));
  return { start, end: start + length };
}
