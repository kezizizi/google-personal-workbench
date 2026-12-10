import { useMemo, useState, type DragEvent } from "react";
import { Search } from "lucide-react";
import type { ScopeColumn, ScopeRow } from "@/lib/apiTypes";
import { Badge, Button, Checkbox, Input, Select } from "@/components/ui";

export const SCOPE_COLUMNS: { value: ScopeColumn; label: string; hint: string }[] = [
  { value: "collect", label: "采集并分析", hint: "保存消息，并发给模型提取事项" },
  { value: "archive_only", label: "仅归档", hint: "只保存在本机，不分析" },
  { value: "exclude", label: "不采集", hint: "不保存也不分析" },
];
const labelOf = (column: ScopeColumn) => SCOPE_COLUMNS.find(item => item.value === column)?.label ?? column;

type Props = {
  rows: ScopeRow[];
  placement: Record<string, ScopeColumn>;
  onMove: (ids: string[], column: ScopeColumn) => void;
};

/** 三列看板：会话平铺，不分类别。拖动、「移到…」菜单、批量移动三种方式改变归属。 */
export function ScopeBoard({ rows, placement, onMove }: Props) {
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [over, setOver] = useState<ScopeColumn>();
  const needle = query.trim().toLowerCase();
  const matches = (row: ScopeRow) => !needle || row.name.toLowerCase().includes(needle);
  const columns = useMemo(() => SCOPE_COLUMNS.map(column => {
    const all = rows.filter(row => placement[row.id] === column.value);
    return { ...column, all, shown: all.filter(matches) };
  }), [rows, placement, needle]); // eslint-disable-line react-hooks/exhaustive-deps

  const move = (ids: string[], column: ScopeColumn) => {
    onMove(ids, column);
    setSelected(current => new Set([...current].filter(id => !ids.includes(id))));
  };
  const toggle = (id: string, on: boolean) => setSelected(current => {
    const next = new Set(current);
    if (on) next.add(id); else next.delete(id);
    return next;
  });
  const drop = (event: DragEvent, column: ScopeColumn) => {
    event.preventDefault();
    setOver(undefined);
    const id = event.dataTransfer.getData("text/plain");
    if (!rows.some(row => row.id === id)) return;
    move(selected.has(id) ? [...selected] : [id], column);
  };

  return <div className="grid gap-3">
    <div className="flex flex-wrap items-center gap-2">
      <div className="relative min-w-0 flex-1 sm:max-w-xs">
        <Search aria-hidden="true" className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-ink-muted" />
        <Input aria-label="搜索会话" className="pl-8" placeholder="按会话名搜索" value={query} onChange={event => setQuery(event.target.value)} />
      </div>
      {selected.size > 0 && <div className="flex flex-wrap items-center gap-2" role="group" aria-label="批量移动">
        <span className="text-sm text-ink-secondary">已选 {selected.size} 个</span>
        <Select aria-label="把所选会话移到…" value="" onChange={event => {
          if (event.target.value) move([...selected], event.target.value as ScopeColumn);
        }}>
          <option value="">移到…</option>
          {SCOPE_COLUMNS.map(column => <option key={column.value} value={column.value}>{column.label}</option>)}
        </Select>
        <Button size="sm" variant="ghost" onClick={() => setSelected(new Set())}>清除选择</Button>
      </div>}
    </div>

    <div className="grid gap-3 lg:grid-cols-3">
      {columns.map(column => <section key={column.value} aria-label={column.label}
        onDragOver={event => { event.preventDefault(); setOver(column.value); }}
        onDragLeave={() => setOver(current => current === column.value ? undefined : current)}
        onDrop={event => drop(event, column.value)}
        className={`grid min-w-0 content-start gap-2 rounded-lg border p-2.5 ${over === column.value ? "border-primary bg-primary-soft" : "border-hairline bg-canvas"}`}>
        <header className="flex items-start justify-between gap-2 px-0.5">
          <div className="min-w-0">
            <h4 className="text-sm font-semibold">{column.label} <span data-testid={`count-${column.value}`} className="tabular-nums text-ink-muted">
              {needle ? `${column.shown.length}/${column.all.length}` : column.all.length}</span></h4>
            <p className="text-xs text-ink-muted">{column.hint}</p>
          </div>
          {column.shown.length > 0 && <Button size="sm" variant="ghost" aria-label={`全选「${column.label}」里显示的会话`}
            onClick={() => setSelected(current => new Set([...current, ...column.shown.map(row => row.id)]))}>全选</Button>}
        </header>
        <ul className="grid max-h-80 content-start gap-1.5 overflow-auto lg:max-h-[55vh]">
          {!column.shown.length && <li className="px-1 py-3 text-xs text-ink-muted">{needle ? "没有符合搜索的会话。" : "这一列还没有会话。"}</li>}
          {column.shown.map(row => <li key={row.id} draggable data-session={row.id}
            onDragStart={event => { event.dataTransfer.setData("text/plain", row.id); event.dataTransfer.effectAllowed = "move"; }}
            className="grid cursor-grab gap-1.5 rounded-md border border-hairline bg-card p-2.5 active:cursor-grabbing">
            <div className="flex items-start justify-between gap-2">
              <Checkbox checked={selected.has(row.id)} onChange={on => toggle(row.id, on)} label={row.name} />
              <Badge tone="neutral" className="shrink-0">{row.kind === "group" ? "群聊" : "私聊"}</Badge>
            </div>
            <p className="pl-6 text-xs text-ink-secondary">{row.reason}</p>
            <div className="flex flex-wrap items-center justify-between gap-2 pl-6">
              <p className="text-xs text-ink-muted tabular-nums">最近活跃 {row.last_active}{row.message_count == null ? "" : ` · ${row.message_count} 条`}</p>
              <Select className="w-28 shrink-0" aria-label={`移动「${row.name}」`} value="" onChange={event => {
                if (event.target.value) move([row.id], event.target.value as ScopeColumn);
              }}>
                <option value="">移到…</option>
                {SCOPE_COLUMNS.filter(item => item.value !== column.value)
                  .map(item => <option key={item.value} value={item.value}>{labelOf(item.value)}</option>)}
              </Select>
            </div>
          </li>)}
        </ul>
      </section>)}
    </div>
  </div>;
}
