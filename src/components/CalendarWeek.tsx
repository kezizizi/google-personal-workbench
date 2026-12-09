import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { Check, ChevronLeft, ChevronRight, Circle } from "lucide-react";
import { Button, Checkbox } from "@/components/ui";
import { api } from "@/lib/api";
import { deadlineCardsForDay } from "@/lib/calendarCardLinks";
import { calendarWeek, DAY_MINUTES, minuteOfDay, shiftDate, timedLayout, weekStart, type CalendarEntry } from "@/lib/calendarWeek";
import { categoryTintToken } from "@/lib/icons";
import { scheduleDateTime, type Category, type Project } from "@/lib/model";
import { cn } from "@/lib/utils";
import { DeadlineCardButton } from "./CalendarCardLinks";
import { CalendarEntryDialog } from "./CalendarEntryDialog";
import { Notice } from "./shared";

const HOURS = Array.from({ length: 24 }, (_, hour) => String(hour).padStart(2, "0") + ":00");
const WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const percentOfDay = (minute: number) => `${minute / DAY_MINUTES * 100}%`;

function CalendarDot({ tint }: { tint?: string }) {
  return <span aria-hidden="true" className="size-2 shrink-0 rounded-full bg-current category-ink"
    style={tint ? { "--card-tint-rgb": tint } as CSSProperties : undefined} />;
}

function EntryButton({ entry, tint, open, time, style }: {
  entry: CalendarEntry; tint?: string; open: (entry: CalendarEntry) => void; time?: string; style?: CSSProperties;
}) {
  const done = entry.status === "done";
  const TodoIcon = done ? Check : Circle;
  return <Button variant="ghost" size="sm" onClick={() => open(entry)} style={style}
    title={time ? `${time} ${entry.title}` : entry.title} aria-label={entry.title}
    className={cn("flex min-h-0 min-w-0 justify-start gap-1 overflow-hidden px-1 text-left",
      time && "absolute flex-col items-start gap-0 border border-hairline bg-card py-0.5 hover:border-strong",
      done && "text-ink-muted")}>
    <span className="flex w-full min-w-0 items-center gap-1">
      {entry.kind === "todo" && <TodoIcon aria-hidden="true" className="size-3 shrink-0" />}
      <CalendarDot tint={tint} />
      <span className={cn("truncate", done && "line-through")}>{entry.title}</span>
    </span>
    {time && <span className="tabular-nums text-ink-muted">{time}</span>}
  </Button>;
}

