import { type CSSProperties, type PointerEvent as ReactPointerEvent, useEffect, useState } from "react";
import { ArrowRight, CalendarClock, CalendarDays, Check, CheckCircle2, ChevronDown, CircleAlert, GitBranch, GripVertical, MapPin, Paperclip, Pin, Plus, Sparkles } from "lucide-react";
import { apiPost } from "@/lib/api";
import { CategoryIcon, categoryTintToken } from "@/lib/icons";
import { dateLabel, dateOf, dateRangeLabel, scheduleDateTime, type Overview, type Project, type Source } from "@/lib/model";
import { cn } from "@/lib/utils";
import type { ActiveDrag, DragPayload, SectionKind } from "./BoardDrag";
import { Badge, Button } from "./ui/controls";
import { useToast } from "./ui/toast";
import { Notice, Status, useAction } from "./shared";

interface BoardProps {
  overview: Overview; pins: string[]; ordering: string[]; ongoingOrdering: string[];
  category: string; status: string; query: string;
  pin: (id: string) => void; unpin: (id: string) => void; complete: (card: Project) => void;
  open: (id: string, dispatch?: boolean) => void; newCard: () => void; createSchedule: () => void;
  editSource: (source: Source) => void;
  move: (kind: SectionKind, ids: string[], from: number, to: number) => void;
  activeDrag?: ActiveDrag;
  beginDrag: (payload: DragPayload, event: ReactPointerEvent<HTMLElement>) => void;
}
const closed = (card: Project) => ["done", "archived", "deprecated"].includes(card.status);
function ordered(cards: Project[], order: string[]) {
  const byId = new Map(cards.map(card => [card.id, card]));
  const first = order.flatMap(id => byId.has(id) ? [byId.get(id)!] : []);
  return [...first, ...cards.filter(card => !order.includes(card.id))];
}

function tiltProps(disabled?: boolean) {
  return {
    onPointerMove: (event: ReactPointerEvent<HTMLElement>) => {
      if (disabled || event.pointerType === "touch") return;
      const el = event.currentTarget;
      const rect = el.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const nx = ((event.clientX - rect.left) / rect.width - 0.5) * 2;
      const ny = ((event.clientY - rect.top) / rect.height - 0.5) * 2;
      el.dataset.tilting = "true";
      el.style.setProperty("--tilt-x", `${(-ny * 6.5).toFixed(2)}deg`);
      el.style.setProperty("--tilt-y", `${(nx * 6.5).toFixed(2)}deg`);
      el.style.setProperty("--tilt-scale", "1.015");
      el.style.setProperty("--tilt-shadow-x", `${(-nx * 8).toFixed(1)}px`);
      el.style.setProperty("--tilt-shadow-y", `${(10 - ny * 6).toFixed(1)}px`);
      el.style.setProperty("--glare-x", `${(((event.clientX - rect.left) / rect.width) * 100).toFixed(1)}%`);
      el.style.setProperty("--glare-y", `${(((event.clientY - rect.top) / rect.height) * 100).toFixed(1)}%`);
    },
    onPointerLeave: (event: ReactPointerEvent<HTMLElement>) => {
      const el = event.currentTarget;
      delete el.dataset.tilting;
      el.style.removeProperty("--tilt-x");
      el.style.removeProperty("--tilt-y");
      el.style.removeProperty("--tilt-scale");
      el.style.removeProperty("--tilt-shadow-x");
      el.style.removeProperty("--tilt-shadow-y");
      el.style.removeProperty("--glare-x");
      el.style.removeProperty("--glare-y");
    },
  };
}

