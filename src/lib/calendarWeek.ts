import { scheduleDateTime } from "./model";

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
