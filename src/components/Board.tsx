import { useState } from "react";
import { ArrowDown, ArrowRight, ArrowUp, CalendarDays, ChevronDown, CircleAlert, Pin, Plus, UserRound } from "lucide-react";
import { apiPost } from "@/lib/api";
import { cardStates, dateLabel, dateOf, type Overview, type Project, type Source } from "@/lib/model";
import { Badge, Button, Select } from "./ui/controls";
import { Notice, Status, useAction } from "./shared";

interface BoardProps {
  overview: Overview; pins: string[]; ordering: string[]; category: string; status: string; query: string;
  unpin: (id: string) => void;
  open: (id: string, dispatch?: boolean) => void; newCard: () => void; createSchedule: () => void;
  editSource: (source: Source) => void; move: (kind: "pins" | "schedule", ids: string[], index: number, offset: number) => void;
}
const closed = (card: Project) => ["done", "archived", "deprecated"].includes(card.status);
function ordered(cards: Project[], order: string[]) {
  const byId = new Map(cards.map(card => [card.id, card]));
  const first = order.flatMap(id => byId.has(id) ? [byId.get(id)!] : []);
  return [...first, ...cards.filter(card => !order.includes(card.id))];
}
function Reorder({ index, length, move }: { index: number; length: number; move: (offset: number) => void }) {
  return <span className="flex shrink-0">
    <Button variant="ghost" size="icon" aria-label="上移" disabled={!index} onClick={() => move(-1)}><ArrowUp className="size-4" /></Button>
    <Button variant="ghost" size="icon" aria-label="下移" disabled={index === length - 1} onClick={() => move(1)}><ArrowDown className="size-4" /></Button>
  </span>;
}
export function Board({ overview, pins, ordering, category, status, query, open, newCard, unpin, move }: BoardProps) {
  const projects = overview.projects.filter(card => {
    const matches = category === "@done" ? closed(card) :
      !closed(card) && (category === "@all" || card.category === category);
    return matches && (!status || card.status === status) && [card.name, card.goal, card.background, ...(card.completed || []), ...(card.owners || []), ...(card.next_actions || [])]
      .filter(Boolean).join(" ").toLocaleLowerCase().includes(query.trim().toLocaleLowerCase());
  });
  const activePins = ordered(projects.filter(card => pins.includes(card.id) && !closed(card)), pins).slice(0, 3);
  const remainder = projects.filter(card => !activePins.includes(card));
  const dated = ordered(remainder.filter(card => dateOf(card)).sort((a, b) => dateOf(a).localeCompare(dateOf(b))), ordering);
  const ongoing = remainder.filter(card => !dateOf(card));
  return <section className="grid min-w-0 content-start gap-7">
    {category !== "@done" && <>
      <section className="flow-section">
        <h2 className="section-title">此刻聚焦</h2>
        {activePins.map((card, index) => {
          const nodes = card.action_graph?.nodes || [];
          const step = nodes.find(node => node.status === "in_progress") || nodes.find(node => node.status !== "done");
          const blocker = step?.blocker || card.blockers?.[0];
          return <article key={card.id} className="paper-card grid gap-4 sm:gap-5">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-[17px] font-semibold leading-snug">{card.name}</h3>
              <Status value={card.status} />
              {dateOf(card) && <Badge>{dateLabel(dateOf(card))}{card.linked_source?.location && ` · ${card.linked_source.location}`}</Badge>}
              <div className="ml-auto flex items-center">
                <Button variant="secondary" size="sm" aria-label={`取消置顶 ${card.name}`} onClick={() => unpin(card.id)}>
                  <Pin className="size-3" />已置顶
                </Button>
                <Reorder index={index} length={activePins.length} move={delta => move("pins", activePins.map(p => p.id), index, delta)} />
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2 rounded-node bg-secondary p-4 text-sm">
              <Badge className="rounded-input bg-primary text-primary-foreground">当前焦点</Badge>
              <span className="min-w-0 flex-1 break-words">{step ? `${step.owner === "human" ? "人" : step.agents?.join("、") || "助手"} · ${step.text}` : card.next_actions?.[0] || "尚未安排下一步"}</span>
              {step && <span className="flex items-center gap-2 text-xs tabular-nums text-slate">
                <span aria-hidden="true" className="flex gap-1">{nodes.slice(0, 8).map(node => <i key={node.id} className={`size-1.5 rounded-pill ${node === step || node.status === "done" ? "bg-primary" : "bg-ring/20"}`} />)}</span>
                第 {nodes.indexOf(step) + 1} 步 · 共 {nodes.length} 步
              </span>}
            </div>
            {blocker && <div className="flex items-center gap-2 rounded-input bg-clay-soft px-3 py-2 text-sm text-clay"><CircleAlert className="size-4 shrink-0" />卡点 · {blocker}</div>}
            <div className="flex flex-wrap items-center gap-2">
              {card.owners?.filter(Boolean).length ? <span className="inline-flex items-center gap-2 text-sm text-slate"><UserRound className="size-4" />{card.owners.filter(Boolean).join("、")}</span> : null}
              <Button className="ml-auto" variant="ghost" onClick={() => open(card.id, true)}>派单</Button>
              <Button onClick={() => open(card.id)}>进入编排 <ArrowRight className="size-4" /></Button>
            </div>
          </article>;
        })}
        {!activePins.length && <div className="paper-card flex items-center justify-between gap-2"><p className="text-sm text-slate">{status || query ? "没有符合筛选条件的置顶卡。" : "在行动卡内置顶，随时查看当前焦点。"}</p>
          {!overview.projects.length && <Button onClick={newCard}><Plus className="size-4" />新建行动卡</Button>}</div>}
      </section>
      <section className="flow-section">
        <h2 className="section-title">近期日程事务</h2>
        {!dated.length && <p className="text-sm text-muted-foreground">暂无已上板的近期日程。</p>}
        <div className="grid gap-4 sm:grid-cols-2">{dated.map((card, index) => <article className="paper-card grid gap-3" key={card.id}>
          <div className="flex flex-wrap items-center justify-between gap-1"><Badge><CalendarDays className="size-3" />{dateLabel(dateOf(card))}</Badge><Status value={card.status} /></div>
          <h3 className="text-[15px] font-semibold">{card.name}</h3>
          {(card.owners?.filter(Boolean).length || card.next_actions?.length) ? <p className="text-sm text-slate">{[card.owners?.filter(Boolean).join("、"), card.next_actions?.[0]].filter(Boolean).join(" · ")}</p> : null}
          <div className="flex items-center justify-between gap-1">
            <Reorder index={index} length={dated.length} move={delta => move("schedule", dated.map(p => p.id), index, delta)} />
            <Button variant="secondary" size="sm" onClick={() => open(card.id)}>进入协作 <ArrowRight className="size-3" /></Button>
          </div>
        </article>)}</div>
      </section>
    </>}
    <section className="flow-section">
      <h2 className="section-title">{category === "@done" ? "已完成及归档" : "持续推进"}</h2>
      {!(category === "@done" ? projects : ongoing).length && <p className="text-sm text-muted-foreground">{query || status ? "没有符合筛选条件的行动卡。" : "暂无行动卡。"}</p>}
      <div className="grid gap-4 sm:grid-cols-2">{(category === "@done" ? projects : ongoing).map(card => <article key={card.id} className="paper-card grid gap-3">
        <div className="flex items-center justify-between gap-2"><Badge>{overview.categories.find(item => item.id === card.category)?.name || card.category}</Badge><Status value={card.status} /></div>
        <h3 className="text-[15px] font-semibold">{card.name}</h3>
        {(card.completed?.at(-1) || card.goal) && <p className="line-clamp-2 text-sm text-slate">{card.completed?.at(-1) || card.goal}</p>}
        <Button className="justify-self-end" variant="ghost" size="sm" onClick={() => open(card.id)}>展开 <ArrowRight className="size-3" /></Button>
      </article>)}</div>
    </section>
  </section>;
}

