import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { ChevronLeft, ChevronRight, MoreHorizontal, Tag } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import {
  calendarWeek, minuteOfDay, monthStart, monthWeeks, shiftDate, shiftMonth, weekStart, type CalendarEntry, type CalendarView,
} from "@/lib/calendarWeek";
import { scheduleDateTime } from "@/lib/model";
import {
  OVERDUE_LOOKBACK_DAYS, categoryColors, entryColor, hiddenCount, isHiddenEntry, locateRange, overdueItems, pickOccurrence,
} from "@/lib/nextCalendar";
import { publishCalendarRange } from "@/lib/paletteContext";
import type { CalendarPageProps } from "@/lib/pageRegistry";
import { registerNextPage } from "@/lib/pageSwitch";
import { cn } from "@/lib/utils";
import { NextCalendarEntryDialog } from "./NextCalendarEntryDialog";
import { NextEntry, NextMonthGrid, NextTimeGrid, TodoToggleContext } from "./NextCalendarGrid";
import { NextCategoryDialog } from "./NextBoardDialogs";
import { NextButton, NextCheckbox, NextDisclosure, NextEmpty, NextPopover, NextSegmented } from "./next-ui";

const VIEWS: { value: CalendarView; label: string; name: string; step: string }[] = [
  { value: "day", label: "日", name: "日视图", step: "天" },
  { value: "week", label: "周", name: "周视图", step: "周" },
  { value: "month", label: "月", name: "月视图", step: "月" },
];
const MINI_WEEKDAYS = ["一", "二", "三", "四", "五", "六", "日"];
const SHOW_DONE_KEY = "workbench.calendar.undatedShowDone";
const NARROW = "(max-width: 1023px)";