export function CalendarWeek({ categories, cards, zone, revision, creating, closeCreate, locate, clearLocation, openCard }: {
  categories: Category[];
  cards?: Project[];
  zone?: string;
  revision: number;
  creating: boolean;
  closeCreate: () => void;
  locate: string;
  clearLocation: () => void;
  openCard?: (id: string) => void;
}) {
  const [clock, setClock] = useState(() => new Date());
  const now = scheduleDateTime(clock.toISOString(), zone);
  const today = now.slice(0, 10);
  const [selected, setSelected] = useState("");
  const monday = selected || weekStart(today);
  const days = WEEKDAYS.map((_, index) => shiftDate(monday, index));
  const [entries, setEntries] = useState<CalendarEntry[]>();
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const [editing, setEditing] = useState<CalendarEntry>();
  const [occurrence, setOccurrence] = useState<CalendarEntry>();
  const editRequest = useRef<AbortController | undefined>(undefined);
  const [hidden, setHidden] = useState<string[]>(() => {
    try {
      const stored: unknown = JSON.parse(localStorage.getItem("workbench.calendar.hidden") || "[]");
      return Array.isArray(stored) ? stored.filter((id): id is string => typeof id === "string") : [];
    } catch { return []; }
  });
  const timeline = useRef<HTMLDivElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const todayHeader = useRef<HTMLDivElement>(null);
  const tints = new Map(categories.map(({ id, color }, index) => [id, categoryTintToken(color, index)]));
  const active = (entries || []).filter(entry => entry.status !== "archived");
  const weekEntries = active.filter(entry => !hidden.includes(tints.has(entry.category) ? entry.category : ""));
  const { week, undated } = calendarWeek(weekEntries, days, zone);
  const calendars = [{ id: "", name: "未分类" }, ...categories];
  const dateLabel = (day: string, withYear = true) =>
    `${withYear ? day.slice(0, 4) + "年" : ""}${Number(day.slice(5, 7))}月${Number(day.slice(8))}日`;

  useEffect(() => {
    const timer = window.setInterval(() => setClock(new Date()), 15_000);
    return () => window.clearInterval(timer);
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    api.calendarOccurrences(monday, shiftDate(monday, 7), controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setEntries(result.items);
      setError("");
    }).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : String(reason));
    });
    return () => controller.abort();
  }, [monday, zone, revision, reload]);
  useEffect(() => {
    try { localStorage.setItem("workbench.calendar.hidden", JSON.stringify(hidden)); } catch { /* Storage can be disabled. */ }
  }, [hidden]);
  const openSeries = useCallback(async (id: string, instance?: CalendarEntry) => {
    editRequest.current?.abort();
    const controller = new AbortController();
    editRequest.current = controller;
    try {
      const { item } = await api.calendarEntry(id, controller.signal);
      if (controller.signal.aborted) return;
      if (!instance) {
        const date = scheduleDateTime(item.kind === "event" ? item.start_at : item.due_at, zone).slice(0, 10);
        if (date) setSelected(weekStart(date));
      }
      setOccurrence(instance);
      setEditing(item);
      setError("");
    } catch (reason) {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : String(reason));
    }
  }, [zone]);
  useEffect(() => {
    if (!locate) return;
    void openSeries(locate);
    clearLocation();
  }, [locate, openSeries, clearLocation]);
  useEffect(() => () => editRequest.current?.abort(), []);

  function openEntry(entry: CalendarEntry) {
    if (entry.occurrence_id) {
      void openSeries(entry.id, entry);
      return;
    }
    editRequest.current?.abort();
    setOccurrence(undefined);
    setEditing(entry);
  }
  const positionWeek = useCallback(() => {
    const grid = scroller.current;
    if (!timeline.current || !grid) return;
    const hour = minuteOfDay(scheduleDateTime(new Date().toISOString(), zone)) / 60;
    const startHour = monday === weekStart(today) ? Math.min(17, Math.max(0, Math.floor(hour) - 2)) : 8;
    grid.scrollTop = timeline.current.offsetHeight * startHour / 24;
    const column = todayHeader.current;
    grid.scrollLeft = column ? column.offsetLeft - (grid.clientWidth - column.offsetWidth) / 2 : 0;
  }, [monday, today, zone]);
  useLayoutEffect(positionWeek, [positionWeek]);

  function close() {
    setOccurrence(undefined);
    setEditing(undefined);
    closeCreate();
  }

  return <section className="grid min-w-0 gap-3" aria-label="日历周视图">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="section-title tabular-nums">{dateLabel(monday)}至{dateLabel(days[6], days[6].slice(0, 4) !== monday.slice(0, 4))}</h2>
      <div className="flex items-center gap-1">
        <Button variant="secondary" size="sm" onClick={() => { setSelected(""); if (todayHeader.current) positionWeek(); }}>今天</Button>
        <Button variant="ghost" size="icon" aria-label="上一周" onClick={() => setSelected(shiftDate(monday, -7))}><ChevronLeft aria-hidden="true" className="size-4" /></Button>
        <Button variant="ghost" size="icon" aria-label="下一周" onClick={() => setSelected(shiftDate(monday, 7))}><ChevronRight aria-hidden="true" className="size-4" /></Button>
      </div>
    </div>
    <div role="group" aria-label="日历分类" className="flex flex-wrap gap-x-4 gap-y-2 text-sm text-ink-secondary">
      {calendars.map(category => <div key={category.id} className="flex items-center gap-1.5">
        <CalendarDot tint={tints.get(category.id)} />
        <Checkbox label={category.name} checked={!hidden.includes(category.id)}
          onChange={checked => setHidden(current => checked ? current.filter(id => id !== category.id) : [...current, category.id])} />
      </div>)}
    </div>
    {error && <div className="flex flex-wrap items-center gap-2"><Notice error>{error}</Notice>
      <Button variant="secondary" size="sm" onClick={() => setReload(value => value + 1)}>重试</Button>
    </div>}
    {!entries && !error && <Notice>正在读取日程…</Notice>}
    <div ref={scroller} role="region" aria-label="每周日程网格" tabIndex={0}
      className="max-h-scroll min-w-0 overflow-auto rounded-lg border border-hairline bg-card focus-visible:ring-2 focus-visible:ring-ring">
      <div className="calendar-grid sticky top-0 z-20 grid border-b border-hairline bg-card">
        <span className="sticky left-0 z-10 flex items-end justify-end bg-card px-2 pb-2 text-xs text-ink-muted">全天</span>
        {week.map(({ day, allDay }, index) => <div key={day} ref={day === today ? todayHeader : undefined}
          className={cn("min-w-0 border-l border-hairline", day === today && "bg-primary-soft/50")}>
          <div className="flex items-center justify-center gap-1.5 border-b border-hairline px-1 py-2 text-xs">
            <span className="text-ink-muted">{WEEKDAYS[index]}</span>
            <time dateTime={day} aria-current={day === today ? "date" : undefined}
              className={cn("grid size-7 place-items-center rounded-full text-sm font-semibold tabular-nums",
                day === today && "bg-primary text-primary-foreground")}>{Number(day.slice(8))}</time>
          </div>
          <div className="grid max-h-28 min-h-9 content-start gap-0.5 overflow-auto p-1">
            {allDay.map(entry => <EntryButton key={entry.occurrence_id || entry.id} entry={entry} tint={tints.get(entry.category)} open={openEntry} />)}
            {deadlineCardsForDay(cards || [], day, hidden, new Set(tints.keys()), zone).map(card => (
              <DeadlineCardButton key={`card:${card.id}`} card={card} tint={tints.get(card.category)} openCard={id => openCard?.(id)} />
            ))}
          </div>
        </div>)}
      </div>
      <div className="calendar-grid grid" ref={timeline}>
        <div className="sticky left-0 z-10 bg-card text-right text-xs tabular-nums text-ink-muted">
          {HOURS.map(hour => <div className="calendar-hour border-b border-hairline px-2" key={hour}>{hour}</div>)}
        </div>
        {week.map(({ day, timed }) => <div key={day} className={cn("relative min-w-0 border-l border-hairline", day === today && "bg-primary-soft/50")}>
          {HOURS.map(hour => <div aria-hidden="true" key={hour} className="calendar-hour border-b border-hairline" />)}
          {timedLayout(timed).map(({ entry, top, bottom, label, lane, lanes }) => <EntryButton
            key={entry.occurrence_id || entry.id} entry={entry} tint={tints.get(entry.category)} open={openEntry} time={label}
            style={{ top: percentOfDay(top), height: percentOfDay(bottom - top), left: `${lane / lanes * 100}%`, width: `${100 / lanes}%` }} />)}
          {day === today && <div role="img" aria-label={`当前时间 ${now.slice(11)}`}
            className="calendar-now pointer-events-none absolute inset-x-0 z-10 border-t"
            style={{ top: percentOfDay(minuteOfDay(now)) }} />}
        </div>)}
      </div>
    </div>
    {!!undated.length && <div className="surface-panel grid gap-1" aria-label="无截止日期的待办">
      <h3 className="text-sm font-semibold">无截止日期的待办</h3>
      {undated.map(entry => <EntryButton key={entry.id} entry={entry} tint={tints.get(entry.category)} open={openEntry} />)}
    </div>}
    {(creating || editing) && <CalendarEntryDialog key={occurrence?.occurrence_id || editing?.id || "new"} entry={editing}
      occurrence={occurrence} day={days.includes(today) ? today : monday}
      categories={categories} cards={cards} zone={zone} openCard={openCard} close={close} changed={() => { setReload(value => value + 1); close(); }} />}
  </section>;
}