function calendarParts(start?: string, end?: string, timeZone?: string) {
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

function isPastSource(source: Source, timeZone?: string) {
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

export function Board({ overview, pins, ordering, ongoingOrdering, category, status, query, open, newCard, pin, unpin, complete, move, activeDrag, beginDrag }: BoardProps) {
  const projects = overview.projects.filter(card => {
    const matches = category === "@done" ? closed(card) :
      !closed(card) && (category === "@all" || card.category === category);
    return matches && (!status || card.status === status) && [card.name, card.goal, card.background, ...(card.completed || []), ...(card.owners || []), ...(card.next_actions || [])]
      .filter(Boolean).join(" ").toLocaleLowerCase().includes(query.trim().toLocaleLowerCase());
  });
  const activePins = ordered(projects.filter(card => pins.includes(card.id) && !closed(card)), pins).slice(0, 3);
  const remainder = projects.filter(card => !activePins.includes(card));
  const dated = ordered(remainder.filter(card => dateOf(card)).sort((a, b) => dateOf(a).localeCompare(dateOf(b))), ordering);
  const ongoing = ordered(remainder.filter(card => !dateOf(card)), ongoingOrdering);

  const dragCardProps = (kind: SectionKind, ids: string[], card: Project, index: number) => ({
    "data-drop-card": `${kind}:${index}`,
    onPointerDown: (event: ReactPointerEvent<HTMLElement>) => beginDrag({ type: "card", kind, index, card, ids }, event),
  });

  const pinIds = activePins.map(p => p.id);
  const datedIds = dated.map(p => p.id);
  const ongoingList = category === "@done" ? projects : ongoing;
  const ongoingIds = ongoingList.map(p => p.id);
  const canDropToPins = !!activeDrag && (activeDrag.payload.type === "source" || activeDrag.payload.kind !== "pins");
  const isPinsHot = canDropToPins && activeDrag?.overZone === "pins";
  const isBoardHot = activeDrag?.payload.type === "source" && activeDrag.overZone === "board";

  return <section data-drop-zone="board" className={cn("grid min-w-0 content-start gap-7 rounded-panel transition-colors", isBoardHot && "ring-2 ring-primary/35 ring-offset-4 ring-offset-transparent")}>
    {category !== "@done" && <>
      <section data-drop-zone="pins" className={cn("flow-section rounded-panel transition-all duration-200",
        canDropToPins && "border border-dashed border-primary/45 bg-accent/25 p-4",
        isPinsHot && "border-primary bg-accent/45 ring-2 ring-primary/40")}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="section-title flex items-center gap-2">
            <span aria-hidden="true" className="size-2 rounded-pill bg-primary animate-pulse" />
            此刻聚焦
          </h2>
          {canDropToPins ? <Badge tone="sage"><Pin className="size-3" />松手置顶到此刻聚焦</Badge>
            : activePins.length > 0 && <span className="text-xs text-muted-foreground">可拖动排序 · 最多 3 张</span>}
        </div>
        {activePins.map((card, index) => {
          const catIdx = overview.categories.findIndex(item => item.id === card.category);
          const cat = catIdx >= 0 ? overview.categories[catIdx] : undefined;
          const nodes = card.action_graph?.nodes || [];
          const step = nodes.find(node => node.status === "in_progress") || nodes.find(node => node.status !== "done");
          const blocker = step?.blocker || card.blockers?.[0];
          const isDragging = activeDrag?.payload.type === "card" && activeDrag.payload.card.id === card.id;
          const isOver = activeDrag?.overCard?.kind === "pins" && activeDrag.overCard.index === index && !isDragging;
          return <article key={card.id} {...dragCardProps("pins", pinIds, card, index)} {...tiltProps(!!activeDrag)}
            style={{ "--card-tint-rgb": categoryTintToken(cat?.color, Math.max(0, catIdx)) } as CSSProperties}
            className={cn("paper-card tilt-card focus-spotlight grid cursor-grab gap-4 sm:gap-5 active:cursor-grabbing",
              isDragging && "border-dashed border-primary/45 opacity-35 shadow-none",
              isOver && "ring-2 ring-ring")}>
            <div className="flex flex-wrap items-center gap-2">
              <GripVertical className="size-4 shrink-0 cursor-grab text-muted-foreground" aria-hidden="true" />
              <h3 className="text-[17px] font-semibold leading-snug">{card.name}</h3>
              <Status value={card.status} />
              {dateOf(card) && <Badge>{dateRangeLabel(dateOf(card), card.linked_source?.end_at, overview.time_zone)}{card.linked_source?.location && ` · ${card.linked_source.location}`}</Badge>}
              <div className="ml-auto flex items-center gap-1">
                <Button variant="ghost" size="icon" aria-label={`标记完成 ${card.name}`} title="快捷标记完成" onClick={() => complete(card)}>
                  <CheckCircle2 className="size-3.5 text-primary" />
                </Button>
                <Button variant="secondary" size="sm" aria-label={`取消置顶 ${card.name}`} onClick={() => unpin(card.id)}>
                  <Pin className="size-3 text-primary" />已置顶
                </Button>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2 rounded-node border border-[var(--border-hairline)] bg-secondary/90 p-4 text-sm">
              <Badge className="rounded-input bg-primary text-primary-foreground">
                <span aria-hidden="true" className="size-1.5 rounded-pill bg-primary-foreground animate-pulse" />
                当前焦点
              </Badge>
              <span className="min-w-0 flex-1 break-words font-medium">{step ? `${step.owner === "human" ? "人" : step.agents?.join("、") || "助手"} · ${step.text}` : card.next_actions?.[0] || "尚未安排下一步"}</span>
              {step && <span className="flex items-center gap-2 text-xs tabular-nums text-slate">
                <span aria-hidden="true" className="flex gap-1">{nodes.slice(0, 8).map(node => <i key={node.id} className={`size-1.5 rounded-pill ${node === step || node.status === "done" ? "bg-primary" : "bg-ring/20"}`} />)}</span>
                第 {nodes.indexOf(step) + 1} 步 · 共 {nodes.length} 步
              </span>}
            </div>
            {blocker && <div className="flex items-center gap-2 rounded-input bg-clay-soft px-3 py-2 text-sm text-clay"><CircleAlert className="size-4 shrink-0" />卡点 · {blocker}</div>}
            <div className="flex flex-wrap items-center gap-2">
              <Badge><CategoryIcon icon={cat?.icon} categoryId={cat?.id || card.category} className="size-3" />{cat?.name || card.category}</Badge>
              {!!card.completed?.length && <span className="text-xs tabular-nums text-muted-foreground">进展 {card.completed.length} 条</span>}
              {!!card.attachments?.length && <span className="inline-flex items-center gap-1 text-xs tabular-nums text-muted-foreground"><Paperclip className="size-3" />原件 {card.attachments.length} 份</span>}
              <Button className="ml-auto" onClick={() => open(card.id)}>派单 <ArrowRight className="size-4" /></Button>
            </div>
          </article>;
        })}
        {!activePins.length && <div className="paper-card flex items-center justify-between gap-2"><p className="text-sm text-slate">{status || query ? "没有符合筛选条件的置顶卡。" : "点击右上角图钉，或直接把下方卡片、右侧日程拖到这里即可置顶。"}</p>
          {!overview.projects.length && <Button onClick={newCard}><Plus className="size-4" />新建</Button>}</div>}
      </section>
      <section className="flow-section">
        <div className="flex items-center justify-between gap-2">
          <h2 className="section-title">近期日程事务</h2>
          {dated.length > 0 && <span className="text-xs text-muted-foreground">可拖动排序，或拖入上方置顶</span>}
        </div>
        {!dated.length && <p className="text-sm text-muted-foreground">暂无已上板的近期日程。</p>}
        <div className="grid gap-4 sm:grid-cols-2">{dated.map((card, index) => {
          const catIdx = overview.categories.findIndex(item => item.id === card.category);
          const cat = catIdx >= 0 ? overview.categories[catIdx] : undefined;
          const isDragging = activeDrag?.payload.type === "card" && activeDrag.payload.card.id === card.id;
          const isOver = activeDrag?.overCard?.kind === "schedule" && activeDrag.overCard.index === index && !isDragging;
          return <article key={card.id} {...dragCardProps("schedule", datedIds, card, index)} {...tiltProps(!!activeDrag)}
            style={{ "--card-tint-rgb": categoryTintToken(cat?.color, Math.max(0, catIdx)) } as CSSProperties}
            className={cn("paper-card card-tint tilt-card grid cursor-grab gap-3 active:cursor-grabbing",
              isDragging && "border-dashed border-primary/45 opacity-35 shadow-none",
              isOver && "ring-2 ring-ring")}>
            <div className="flex flex-wrap items-center justify-between gap-1">
              <div className="flex items-center gap-1.5">
                <GripVertical className="size-3.5 shrink-0 cursor-grab text-muted-foreground" aria-hidden="true" />
                <Badge><CalendarDays className="size-3" />{dateRangeLabel(dateOf(card), card.linked_source?.end_at, overview.time_zone)}</Badge>
              </div>
              <div className="flex items-center gap-1">
                <Status value={card.status} />
                <Button variant="ghost" size="icon" aria-label={`标记完成 ${card.name}`} title="快捷标记完成" onClick={() => complete(card)}>
                  <CheckCircle2 className="size-3.5 text-primary" />
                </Button>
                <Button variant="ghost" size="icon" aria-label={`置顶 ${card.name}`} title="一键置顶到此刻聚焦" onClick={() => pin(card.id)}>
                  <Pin className="size-3.5 text-slate" />
                </Button>
              </div>
            </div>
            <h3 className="text-[15px] font-semibold">{card.name}</h3>
            {(card.next_actions?.[0] || card.goal) ? <p className="line-clamp-2 text-sm text-slate">{card.next_actions?.[0] || card.goal}</p> : null}
            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                <Badge><CategoryIcon icon={cat?.icon} categoryId={cat?.id || card.category} className="size-3" />{cat?.name || card.category}</Badge>
                {!!card.action_graph?.nodes?.length && <span className="inline-flex items-center gap-1 tabular-nums">
                  <GitBranch className="size-3" />已完成 {card.action_graph.nodes.filter(n => n.status === "done").length} · 共 {card.action_graph.nodes.length} 步
                </span>}
              </div>
              <Button variant="secondary" size="sm" onClick={() => open(card.id)}>进入协作 <ArrowRight className="size-3" /></Button>
            </div>
          </article>;
        })}</div>
      </section>
    </>}
    <section className="flow-section">
      <div className="flex items-center justify-between gap-2">
        <h2 className="section-title">{category === "@done" ? "已完成及归档" : "持续推进"}</h2>
        {ongoingList.length > 0 && <span className="text-xs text-muted-foreground">可拖动排序，或拖入上方置顶</span>}
      </div>
      {!ongoingList.length && <p className="text-sm text-muted-foreground">{query || status ? "没有符合筛选条件的行动卡。" : "暂无行动卡。"}</p>}
      <div className="grid gap-4 sm:grid-cols-2">{ongoingList.map((card, index) => {
        const catIdx = overview.categories.findIndex(item => item.id === card.category);
        const cat = catIdx >= 0 ? overview.categories[catIdx] : undefined;
        const isDragging = activeDrag?.payload.type === "card" && activeDrag.payload.card.id === card.id;
        const isOver = activeDrag?.overCard?.kind === "ongoing" && activeDrag.overCard.index === index && !isDragging;
        return <article key={card.id} {...dragCardProps("ongoing", ongoingIds, card, index)} {...tiltProps(!!activeDrag)}
          style={{ "--card-tint-rgb": categoryTintToken(cat?.color, Math.max(0, catIdx)) } as CSSProperties}
          className={cn("paper-card card-tint tilt-card grid cursor-grab gap-3 active:cursor-grabbing",
            isDragging && "border-dashed border-primary/45 opacity-35 shadow-none",
            isOver && "ring-2 ring-ring")}>
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <GripVertical className="size-3.5 shrink-0 cursor-grab text-muted-foreground" aria-hidden="true" />
              <Badge><CategoryIcon icon={cat?.icon} categoryId={cat?.id || card.category} className="size-3" />{cat?.name || card.category}</Badge>
            </div>
            <div className="flex items-center gap-1">
              <Status value={card.status} />
              {!closed(card) && <>
                <Button variant="ghost" size="icon" aria-label={`标记完成 ${card.name}`} title="快捷标记完成" onClick={() => complete(card)}>
                  <CheckCircle2 className="size-3.5 text-primary" />
                </Button>
                <Button variant="ghost" size="icon" aria-label={`置顶 ${card.name}`} title="一键置顶到此刻聚焦" onClick={() => pin(card.id)}>
                  <Pin className="size-3.5 text-slate" />
                </Button>
              </>}
            </div>
          </div>
          <h3 className="text-[15px] font-semibold">{card.name}</h3>
          {(card.completed?.at(-1) || card.goal) && <p className="line-clamp-2 text-sm text-slate">{card.completed?.at(-1) || card.goal}</p>}
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <div className="flex flex-wrap items-center gap-2.5 text-xs tabular-nums text-muted-foreground">
              {!!card.action_graph?.nodes?.length && <span className="inline-flex items-center gap-1">
                <GitBranch className="size-3" />{card.action_graph.nodes.filter(n => n.status === "done").length} 已完成 · 共 {card.action_graph.nodes.length} 步
              </span>}
              {!!card.attachments?.length && <span className="inline-flex items-center gap-1"><Paperclip className="size-3" />{card.attachments.length} 份</span>}
              {!!card.blockers?.length && <span className="inline-flex items-center gap-1 text-clay"><CircleAlert className="size-3" />{card.blockers.length} 卡点</span>}
            </div>
            <Button variant="ghost" size="sm" onClick={() => open(card.id)}>展开 <ArrowRight className="size-3" /></Button>
          </div>
        </article>;
      })}</div>
    </section>
  </section>;
}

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
    const result = await apiPost<{ id: string }>("/api/projects/upsert", {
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
    await apiPost("/api/tasks/complete", {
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
                <span className="text-muted-foreground">{source.imported || source.category
                  ? overview.categories.find(category => category.id === source.category)?.name || "工作台"
                  : source.local ? "本地" : source.cal_name || source.list_title || "Google"}</span>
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
