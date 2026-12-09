import { useEffect, useRef, useState, type CSSProperties, type PointerEvent as ReactPointerEvent } from "react";
import { Check, Circle } from "lucide-react";
import type { Project } from "@/lib/model";
import { Button } from "@/components/ui";
import {
  ALL_DAY_LIMIT, DAY_MINUTES, dragRange, dragSpan, isRepeating, localStamp, minuteOfDay, timedLayout,
  type CalendarEntry, type DragMode,
} from "@/lib/calendarWeek";
import { cn } from "@/lib/utils";

const HOURS = Array.from({ length: 24 }, (_, hour) => String(hour).padStart(2, "0") + ":00");
const WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const DRAG_THRESHOLD = 4;
const percentOfDay = (minute: number) => `${minute / DAY_MINUTES * 100}%`;

export type DayColumn = { day: string; allDay: CalendarEntry[]; timed: Parameters<typeof timedLayout>[0] };

export function CalendarDot({ tint }: { tint?: string }) {
  return <span aria-hidden="true" className="size-2 shrink-0 rounded-full bg-current category-ink"
    style={tint ? { "--card-tint-rgb": tint } as CSSProperties : undefined} />;
}

export function EntryButton({ entry, tint, open, time, style, className, children, ...rest }: {
  entry: CalendarEntry; tint?: string; open: (entry: CalendarEntry) => void; time?: string; style?: CSSProperties; className?: string;
} & Omit<React.HTMLAttributes<HTMLButtonElement>, "onClick">) {
  const done = entry.status === "done";
  const TodoIcon = done ? Check : Circle;
  return <Button variant="ghost" size="sm" onClick={() => open(entry)} style={style} {...rest}
    title={time ? `${time} ${entry.title}` : entry.title} aria-label={entry.title}
    className={cn("flex min-h-0 min-w-0 justify-start gap-1 overflow-hidden px-1 text-left",
      time && "absolute flex-col items-start gap-0 border border-hairline bg-card py-0.5 hover:border-strong",
      done && "text-ink-muted", className)}>
    <span className="flex w-full min-w-0 items-center gap-1">
      {entry.kind === "todo" && <TodoIcon aria-hidden="true" className="size-3 shrink-0" />}
      <CalendarDot tint={tint} />
      <span className={cn("truncate", done && "line-through")}>{entry.title}</span>
    </span>
    {time && <span className="tabular-nums text-ink-muted">{time}</span>}
    {children}
  </Button>;
}

type Preview = { mode: DragMode; day: string; start: number; end: number; entry?: CalendarEntry };

function AllDayCell({ column, tints, open, cards, cardButton }: {
  column: DayColumn; tints: Map<string, string>; open: (entry: CalendarEntry) => void;
  cards: Project[]; cardButton: (card: Project) => React.ReactNode;
}) {
  const [expanded, setExpanded] = useState(false);
  const items = column.allDay;
  const total = items.length + cards.length;
  const pending = items.filter(entry => entry.status !== "done").length;
  const collapsed = total > ALL_DAY_LIMIT && !expanded;
  return <div className="grid max-h-28 min-h-9 content-start gap-0.5 overflow-auto p-1">
    {collapsed
      ? <Button variant="ghost" size="sm" className="justify-start px-1" aria-expanded="false" onClick={() => setExpanded(true)}>
        {pending + cards.length ? `${pending + cards.length} 项待处理任务` : `${items.length} 项已完成`}
      </Button>
      : <>
        {items.map(entry => <EntryButton key={entry.occurrence_id || entry.id} entry={entry} tint={tints.get(entry.category)} open={open} />)}
        {cards.map(cardButton)}
        {expanded && <Button variant="ghost" size="sm" className="justify-start px-1 text-ink-muted" aria-expanded="true" onClick={() => setExpanded(false)}>收起</Button>}
      </>}
  </div>;
}