export function Inbox({ overview, open, createSchedule, editSource, refresh }: Pick<BoardProps, "overview" | "open" | "createSchedule" | "editSource"> & { refresh: () => Promise<void> }) {
  const [expanded, setExpanded] = useState(false);
  const [status, setStatus] = useState("");
  const action = useAction();
  const sources: Source[] = [...overview.calendar_events.map(source => ({ ...source, kind: "event" as const })),
    ...overview.tasks.items.map(source => ({ ...source, kind: "task" as const }))];
  const localStatuses = [...new Set(sources.filter(source => source.local).map(source => source.status || "pending"))];
  const visible = sources.filter(source => !status || (source.local && (source.status || "pending") === status));
  const pending = visible.filter(source => !source.bound_project_id);
  const bound = visible.filter(source => source.bound_project_id);
  const promote = (source: Source) => action.run(async () => {
    const result = await apiPost<{ id: string }>("/api/projects/upsert", {
      action: "create_from_source", kind: source.kind, item_id: source.id, local: source.local === true,
      container_id: source.local ? "local" : source.cal_id || source.list_id,
      source_name: source.cal_name || source.list_title, summary: source.summary,
      due_at: source.raw_start || source.sort_ts || source.due_date || source.date,
      end_at: source.raw_end || source.end_at, location: source.location, notes: source.description || source.notes,
    });
    await refresh();
    open(result.id);
  });
  return <section className="paper-panel grid gap-4">
    <header className="flex flex-wrap items-center gap-2"><h2 className="section-title">待处理日程与待办</h2><Badge tone="clay">{pending.length} 项未上板</Badge>
      <Button variant="secondary" size="sm" onClick={createSchedule}><Plus className="size-3" />新建日程</Button></header>
    <Select className="justify-self-start" aria-label="本地日程状态" value={status} onChange={event => setStatus(event.target.value)}>
      <option value="">全部日程状态</option>
      {[...new Set([...localStatuses, ...(status ? [status] : [])])].map(value => <option key={value} value={value}>{cardStates[value] || value}</option>)}
    </Select>
    {action.error && <Notice error>{action.error}</Notice>}
    {!pending.length && <Notice>{status ? "没有符合状态筛选的待处理本地日程。" : "暂无待处理的日程与待办。"}</Notice>}
    {pending.map(source => <article key={`${source.kind}:${source.id}`} className="flex items-center gap-2 rounded-node bg-secondary p-4">
      <div className="min-w-0 flex-1">
        <Button variant="ghost" className="h-auto w-full justify-start whitespace-normal p-0 text-left hover:bg-transparent" onClick={() => editSource(source)}>
          <span>{[dateLabel(source.raw_start || source.sort_ts || source.due_date || source.date), source.summary].filter(Boolean).join(" · ")}</span>
        </Button>
        <Badge>{source.local ? "本地日程" : source.kind === "task" ? "Google Tasks" : "Google 日历"}</Badge>
        {source.local && <Status value={source.status || "pending"} />}
      </div>
      <Button size="sm" className="bg-popover text-foreground hover:bg-accent" disabled={action.busy} onClick={() => void promote(source)}>上板</Button>
    </article>)}
    <Button className="w-full" variant="secondary" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>已上板日程 · {bound.length} 项 <ChevronDown className="size-4" /></Button>
    {expanded && (bound.length ? bound.map(source => <Button key={`${source.kind}:${source.id}`} variant="ghost" onClick={() => open(source.bound_project_id!)}>{source.summary}<ArrowRight className="size-4" /></Button>) : <Notice>暂无已上板日程。</Notice>)}
  </section>;
}