function useNarrow() {
  const [narrow, setNarrow] = useState(() => typeof matchMedia === "function" && matchMedia(NARROW).matches);
  useEffect(() => {
    if (typeof matchMedia !== "function") return;
    const query = matchMedia(NARROW);
    const update = () => setNarrow(query.matches);
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  return narrow;
}

function NextMini({ anchor, today, view, pick }: { anchor: string; today: string; view: CalendarView; pick: (day: string) => void }) {
  const [shown, setShown] = useState({ anchor, month: monthStart(anchor) });
  // 主视图跨月时迷你月历跟着走。
  if (shown.anchor !== anchor) setShown({ anchor, month: monthStart(anchor) });
  const month = shown.month;
  const range = view === "week" ? weekStart(anchor) : "";
  return <div data-feature="CAL-02.01" className="ncal-mini" role="group" aria-label="迷你月历">
    <div className="ncal-mini-head">
      <span className="ncal-mini-title">{month.slice(0, 4)}年{Number(month.slice(5, 7))}月</span>
      <span className="ncal-step">
        <NextButton variant="ghost" size="icon" aria-label="上个月" onClick={() => setShown({ anchor, month: shiftMonth(month, -1) })}><ChevronLeft aria-hidden="true" className="size-4" /></NextButton>
        <NextButton variant="ghost" size="icon" aria-label="下个月" onClick={() => setShown({ anchor, month: shiftMonth(month, 1) })}><ChevronRight aria-hidden="true" className="size-4" /></NextButton>
      </span>
    </div>
    <div className="ncal-mini-week">{MINI_WEEKDAYS.map(name => <span key={name}>{name}</span>)}</div>
    {monthWeeks(month).map(days => <div key={days[0]} className="ncal-mini-row">
      {days.map(day => {
        const inRange = view === "month" ? false : view === "week" ? weekStart(day) === range : day === anchor;
        return <button key={day} type="button" onClick={() => pick(day)}
          aria-label={`跳转到${month.slice(0, 4) === day.slice(0, 4) ? "" : day.slice(0, 4) + "年"}${Number(day.slice(5, 7))}月${Number(day.slice(8))}日`}
          aria-current={day === today ? "date" : undefined}
          className={cn("ncal-mini-day", day.slice(0, 7) !== month.slice(0, 7) && "is-outside", inRange && "is-range", day === today && "is-today")}>
          {Number(day.slice(8))}
        </button>;
      })}
    </div>)}
  </div>;
}

export function NextCalendarPage({ categories, cards, zone, revision, creating, closeCreate, locate, clearLocation, openCard, categoryDeleted }: CalendarPageProps) {
  const narrow = useNarrow();
  const initiallyOpen = useRef(!narrow).current;
  const [managing, setManaging] = useState(false);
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
  const [overdueOccurrences, setOverdueOccurrences] = useState<CalendarEntry[]>([]);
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
  const [showDone, setShowDone] = useState(() => {
    try { return localStorage.getItem(SHOW_DONE_KEY) === "1"; } catch { return false; }
  });
  const timeline = useRef<HTMLDivElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const todayHeader = useRef<HTMLDivElement>(null);
  const colors = categoryColors(categories);
  const known = new Set(["", ...categories.map(item => item.id)]);
  const active = (entries || []).filter(entry => entry.status !== "archived");
  const visible = active.filter(entry => !isHiddenEntry(hidden, known, entry.category));
  const { week, undated } = calendarWeek(visible, days, zone);
  const overdue = overdueItems({
    entries: allEntries || [], occurrences: overdueOccurrences, today, hidden, known,
    dayOf: entry => scheduleDateTime(entry.due_at, zone).slice(0, 10),
  });
  const openUndated = undated.filter(entry => entry.status !== "done");
  const shownUndated = showDone ? undated : openUndated;
  const calendars = [{ id: "", name: "未分类" }, ...categories];
  const hiddenTotal = hiddenCount(hidden, known);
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
  useEffect(() => { // 重复待办已逾期的发生：由后端按规则展开今天之前 60 天内的发生
    const controller = new AbortController();
    api.calendarOccurrences(shiftDate(today, -OVERDUE_LOOKBACK_DAYS), today, controller.signal).then(result => {
      if (!controller.signal.aborted) setOverdueOccurrences(result.items.filter(item => item.kind === "todo" && !!item.occurrence_id));
    }).catch(() => undefined);
    return () => controller.abort();
  }, [today, zone, revision, reload]);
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
    }).catch(() => { /* 农历查询失败不影响日历 */ });
    return () => controller.abort();
  }, [rangeStart, rangeEnd]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { // 已删除分类的 id 不再留在隐藏列表里（无论从哪里删的）
    const knownIds = new Set(["", ...categories.map(item => item.id)]);
    setHidden(list => list.some(id => !knownIds.has(id)) ? list.filter(id => knownIds.has(id)) : list);
  }, [categories]);
  useEffect(() => {
    try { localStorage.setItem("workbench.calendar.hidden", JSON.stringify(hidden)); } catch { /* 存储被禁用时忽略 */ }
  }, [hidden]);
  useEffect(() => {
    try { localStorage.setItem("workbench.calendar.view", view); } catch { /* 存储被禁用时忽略 */ }
  }, [view]);

  /** 打开一条日程（整条系列）。locating：从行动卡或收件箱来，重复待办定位到最近一次未完成的发生。 */
  const openSeries = useCallback(async (id: string, instance?: CalendarEntry, locating = false) => {
    editRequest.current?.abort();
    const controller = new AbortController();
    editRequest.current = controller;
    try {
      const { item } = await api.calendarEntry(id, controller.signal);
      if (controller.signal.aborted) return;
      let target = instance;
      if (!target && locating && item.kind === "todo" && item.recurrence && item.status !== "archived") {
        const range = locateRange(today);
        const { items } = await api.calendarOccurrences(range.start, range.end, controller.signal);
        if (controller.signal.aborted) return;
        target = pickOccurrence(items, id, today);
      }
      if (!instance) {
        const date = target?.occurrence_date
          || scheduleDateTime(item.kind === "event" ? item.start_at : item.due_at, zone).slice(0, 10);
        if (date) setSelected(date);
      }
      setOccurrence(target);
      setEditing(item);
      setError("");
    } catch (reason) {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : String(reason));
    }
  }, [zone, today]);
  useEffect(() => {
    if (!locate) return;
    void openSeries(locate, undefined, true);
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

  /** 圆圈：普通待办切换完成状态；重复待办按「完成本次」语义只改这一次发生。 */
  async function toggleTodo(entry: CalendarEntry) {
    setHint("");
    const done = entry.status === "done";
    try {
      await api.writeCalendarEntry(entry.occurrence_id && entry.occurrence_date
        ? { op: "update", id: entry.id, expected_revision: entry.revision,
          fields: { occurrence_completion: { date: entry.occurrence_date, done: !done } } }
        : { op: "update", id: entry.id, expected_revision: entry.revision, fields: { status: done ? "open" : "done" } });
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

  const todoSections = <>
    {!!overdue.length && <section aria-label="逾期的待办" data-feature="CAL-05.01">
      <NextDisclosure title="逾期的待办" summary={<span className="ncal-count" aria-label={`${overdue.length} 条`}>{overdue.length}</span>} open={initiallyOpen}>
        <div className="ncal-todo-list">
          {overdue.map(({ entry, overdueDays, day }) => <div key={entry.occurrence_id || entry.id} className="ncal-todo-row">
            <NextEntry entry={entry} colors={colors} open={open} />
            <span className="ncal-overdue-note">{dateLabel(day, false)} · 逾期 {overdueDays} 天</span>
          </div>)}
        </div>
      </NextDisclosure>
    </section>}
    {!!undated.length && <section aria-label="无截止日期的待办" data-feature="CAL-05.01" className="ncal-undated">
      <NextDisclosure title="无截止日期的待办" summary={<span className="ncal-count" aria-label={`${openUndated.length} 条未完成`}>{openUndated.length}</span>} open={initiallyOpen}>
        <div className="ncal-todo-list">
          {shownUndated.map(entry => <NextEntry key={entry.id} entry={entry} colors={colors} open={open} />)}
          {!shownUndated.length && <p className="ncal-hint">没有未完成的待办。</p>}
        </div>
      </NextDisclosure>
      {/* 开关只在存在已完成项时出现；没有已完成项时 showDone 不起作用，所以用户总能关掉它 */}
      {undated.length > openUndated.length && <span className="ncal-more">
        <NextPopover
          trigger={<MoreHorizontal className="size-4" aria-hidden="true" />} triggerLabel="更多（无截止日期的待办）" panelLabel="无截止日期的待办设置"
          triggerVariant="ghost" triggerSize="icon" width={200}>
          <NextCheckbox label="显示已完成" checked={showDone} onCheckedChange={checked => {
            setShowDone(checked);
            try { localStorage.setItem(SHOW_DONE_KEY, checked ? "1" : "0"); } catch { /* 记不住也不影响使用 */ }
          }} />
        </NextPopover>
      </span>}
    </section>}
  </>;

  return <TodoToggleContext.Provider value={toggleTodo}>
  <section className="ui-calendar-next" aria-label={`日历${current.name}`}>
    <div className="ncal-bar">
      <div className="ncal-bar-start">
        <h2 className="ncal-title">{title}</h2>
        <div data-feature="CAL-01.02" className="ncal-step">
          <NextButton size="sm" onClick={() => { setSelected(""); if (todayHeader.current) positionGrid(); }}>今天</NextButton>
          <NextButton variant="ghost" size="icon" aria-label={`上一${current.step}`} onClick={() => step(-1)}><ChevronLeft aria-hidden="true" className="size-4" /></NextButton>
          <NextButton variant="ghost" size="icon" aria-label={`下一${current.step}`} onClick={() => step(1)}><ChevronRight aria-hidden="true" className="size-4" /></NextButton>
        </div>
      </div>
      <div className="ncal-bar-end">
        <NextPopover
          trigger={<><Tag className="size-3.5" aria-hidden="true" />分类{hiddenTotal > 0 && <span className="ncal-hidden-badge">已隐藏 {hiddenTotal}</span>}</>}
          triggerLabel={hiddenTotal > 0 ? `分类，已隐藏 ${hiddenTotal} 个` : "分类"} panelLabel="日历分类">
          {closePanel => <>
            <div data-feature="CAL-02.02" role="group" aria-label="显示的分类" className="ncal-cat-list">
              {calendars.map(category => <NextCheckbox key={category.id} label={category.name}
                adornment={<span aria-hidden="true" className="ncal-cat-dot" style={{ "--ncal-c": entryColor(colors, category.id) } as CSSProperties} />}
                checked={!hidden.includes(category.id)}
                onCheckedChange={checked => setHidden(list => checked ? list.filter(id => id !== category.id) : [...list, category.id])} />)}
            </div>
            <div className="ncal-cat-foot">
              <NextButton data-feature="CAL-02.03" size="sm" variant="ghost" onClick={() => { closePanel(); setManaging(true); }}>管理分类</NextButton>
            </div>
          </>}
        </NextPopover>
        <NextSegmented data-feature="CAL-01.01" aria-label="日历视图" value={view} onValueChange={setView}
          options={VIEWS.map(item => ({ value: item.value, label: item.label, "aria-label": item.name }))} />
      </div>
    </div>
    {error && <div className="ncal-notice is-error" role="alert">{error}
      <NextButton data-feature="CAL-01.02" size="sm" onClick={() => setReload(value => value + 1)}>重试</NextButton>
    </div>}
    {hint && <div className="ncal-notice" role="status">{hint}</div>}
    {!entries && !error && <NextEmpty variant="plain">正在读取日程…</NextEmpty>}
    <div className="ncal-layout">
      <aside className="ncal-side" aria-label="日历导航">
        {narrow
          ? <NextDisclosure title="迷你月历" summary={<span className="next-disclosure-count">{anchor.slice(0, 4)}年{Number(anchor.slice(5, 7))}月</span>}>
            <NextMini anchor={anchor} today={today} view={view} pick={day => pickDay(day)} />
          </NextDisclosure>
          : <div className="ncal-panel"><NextMini anchor={anchor} today={today} view={view} pick={day => pickDay(day)} /></div>}
        {todoSections}
      </aside>
      <div className="ncal-main">
        {view === "month"
          ? <NextMonthGrid anchor={anchor} today={today} entries={visible} lunar={lunar} zone={zone} colors={colors} open={open}
            openDay={day => pickDay(day, "day")} />
          : <NextTimeGrid columns={week} today={today} now={now} lunar={lunar} zone={zone} colors={colors} label={gridLabel}
            scroller={scroller} timeline={timeline} todayHeader={todayHeader} open={open}
            create={(start, end) => { setHint(""); setDraft({ start, end }); }}
            change={(entry, start, end) => void reschedule(entry, start, end)} notify={setHint} />}
      </div>
    </div>
    {managing && <NextCategoryDialog categories={categories} onClose={() => setManaging(false)}
      onDone={async () => { setManaging(false); await categoryDeleted(); setReload(value => value + 1); }} />}
    {(creating || editing || draft) && <NextCalendarEntryDialog key={occurrence?.occurrence_id || editing?.id || draft?.start || "new"}
      entry={editing} occurrence={occurrence} initial={draft}
      day={days.includes(today) ? today : anchor} categories={categories} cards={cards} zone={zone} openCard={openCard} close={close}
      changed={() => { setReload(value => value + 1); close(); }}
      linked={() => setReload(value => value + 1)} />}
  </section>
  </TodoToggleContext.Provider>;
}

registerNextPage("calendar", NextCalendarPage);
