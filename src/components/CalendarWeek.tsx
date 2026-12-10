import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Trash2 } from "lucide-react";
import { Button, Checkbox } from "@/components/ui";
import { CategoryDeleteDialog } from "./CategoryDeleteDialog";
import { api, ApiError } from "@/lib/api";
import {
  calendarWeek, minuteOfDay, monthWeeks, shiftDate, shiftMonth, weekStart, type CalendarEntry, type CalendarView,
} from "@/lib/calendarWeek";
import { categoryTintToken } from "@/lib/icons";
import { scheduleDateTime, type Category, type Project } from "@/lib/model";
import { publishCalendarRange } from "@/lib/paletteContext";
import { cn } from "@/lib/utils";
import { CalendarEntryDialog } from "./CalendarEntryDialog";
import { CalendarMini } from "./CalendarMini";
import { CalendarMonth } from "./CalendarMonth";
import { CalendarDot, CalendarTimeGrid, EntryButton } from "./CalendarTimeGrid";
import { Notice } from "./shared";

const VIEWS: { value: CalendarView; label: string; name: string; step: string }[] = [
  { value: "day", label: "日", name: "日视图", step: "天" },
  { value: "week", label: "周", name: "周视图", step: "周" },
  { value: "month", label: "月", name: "月视图", step: "月" },
];

