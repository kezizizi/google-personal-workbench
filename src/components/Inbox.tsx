import { useEffect, useState } from "react";
import { CalendarClock, CalendarDays, Check, ChevronDown, GripVertical, MapPin, Plus, Sparkles } from "lucide-react";
import { api } from "@/lib/api";
import { dateRangeLabel, type Source } from "@/lib/model";
import { cn } from "@/lib/utils";
import type { BoardProps } from "./Board";
import { calendarParts, isPastSource } from "@/lib/boardSchedule";
import { Badge, Button } from "./ui/controls";
import { useToast } from "./ui/toast";
import { Notice, useAction } from "./shared";

export function Inbox({ overview, open, createSchedule, editSource, refresh, activeDrag, beginDrag, wasJustDragged, locatedSource }:
  Pick<BoardProps, "overview" | "open" | "createSchedule" | "editSource" | "activeDrag" | "beginDrag"> & { refresh: () => Promise<void>; wasJustDragged: () => boolean; locatedSource?: string }) {
  const [archivedOpen, setArchivedOpen] = useState(false);
  const action = useAction();
  const toast = useToast();
  const sources: Source[] = [...overview.calendar_events.map(source => ({ ...source, kind: "event" as const })),
    ...overview.tasks.items.map(source => ({ ...source, kind: "task" as const }))];
  const unbound = sources.filter(source => !source.bound_project_id && source.status !== "done" && source.status !== "completed");
  const archivedEvents = unbound.filter(source => source.kind === "event" && isPastSource(source, overview.time_zone));
  const locatedArchived = archivedEvents.some(source => source.id === locatedSource);
  useEffect(() => {
    if (!locatedSource) return;
    if (locatedArchived) setArchivedOpen(true);
    const frame = requestAnimationFrame(() => {
      const item = document.querySelector<HTMLElement>(`[data-source-id="${CSS.escape(locatedSource)}"]`);
      item?.scrollIntoView({ block: "nearest" });
      item?.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(frame);
  }, [locatedSource, locatedArchived, archivedOpen]);
  const sourceSortKey = (s: Source) => (s.raw_start || s.sort_ts || s.due_date || s.date || "9999-99-99").trim();
  const pending = unbound
    .filter(source => !(source.kind === "event" && isPastSource(source, overview.time_zone)))
    .sort((a, b) => sourceSortKey(a).localeCompare(sourceSortKey(b)));

  const promote = (source: Source) => action.run(async () => {
    const result = await api.saveProject({
      action: "create_from_source", kind: source.kind, item_id: source.id, local: source.local === true,
      container_id: source.local ? "local" : source.cal_id || source.list_id,
      source_name: source.cal_name || source.list_title, summary: source.summary,
      due_at: source.raw_start || source.sort_ts || source.due_date || source.date,
      end_at: source.raw_end || source.end_at, location: source.location, notes: source.description || source.notes, category: source.category,
    });
    toast("已上板为行动卡");
    await refresh();
    open(result.id);
  });
  const completeTask = (source: Source) => action.run(async () => {
    await api.completeTask({
      list_id: source.local ? "local" : source.list_id,
      task_id: source.id,
      local: source.local === true,
    });
    toast("待办已完成");
    await refresh();
  });

  return <section className="paper-panel grid gap-4">
    <header className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex items-center gap-2">
        <span className="flex size-7 items-center justify-center rounded-input bg-accent text-accent-foreground"><CalendarDays className="size-4" /></span>
        <h2 className="section-title">待处理日程与待办</h2>
      </div>
      <div className="flex items-center gap-1.5">
        <Badge tone="clay">{pending.length} 项待处理</Badge>
        <Button variant="secondary" size="sm" onClick={createSchedule}><Plus className="size-3.5" />日程</Button>
      </div>
    </header>
    {pending.length > 0 && <div className="flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
      <div className="flex items-center gap-2">
        <span className="inline-flex items-center gap-1"><i className="size-2 rounded-pill bg-primary" />活动</span>
        <span className="inline-flex items-center gap-1"><i className="size-2 rounded-pill bg-[var(--accent-amber-dot)]" />待办</span>
        <span className="inline-flex items-center gap-1"><i className="size-2 rounded-pill bg-destructive" />逾期</span>
      </div>
      <span>拖动卡片至看板即可上板</span>
    </div>}
    {action.error && <Notice error>{action.error}</Notice>}
    {!pending.length && <Notice>暂无待处理的日程与待办。</Notice>}
    <div className="grid gap-2.5">
      {pending.map(source => {
        const isTask = source.kind === "task";
        const isCompleted = source.status === "done" || source.status === "completed";
        const overdue = isTask && !isCompleted && isPastSource(source, overview.time_zone);
        const rawDate = source.raw_start || source.sort_ts || source.due_date || source.date;
        const rawEnd = source.raw_end || source.end_at;
        const { month, day, time } = calendarParts(rawDate, isTask ? undefined : rawEnd, overview.time_zone);
        const isDragging = activeDrag?.payload.type === "source" && activeDrag.payload.source.id === source.id && activeDrag.payload.source.kind === source.kind;
        return <article key={`${source.kind}:${source.id}`} data-source-id={source.id} tabIndex={-1}
          onPointerDown={event => beginDrag({ type: "source", source }, event)}
          className={cn(
            "group flex cursor-grab items-center gap-3 rounded-node border p-3 transition-all duration-200 hover:-translate-y-0.5 hover:bg-card hover:shadow-paper active:cursor-grabbing",
            overdue ? "border-destructive/35 bg-clay-soft/45" : isTask ? "border-[var(--border-hairline)] bg-amber-soft/35" : "border-[var(--border-hairline)] bg-secondary/75",
            isDragging && "border-dashed border-primary/45 opacity-35 shadow-none",
          )}>
          <div className="flex w-12 shrink-0 flex-col items-center justify-center overflow-hidden rounded-input border border-[var(--border-hairline)] bg-card text-center shadow-paper">
            {day ? <>
              <span className={cn("w-full py-0.5 text-[10px] font-semibold leading-none",
                overdue ? "bg-clay-soft text-clay" : isTask ? "bg-amber-soft text-amber" : "bg-accent/70 text-accent-foreground")}>{month}</span>
              <span className="py-1 text-base font-bold leading-none tabular-nums text-foreground">{day}</span>
            </> : <span className="py-2.5"><CalendarClock className={cn("size-4", overdue ? "text-clay" : isTask ? "text-amber" : "text-primary")} /></span>}
          </div>
          <div className="min-w-0 flex-1">
            <button type="button" className="grid w-full gap-1 text-left focus-visible:outline-none" onClick={() => { if (!wasJustDragged()) editSource(source); }}>
              <span className="line-clamp-2 text-sm font-semibold leading-snug text-foreground group-hover:text-primary">{source.summary}</span>
              <span className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate">
                <Badge tone={overdue ? "clay" : isTask ? "amber" : "sage"} className="px-1.5 py-0 text-[10px]">
                  {overdue ? "已逾期" : isTask ? "待办" : "活动"}
                </Badge>
                <span className="text-muted-foreground">
                  {overview.categories.find(category => category.id === source.category)?.name || "未分类"}
                </span>
                {time && <span className="tabular-nums text-muted-foreground">{time}</span>}
                {source.location && <span className="inline-flex items-center gap-0.5 truncate text-muted-foreground"><MapPin className="size-3 shrink-0" />{source.location}</span>}
              </span>
            </button>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            <GripVertical data-drag-handle className="size-3.5 text-muted-foreground opacity-60 group-hover:opacity-100" aria-hidden="true" />
            {isTask && <Button size="sm" variant="ghost" disabled={action.busy} onClick={() => void completeTask(source)}><Check className="size-3 text-primary" />完成</Button>}
            <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => void promote(source)}><Sparkles className="size-3" />上板</Button>
          </div>
        </article>;
      })}
    </div>
    {archivedEvents.length > 0 && <div className="grid gap-2 pt-1">
      <Button variant="ghost" size="sm" className="justify-between text-muted-foreground" aria-expanded={archivedOpen} onClick={() => setArchivedOpen(!archivedOpen)}>
        已归档活动 · {archivedEvents.length} 项<ChevronDown className={cn("size-4 transition-transform", archivedOpen && "rotate-180")} />
      </Button>
      {archivedOpen && <div className="grid gap-1.5">
        {archivedEvents.map(source => <button key={`${source.kind}:${source.id}`} data-source-id={source.id} type="button" onClick={() => editSource(source)}
          className="flex items-center justify-between gap-2 rounded-input bg-secondary/60 px-3 py-2 text-left text-xs text-slate transition-colors hover:bg-secondary">
          <span className="truncate font-medium">{source.summary}</span>
          <span className="shrink-0 tabular-nums text-muted-foreground">{dateRangeLabel(source.raw_start || source.sort_ts || source.date, source.raw_end || source.end_at, overview.time_zone)}</span>
        </button>)}
      </div>}
    </div>}
  </section>;
}
