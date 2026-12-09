import type { ReactNode } from "react";
import type { Project } from "@/lib/model";
import { calendarWeek, monthWeeks, type CalendarEntry } from "@/lib/calendarWeek";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui";
import { EntryButton } from "./CalendarTimeGrid";

const WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const MONTH_LIMIT = 3;

export function CalendarMonth({ anchor, today, entries, lunar, zone, tints, open, openDay, deadlines, deadlineButton }: {
  deadlines: (day: string) => Project[];
  deadlineButton: (card: Project) => ReactNode;
  anchor: string;
  today: string;
  entries: CalendarEntry[];
  lunar?: Record<string, string>;
  zone?: string;
  tints: Map<string, string>;
  open: (entry: CalendarEntry) => void;
  openDay: (day: string) => void;
}) {
  const weeks = monthWeeks(anchor);
  const { week } = calendarWeek(entries, weeks.flat(), zone);
  const cells = new Map(week.map(column => [column.day, column]));
  return <div role="region" aria-label="每月日程网格" tabIndex={0}
    className="min-w-0 overflow-auto rounded-lg border border-hairline bg-card focus-visible:ring-2 focus-visible:ring-ring">
    <div className="grid grid-cols-7 border-b border-hairline text-center text-xs text-ink-muted">
      {WEEKDAYS.map(name => <span key={name} className="py-2">{name}</span>)}
    </div>
    {weeks.map(days => <div key={days[0]} className="grid grid-cols-7">
      {days.map(day => {
        const cell = cells.get(day);
        const items = [...(cell?.allDay ?? []), ...(cell?.timed.sort((a, b) => a.top - b.top).map(item => item.entry) ?? [])];
        const cards = deadlines(day);
        const inMonth = day.slice(0, 7) === anchor.slice(0, 7);
        return <div key={day} data-day-cell={day}
          className={cn("calendar-month-cell grid min-w-0 content-start gap-0.5 border-l border-t border-hairline p-1",
            !inMonth && "bg-canvas text-ink-muted", day === today && "bg-primary-soft/50")}>
          <button type="button" aria-label={`查看${Number(day.slice(5, 7))}月${Number(day.slice(8))}日`} onClick={() => openDay(day)}
            className="justify-self-start rounded-full focus-visible:ring-2 focus-visible:ring-ring">
            <time dateTime={day} aria-current={day === today ? "date" : undefined}
              className={cn("grid size-7 place-items-center rounded-full text-sm font-semibold tabular-nums",
                day === today && "bg-primary text-primary-foreground")}>{Number(day.slice(8))}</time>
          </button>
          {lunar?.[day] && <span data-lunar-date={day}
            className="min-w-0 max-w-full truncate px-1 text-xs text-ink-muted">{lunar[day]}</span>}
          {cards.slice(0, MONTH_LIMIT).map(deadlineButton)}
          {items.slice(0, MONTH_LIMIT - Math.min(cards.length, MONTH_LIMIT)).map(entry => <EntryButton key={entry.occurrence_id || entry.id} entry={entry} tint={tints.get(entry.category)} open={open} />)}
          {items.length + cards.length > MONTH_LIMIT && <Button variant="ghost" size="sm" className="justify-start px-1 text-ink-muted"
            onClick={() => openDay(day)}>还有 {items.length + cards.length - MONTH_LIMIT} 项</Button>}
        </div>;
      })}
    </div>)}
  </div>;
}