export function CalendarWeek({ categories, cards, zone, revision, creating, closeCreate, locate, clearLocation, openCard, categoryDeleted }: {
  categories: Category[];
  cards?: Project[];
  zone?: string;
  revision: number;
  creating: boolean;
  closeCreate: () => void;
  locate: string;
  clearLocation: () => void;
  openCard?: (id: string) => void;
  categoryDeleted?: () => void | Promise<void>;
}) {
  const [deleting, setDeleting] = useState<Category>();
  const [clock, setClock] = useState(() => new Date());
  const now = scheduleDateTime(clock.toISOString(), zone);
  const today = now.slice(0, 10);
  const [view, setView] = useState<CalendarView>(() => {
    try {
      const stored = localStorage.getItem("workbench.calendar.view");
      return stored === "day" || stored === "month" ? stored : "week";
    } catch { return "week"; }
  });
  const [selected, setSelected] = useState("");
  const anchor = selected || today;
  const monday = weekStart(anchor);
  const days = view === "day" ? [anchor] : view === "week" ? Array.from({ length: 7 }, (_, index) => shiftDate(monday, index)) : monthWeeks(anchor).flat();
  const [entries, setEntries] = useState<CalendarEntry[]>();
  const [allEntries, setAllEntries] = useState<CalendarEntry[]>();
  const [lunar, setLunar] = useState<Record<string, string>>({});
  const lunarCache = useRef<Record<string, string>>({});
  const [error, setError] = useState("");
  const [hint, setHint] = useState("");
  const [reload, setReload] = useState(0);
  const [editing, setEditing] = useState<CalendarEntry>();
  const [occurrence, setOccurrence] = useState<CalendarEntry>();
  const editRequest = useRef<AbortController | undefined>(undefined);
  const [draft, setDraft] = useState<{ start: string; end: string }>();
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
  const visible = active.filter(entry => !hidden.includes(tints.has(entry.category) ? entry.category : ""));
  const { week, undated } = calendarWeek(visible, days, zone);
  const overdue = (allEntries || [])
    .filter(entry => entry.kind === "todo" && entry.status === "open" && !entry.recurrence
      && !hidden.includes(tints.has(entry.category) ? entry.category : ""))
    .map(entry => {
      const dueDay = scheduleDateTime(entry.due_at, zone).slice(0, 10);
      if (!dueDay || dueDay >= today) return null;
      const overdueDays = Math.round((Date.parse(`${today}T00:00:00Z`) - Date.parse(`${dueDay}T00:00:00Z`)) / 86_400_000);
      return overdueDays > 0 ? { entry, overdueDays } : null;
    })
    .filter((item): item is { entry: CalendarEntry; overdueDays: number } => item !== null)
    .sort((a, b) => b.overdueDays - a.overdueDays || a.entry.title.localeCompare(b.entry.title));
  const calendars = [{ id: "", name: "未分类" }, ...categories];
  const dateLabel = (day: string, withYear = true) =>
    `${withYear ? day.slice(0, 4) + "年" : ""}${Number(day.slice(5, 7))}月${Number(day.slice(8))}日`;
  const current = VIEWS.find(item => item.value === view) ?? VIEWS[1];
  const title = view === "day" ? dateLabel(anchor)
    : view === "month" ? `${anchor.slice(0, 4)}年${Number(anchor.slice(5, 7))}月`
      : `${dateLabel(days[0])}至${dateLabel(days[6], days[6].slice(0, 4) !== days[0].slice(0, 4))}`;

  useEffect(() => {
    const timer = window.setInterval(() => setClock(new Date()), 15_000);
    return () => window.clearInterval(timer);
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    api.calendarOccurrences(days[0], shiftDate(days[days.length - 1], 1), controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setEntries(result.items);
      setError("");
    }).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : String(reason));
    });
    return () => controller.abort();
  }, [days[0], days[days.length - 1], zone, revision, reload]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const controller = new AbortController();
    api.calendarEntries(controller.signal).then(result => {
      if (!controller.signal.aborted) setAllEntries(result.items);
    }).catch(() => undefined);
    return () => controller.abort();
  }, [zone, revision, reload]);
  const rangeStart = days[0];
  const rangeEnd = days[days.length - 1];
  useEffect(() => { // 命令面板提问时附带当前显示的日历区间
    if (rangeStart && rangeEnd) publishCalendarRange({ start: rangeStart, end: rangeEnd });
    return () => publishCalendarRange(undefined);
  }, [rangeStart, rangeEnd]);
  useEffect(() => {
    if (!rangeStart || !rangeEnd) return;
    if (days.every(day => day in lunarCache.current)) return;
    const controller = new AbortController();
    api.calendarLunar(rangeStart, rangeEnd, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      lunarCache.current = { ...lunarCache.current, ...result.days };
      setLunar(prev => ({ ...prev, ...result.days }));
    }).catch(() => { /* Out-of-range or transient lunar lookup errors should not block the calendar. */ });
    return () => controller.abort();
  }, [rangeStart, rangeEnd]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { // 已删除分类的 id 不再留在隐藏列表里（无论从哪里删的）
    const known = new Set(["", ...categories.map(item => item.id)]);
    setHidden(list => list.some(id => !known.has(id)) ? list.filter(id => known.has(id)) : list);
  }, [categories]);
  useEffect(() => {
    try { localStorage.setItem("workbench.calendar.hidden", JSON.stringify(hidden)); } catch { /* Storage can be disabled. */ }
  }, [hidden]);
  useEffect(() => {
    try { localStorage.setItem("workbench.calendar.view", view); } catch { /* Storage can be disabled. */ }
  }, [view]);
  const openSeries = useCallback(async (id: string, instance?: CalendarEntry) => {
    editRequest.current?.abort();
    const controller = new AbortController();
    editRequest.current = controller;
    try {
      const { item } = await api.calendarEntry(id, controller.signal);
      if (controller.signal.aborted) return;
      if (!instance) {
        const date = scheduleDateTime(item.kind === "event" ? item.start_at : item.due_at, zone).slice(0, 10);
        if (date) setSelected(date);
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

  const positionGrid = useCallback(() => {
    const grid = scroller.current;
    if (!timeline.current || !grid) return;
    const hour = minuteOfDay(scheduleDateTime(new Date().toISOString(), zone)) / 60;
    const startHour = days.includes(today) ? Math.min(17, Math.max(0, Math.floor(hour) - 2)) : 8;
    grid.scrollTop = timeline.current.offsetHeight * startHour / 24;
    const column = todayHeader.current;
    grid.scrollLeft = column ? column.offsetLeft - (grid.clientWidth - column.offsetWidth) / 2 : 0;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, anchor, today, zone]);
  useLayoutEffect(positionGrid, [positionGrid]);

  function step(direction: -1 | 1) {
    setSelected(view === "day" ? shiftDate(anchor, direction) : view === "week" ? shiftDate(anchor, 7 * direction) : shiftMonth(anchor, direction));
  }

  function close() {
    setOccurrence(undefined);
    setEditing(undefined);
    setDraft(undefined);
    closeCreate();
  }

  async function reschedule(entry: CalendarEntry, start: string, end: string) {
    setHint("");
    try {
      await api.writeCalendarEntry({ op: "update", id: entry.id, expected_revision: entry.revision,
        fields: { start_at: start, ...(end ? { end_at: end } : {}) } });
      setError("");
    } catch (reason) {
      setError(reason instanceof ApiError && (reason.status === 409 || reason.status === 404)
        ? "日程已在别处修改或删除，已刷新。" : reason instanceof Error ? reason.message : String(reason));
    }
    setReload(value => value + 1);
  }

  const open = (entry: CalendarEntry) => {
    setHint("");
    if (entry.occurrence_id) { void openSeries(entry.id, entry); return; }
    editRequest.current?.abort();
    setOccurrence(undefined);
    setEditing(entry);
  };
  const pickDay = (day: string, next?: CalendarView) => { setSelected(day); if (next) setView(next); };
  const gridLabel = view === "day" ? "每日日程网格" : "每周日程网格";

  return <section className="grid min-w-0 gap-3" aria-label={`日历${current.name}`}>
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="section-title tabular-nums">{title}</h2>
      <div className="flex flex-wrap items-center gap-2">
        <div role="group" aria-label="日历视图" data-feature="CAL-01.01" className="flex items-center gap-1">
          {VIEWS.map(item => <Button key={item.value} variant="ghost" size="sm" aria-label={item.name} aria-pressed={view === item.value}
            className={cn("border", view === item.value ? "border-transparent bg-fill font-semibold" : "border-hairline bg-card text-ink-secondary")}
            onClick={() => setView(item.value)}>{item.label}</Button>)}
        </div>
        <div data-feature="CAL-01.02" className="flex items-center gap-1">
          <Button variant="secondary" size="sm" onClick={() => { setSelected(""); if (todayHeader.current) positionGrid(); }}>今天</Button>
          <Button variant="ghost" size="icon" aria-label={`上一${current.step}`} onClick={() => step(-1)}><ChevronLeft aria-hidden="true" className="size-4" /></Button>
          <Button variant="ghost" size="icon" aria-label={`下一${current.step}`} onClick={() => step(1)}><ChevronRight aria-hidden="true" className="size-4" /></Button>
        </div>
      </div>
    </div>
    {error && <div className="flex flex-wrap items-center gap-2"><Notice error>{error}</Notice>
      <Button data-feature="CAL-01.02" variant="secondary" size="sm" onClick={() => setReload(value => value + 1)}>重试</Button>
    </div>}
    {hint && <Notice>{hint}</Notice>}
    {!entries && !error && <Notice>正在读取日程…</Notice>}
    <div className="grid items-start gap-4 lg:grid-cols-calendar">
      <div className="grid min-w-0 gap-3 lg:col-start-2 lg:row-start-1">
        {view === "month"
          ? <CalendarMonth anchor={anchor} today={today} entries={visible} lunar={lunar} zone={zone} tints={tints} open={open}
            openDay={day => pickDay(day, "day")} />
          : <CalendarTimeGrid columns={week} today={today} now={now} lunar={lunar} zone={zone} tints={tints} label={gridLabel}
            scroller={scroller} timeline={timeline} todayHeader={todayHeader} open={open}
            create={(start, end) => { setHint(""); setDraft({ start, end }); }}
            change={(entry, start, end) => void reschedule(entry, start, end)} notify={setHint} />}
        {!!overdue.length && <div data-feature="CAL-05.01" className="surface-panel grid gap-1" aria-label="逾期的待办">
          <h3 className="text-sm font-semibold">逾期的待办</h3>
          {overdue.map(({ entry, overdueDays }) => <EntryButton key={entry.id} entry={entry} tint={tints.get(entry.category)} open={open}>
            <span className="ml-auto shrink-0 text-xs tabular-nums text-danger">逾期 {overdueDays} 天</span>
          </EntryButton>)}
        </div>}
        {!!undated.length && <div data-feature="CAL-05.01" className="surface-panel grid gap-1" aria-label="无截止日期的待办">
          <h3 className="text-sm font-semibold">无截止日期的待办</h3>
          {undated.map(entry => <EntryButton key={entry.id} entry={entry} tint={tints.get(entry.category)} open={open} />)}
        </div>}
      </div>
      <aside className="grid min-w-0 gap-4 lg:col-start-1 lg:row-start-1" aria-label="日历导航">
        <CalendarMini anchor={anchor} today={today} view={view} pick={day => pickDay(day)} />
        <div role="group" aria-label="日历分类" data-feature="CAL-02.02" className="flex flex-wrap gap-x-4 gap-y-2 text-sm text-ink-secondary lg:grid">
          {calendars.map(category => <div key={category.id} className="flex items-center gap-1.5">
            <CalendarDot tint={tints.get(category.id)} />
            <Checkbox label={category.name} checked={!hidden.includes(category.id)}
              onChange={checked => setHidden(list => checked ? list.filter(id => id !== category.id) : [...list, category.id])} />
            {category.id && <Button data-feature="CAL-02.03" variant="ghost" size="icon" className="ml-auto size-6 text-ink-muted" aria-label={`删除分类 ${category.name}`}
              onClick={() => setDeleting(category)}><Trash2 aria-hidden="true" className="size-3.5" /></Button>}
          </div>)}
        </div>
      </aside>
    </div>
    {deleting && <CategoryDeleteDialog category={deleting} close={() => setDeleting(undefined)} deleted={async id => {
      setDeleting(undefined);
      setHidden(list => list.filter(item => item !== id));
      await categoryDeleted?.();
      setReload(value => value + 1);
    }} />}
    {(creating || editing || draft) && <CalendarEntryDialog key={occurrence?.occurrence_id || editing?.id || draft?.start || "new"} entry={editing} occurrence={occurrence} initial={draft}
      day={days.includes(today) ? today : anchor} categories={categories} cards={cards} zone={zone} openCard={openCard} close={close}
      changed={() => { setReload(value => value + 1); close(); }}
      linked={() => setReload(value => value + 1)} />}
  </section>;
}
