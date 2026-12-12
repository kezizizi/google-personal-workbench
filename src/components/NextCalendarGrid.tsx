import { createContext, useContext, useId, useEffect, useRef, useState, type CSSProperties, type HTMLAttributes, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import { Check, Circle } from "lucide-react";
import {
  DAY_MINUTES, calendarWeek, dragRange, dragSpan, isRepeating, localStamp, minuteOfDay, monthWeeks, timedLayout,
  type CalendarEntry, type DragMode,
} from "@/lib/calendarWeek";
import { entryColor } from "@/lib/nextCalendar";
import { cn } from "@/lib/utils";

const HOURS = Array.from({ length: 24 }, (_, hour) => String(hour).padStart(2, "0") + ":00");
const WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const DRAG_THRESHOLD = 4;
const MONTH_LIMIT = 3;
const percentOfDay = (minute: number) => `${minute / DAY_MINUTES * 100}%`;
const weekdayOf = (day: string) => (new Date(day + "T00:00:00Z").getUTCDay() + 6) % 7;

export type DayColumn = { day: string; allDay: CalendarEntry[]; timed: Parameters<typeof timedLayout>[0] };
type Colors = Map<string, string>;

/** 待办圆圈点击完成/取消完成；由日历页提供，没提供时圆圈只是图标。 */
export const TodoToggleContext = createContext<((entry: CalendarEntry) => void) | undefined>(undefined);

/**
 * 日程条目：活动是分类浅底 + 左色条；待办是胶囊 + 勾选圆圈。可访问名称就是可见文字（时间 + 标题），待办另带读屏提示。
 * 待办的圆圈是独立按钮（不嵌套在打开按钮里，叠在胶囊左侧）：点圆圈只切换完成，点其余区域打开编辑弹窗。
 */
export function NextEntry({ entry, colors, open, time, extra, className, style, ...rest }: {
  entry: CalendarEntry; colors: Colors; open: (entry: CalendarEntry) => void; time?: string; extra?: ReactNode;
  className?: string; style?: CSSProperties;
} & Omit<HTMLAttributes<HTMLButtonElement>, "onClick">) {
  const toggle = useContext(TodoToggleContext);
  const titleId = useId();
  const done = entry.status === "done";
  const todo = entry.kind === "todo";
  const Icon = done ? Check : Circle;
  const color = entryColor(colors, entry.category);
  const wrapped = todo && !!toggle;
  // 带圆圈的待办有包裹层：定位（top/height/left/width）、is-timed 布局与拖拽事件挂在包裹层，按钮填满它。
  const layout = cn(time && "is-timed", className);
  const main = <button type="button" onClick={() => open(entry)} {...(wrapped ? {} : rest)}
    title={time ? `${time} ${entry.title}` : entry.title}
    className={cn("ncal-entry", todo ? "is-todo" : "is-event", done && "is-done", wrapped ? time && "is-timed" : layout)}
    style={{ "--ncal-c": color, ...(wrapped ? {} : style) } as CSSProperties}>
    {todo && <Icon aria-hidden="true" className="ncal-entry-icon" strokeWidth={done ? 3 : 2} />}
    <span id={titleId} className="ncal-entry-title">{entry.title}</span>
    {time && <span className="ncal-entry-time">{time}</span>}
    {todo && <span className="sr-only">{done ? "（待办，已完成）" : "（待办）"}</span>}
    {extra}
  </button>;
  if (!wrapped) return main;
  return <span {...(rest as HTMLAttributes<HTMLSpanElement>)} className={cn("ncal-todo-wrap", layout)}
    style={{ "--ncal-c": color, ...style } as CSSProperties}>
    {main}
    <button type="button" className="ncal-entry-check" aria-pressed={done}
      aria-label="完成" aria-describedby={titleId}
      onPointerDown={event => event.stopPropagation()}
      onClick={event => { event.stopPropagation(); toggle(entry); }} />
  </span>;
}

type Preview = { mode: DragMode; day: string; start: number; end: number; entry?: CalendarEntry };

export function NextTimeGrid({ columns, today, now, lunar, zone, colors, label, scroller, timeline, todayHeader, open, create, change, notify }: {
  columns: DayColumn[]; today: string; now: string; lunar?: Record<string, string>; zone?: string; colors: Colors; label: string;
  scroller: React.RefObject<HTMLDivElement | null>; timeline: React.RefObject<HTMLDivElement | null>;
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

  // 拖拽几何与旧版一致（15 分钟吸附、4px 阈值、触屏不拖拽新建、重复日程提示去编辑）。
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

  return <div ref={scroller} role="region" aria-label={label} tabIndex={0} className="ncal-scroll">
    <div className="ncal-grid ncal-head" style={style}>
      <span className="ncal-axis ncal-axis-label">全天</span>
      {columns.map(column => {
        const weekday = weekdayOf(column.day);
        return <div key={column.day} ref={column.day === today ? todayHeader : undefined}
          className={cn("ncal-day-head", weekday >= 5 && "is-weekend", column.day === today && "is-today")}>
          <div className="ncal-day-title">
            <div className="ncal-day-line">
              <span>{WEEKDAYS[weekday]}</span>
              <time dateTime={column.day} className="ncal-day-num" aria-current={column.day === today ? "date" : undefined}>{Number(column.day.slice(8))}</time>
            </div>
            <span className="ncal-lunar" data-lunar-date={lunar?.[column.day] ? column.day : undefined}>{lunar?.[column.day] || " "}</span>
          </div>
          <div className="ncal-allday" data-all-day-list="" data-feature="CAL-03.01 CAL-06.01">
            {column.allDay.map(entry => <NextEntry key={entry.occurrence_id || entry.id} entry={entry} colors={colors} open={open} />)}
          </div>
        </div>;
      })}
    </div>
    <div className="ncal-grid" ref={timeline} style={style}>
      <div className="ncal-axis">
        {HOURS.map(hour => <div className="ncal-hour" key={hour}>{hour}</div>)}
      </div>
      {columns.map(({ day, timed }) => {
        const weekday = weekdayOf(day);
        return <div key={day} data-day-column={day} data-feature="CAL-03.02 CAL-06.01" onPointerDown={event => begin(event, "create", day)}
          className={cn("ncal-day-col", weekday >= 5 && "is-weekend", day === today && "is-today")}>
          {HOURS.map(hour => <div aria-hidden="true" key={hour} className="ncal-hour" />)}
          {timedLayout(timed).map(({ entry, top, bottom, label: time, lane, lanes }) => {
            const span = dragSpan(entry, zone);
            const repeating = isRepeating(entry);
            const draggable = !!span && day === span.day;
            const dragging = preview?.entry?.id === entry.id;
            return <NextEntry key={entry.occurrence_id || entry.id} entry={entry} colors={colors} open={openUnlessDragged} time={time}
              data-feature="CAL-03.01 CAL-03.03 CAL-06.01"
              data-draggable={draggable ? "true" : undefined}
              onPointerDown={event => { if (draggable || repeating) begin(event, "move", day, entry); else event.stopPropagation(); }}
              className={cn(draggable && "is-draggable", dragging && "is-dragging")}
              style={{ top: percentOfDay(top), height: percentOfDay(bottom - top), left: `${lane / lanes * 100}%`, width: `${100 / lanes}%` }}
              extra={draggable && !repeating ? <span aria-hidden="true" data-resize-handle="" data-feature="CAL-03.03" className="ncal-resize"
                onPointerDown={event => begin(event, "resize", day, entry)} /> : undefined} />;
          })}
          {preview?.day === day && <div aria-hidden="true" data-drag-preview={preview.mode} className="ncal-preview"
            style={{ top: percentOfDay(preview.start), height: percentOfDay(preview.end - preview.start) }}>
            {preview.entry && <span>{preview.entry.title} </span>}
            {localStamp(day, preview.start).slice(11)}–{localStamp(day, preview.end).slice(11)}
          </div>}
          {day === today && <div role="img" aria-label={`当前时间 ${now.slice(11)}`} className="ncal-now" style={{ top: percentOfDay(minuteOfDay(now)) }} />}
        </div>;
      })}
    </div>
  </div>;
}

export function NextMonthGrid({ anchor, today, entries, lunar, zone, colors, open, openDay }: {
  anchor: string; today: string; entries: CalendarEntry[]; lunar?: Record<string, string>; zone?: string; colors: Colors;
  open: (entry: CalendarEntry) => void; openDay: (day: string) => void;
}) {
  const weeks = monthWeeks(anchor);
  const { week } = calendarWeek(entries, weeks.flat(), zone);
  const cells = new Map(week.map(column => [column.day, column]));
  return <div role="region" aria-label="每月日程网格" data-feature="CAL-04.01" tabIndex={0} className="ncal-scroll">
    <div className="ncal-month-head">{WEEKDAYS.map(name => <span key={name}>{name}</span>)}</div>
    {weeks.map(days => <div key={days[0]} className="ncal-month-row">
      {days.map(day => {
        const cell = cells.get(day);
        const items = [...(cell?.allDay ?? []), ...(cell?.timed.sort((a, b) => a.top - b.top).map(item => item.entry) ?? [])];
        const inMonth = day.slice(0, 7) === anchor.slice(0, 7);
        return <div key={day} data-day-cell={day}
          className={cn("ncal-month-cell", !inMonth && "is-outside", inMonth && weekdayOf(day) >= 5 && "is-weekend", day === today && "is-today")}>
          <button type="button" className="ncal-month-day" aria-label={`查看${Number(day.slice(5, 7))}月${Number(day.slice(8))}日`} onClick={() => openDay(day)}>
            <time dateTime={day} className="ncal-day-num" aria-current={day === today ? "date" : undefined}>{Number(day.slice(8))}</time>
          </button>
          {lunar?.[day] && <span className="ncal-lunar" data-lunar-date={day}>{lunar[day]}</span>}
          {items.slice(0, MONTH_LIMIT).map(entry => <NextEntry key={entry.occurrence_id || entry.id} entry={entry} colors={colors} open={open} />)}
          {items.length > MONTH_LIMIT && <button type="button" className="ncal-month-more" onClick={() => openDay(day)}>还有 {items.length - MONTH_LIMIT} 项</button>}
        </div>;
      })}
    </div>)}
  </div>;
}