export function CalendarTimeGrid({ columns, today, now, lunar, zone, tints, label, scroller, timeline, todayHeader, open, create, change, notify, deadlines, deadlineButton }: {
  deadlines: (day: string) => Project[];
  deadlineButton: (card: Project) => React.ReactNode;
  columns: DayColumn[];
  today: string;
  now: string;
  lunar?: Record<string, string>;
  zone?: string;
  tints: Map<string, string>;
  label: string;
  scroller: React.RefObject<HTMLDivElement | null>;
  timeline: React.RefObject<HTMLDivElement | null>;
  todayHeader: React.RefObject<HTMLDivElement | null>;
  open: (entry: CalendarEntry) => void;
  create: (start: string, end: string) => void;
  change: (entry: CalendarEntry, start: string, end: string) => void;
  notify: (message: string) => void;
}) {
  const [preview, setPreview] = useState<Preview>();
  const suppress = useRef(false);
  const cleanup = useRef<(() => void) | undefined>(undefined);
  useEffect(() => () => cleanup.current?.(), []);

  function begin(event: ReactPointerEvent, mode: DragMode, day: string, entry?: CalendarEntry) {
    if (event.button !== 0 || !timeline.current) return;
    if (mode === "create" && event.pointerType === "touch") return;
    const bounds = [...timeline.current.querySelectorAll<HTMLElement>("[data-day-column]")]
      .map(element => ({ day: element.dataset.dayColumn || "", rect: element.getBoundingClientRect() }));
    if (!bounds.length) return;
    const minuteAt = (y: number) => (y - bounds[0].rect.top) / bounds[0].rect.height * DAY_MINUTES;
    const dayAt = (x: number) => (bounds.find(({ rect }) => x >= rect.left && x < rect.right)
      ?? bounds.reduce((best, item) => Math.abs(item.rect.left - x) < Math.abs(best.rect.left - x) ? item : best)).day;
    const span = entry ? dragSpan(entry, zone) : undefined;
    const repeating = !!entry && isRepeating(entry);
    if (mode !== "create" && (!entry || (!span && !repeating))) return;
    const origin = span ?? { start: 0, end: 0 };
    const anchor = minuteAt(event.clientY);
    const downX = event.clientX;
    const downY = event.clientY;
    let moved = false;
    let last: Preview | undefined;
    const rangeFor = (x: number, y: number): Preview => {
      const pointerDay = mode === "move" ? dayAt(x) : day;
      return { mode, day: mode === "create" || mode === "move" ? pointerDay : day, entry,
        ...dragRange(mode, origin, anchor, minuteAt(y)) };
    };
    const move = (next: PointerEvent) => {
      if (!moved && Math.hypot(next.clientX - downX, next.clientY - downY) < DRAG_THRESHOLD) return;
      moved = true;
      if (repeating) return;
      last = rangeFor(next.clientX, next.clientY);
      setPreview(last);
    };
    const finish = (commit: boolean) => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", cancel);
      cleanup.current = undefined;
      setPreview(undefined);
      if (moved && mode !== "create") {
        suppress.current = true;
        window.setTimeout(() => { suppress.current = false; }, 0);
      }
      if (!moved) return;
      if (repeating) { notify("重复日程暂不支持拖动，请在编辑中修改。"); return; }
      if (!commit || !last) return;
      const { start, end } = last;
      if (mode === "create") {
        if (end > start) create(localStamp(last.day, start), localStamp(last.day, end));
      } else if (entry && span && (last.day !== span.day || start !== span.start || end !== span.end)) {
        change(entry, localStamp(last.day, start), span.hasEnd || mode === "resize" ? localStamp(last.day, end) : "");
      }
    };
    const up = () => finish(true);
    const cancel = () => finish(false);
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", cancel);
    cleanup.current = () => finish(false);
    if (mode !== "create") event.stopPropagation();
  }

  const openUnlessDragged = (entry: CalendarEntry) => { if (!suppress.current) open(entry); };
  const style = { "--calendar-columns": columns.length } as CSSProperties;

  return <div ref={scroller} role="region" aria-label={label} tabIndex={0}
    className="max-h-scroll min-w-0 overflow-auto rounded-lg border border-hairline bg-card focus-visible:ring-2 focus-visible:ring-ring">
    <div className="calendar-grid sticky top-0 z-20 grid border-b border-hairline bg-card" style={style}>
      <span className="sticky left-0 z-10 flex items-end justify-end bg-card px-2 pb-2 text-xs text-ink-muted">全天</span>
      {columns.map(column => {
        const weekday = (new Date(column.day + "T00:00:00Z").getUTCDay() + 6) % 7;
        return <div key={column.day} ref={column.day === today ? todayHeader : undefined}
          className={cn("min-w-0 border-l border-hairline", column.day === today && "bg-primary-soft/50")}>
          <div className="flex flex-col items-center justify-center gap-0.5 border-b border-hairline px-1 py-1 text-xs">
            <div className="flex items-center justify-center gap-1.5">
              <span className="text-ink-muted">{WEEKDAYS[weekday]}</span>
              <time dateTime={column.day} aria-current={column.day === today ? "date" : undefined}
                className={cn("grid size-7 place-items-center rounded-full text-sm font-semibold tabular-nums",
                  column.day === today && "bg-primary text-primary-foreground")}>{Number(column.day.slice(8))}</time>
            </div>
            <span data-lunar-date={lunar?.[column.day] ? column.day : undefined}
              className="max-w-full truncate text-xs leading-none text-ink-muted">{lunar?.[column.day] || "\u00A0"}</span>
          </div>
          <AllDayCell column={column} tints={tints} open={open} cards={deadlines(column.day)} cardButton={deadlineButton} />
        </div>;
      })}
    </div>
    <div className="calendar-grid grid" ref={timeline} style={style}>
      <div className="sticky left-0 z-10 bg-card text-right text-xs tabular-nums text-ink-muted">
        {HOURS.map(hour => <div className="calendar-hour border-b border-hairline px-2" key={hour}>{hour}</div>)}
      </div>
      {columns.map(({ day, timed }) => <div key={day} data-day-column={day} onPointerDown={event => begin(event, "create", day)}
        className={cn("relative min-w-0 select-none border-l border-hairline", day === today && "bg-primary-soft/50")}>
        {HOURS.map(hour => <div aria-hidden="true" key={hour} className="calendar-hour border-b border-hairline" />)}
        {timedLayout(timed).map(({ entry, top, bottom, label: time, lane, lanes }) => {
          const span = dragSpan(entry, zone);
          const repeating = isRepeating(entry);
          const draggable = !!span && day === span.day;
          const dragging = preview?.entry?.id === entry.id;
          return <EntryButton key={entry.occurrence_id || entry.id} entry={entry} tint={tints.get(entry.category)} open={openUnlessDragged} time={time}
            data-draggable={draggable ? "true" : undefined}
            onPointerDown={event => { if (draggable || repeating) begin(event, "move", day, entry); else event.stopPropagation(); }}
            className={cn("touch-none", draggable && "cursor-grab", dragging && "opacity-40")}
            style={{ top: percentOfDay(top), height: percentOfDay(bottom - top), left: `${lane / lanes * 100}%`, width: `${100 / lanes}%` }}>
            {draggable && !repeating && <span aria-hidden="true" data-resize-handle
              onPointerDown={event => begin(event, "resize", day, entry)}
              className="absolute inset-x-0 bottom-0 h-2 cursor-ns-resize" />}
          </EntryButton>;
        })}
        {preview?.day === day && <div aria-hidden="true" data-drag-preview={preview.mode}
          className="pointer-events-none absolute inset-x-1 z-10 overflow-hidden rounded-md border border-primary bg-primary-soft px-1 py-0.5 text-xs tabular-nums"
          style={{ top: percentOfDay(preview.start), height: percentOfDay(preview.end - preview.start) }}>
          {preview.entry && <span className="block truncate">{preview.entry.title}</span>}
          {localStamp(day, preview.start).slice(11)}–{localStamp(day, preview.end).slice(11)}
        </div>}
        {day === today && <div role="img" aria-label={`当前时间 ${now.slice(11)}`}
          className="calendar-now pointer-events-none absolute inset-x-0 z-10"
          style={{ top: percentOfDay(minuteOfDay(now)) }} />}
      </div>)}
    </div>
  </div>;
}
