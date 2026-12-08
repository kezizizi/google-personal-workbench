import { dateLabel, scheduleDateTime, type Source } from "./model";

export function calendarParts(start?: string, end?: string, timeZone?: string) {
  const raw = scheduleDateTime(start, timeZone);
  const endRaw = scheduleDateTime(end, timeZone);
  const label = dateLabel(raw);
  const match = /(\d{2})-(\d{2})/.exec(label);
  if (!match) return { month: "", day: "", time: label };
  const startTime = /(\d{2}:\d{2})/.exec(label)?.[1] || "";
  let time = startTime;
  if (endRaw && raw && endRaw.slice(0, 10) === raw.slice(0, 10)) {
    const endTime = endRaw.length >= 16 ? endRaw.slice(11, 16) : "";
    if (endTime && endTime !== startTime) time = startTime ? `${startTime}–${endTime}` : endTime;
  } else if (endRaw) {
    const endLabel = dateLabel(endRaw);
    if (endLabel) time = startTime ? `${startTime} – ${endLabel}` : endLabel;
  }
  return { month: `${Number(match[1])}月`, day: match[2], time };
}

export function isPastSource(source: Source, timeZone?: string) {
  const raw = (source.kind === "event"
    ? source.raw_end || source.end_at || source.raw_start || source.sort_ts || source.due_date || source.date
    : source.due_date || source.sort_ts || source.raw_start || source.date) || "";
  const trimmed = raw.trim();
  if (!trimmed) return false;
  if (trimmed.length === 10) return trimmed < scheduleDateTime(new Date().toISOString(), timeZone).slice(0, 10);
  const target = new Date(trimmed);
  if (Number.isNaN(target.getTime())) return false;
  return target.getTime() < Date.now();
}
