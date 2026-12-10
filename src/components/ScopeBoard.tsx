import { useMemo, useState, type DragEvent } from "react";
import { Search } from "lucide-react";
import type { ScopeColumn, ScopeRow } from "@/lib/apiTypes";
import { Badge, Button, Checkbox, Input } from "@/components/ui";

export const SCOPE_COLUMNS: { value: ScopeColumn; label: string; hint: string }[] = [
  { value: "collect", label: "采集并分析", hint: "保存消息，并发给模型提取事项" },
  { value: "archive_only", label: "仅归档", hint: "只保存在本机，不分析" },
  { value: "exclude", label: "不采集", hint: "不保存也不分析" },
];

type Props = {
  rows: ScopeRow[];
  placement: Record<string, ScopeColumn | "pending">;
  onMove: (ids: string[], column: ScopeColumn) => void;
  onRemove?: (id: string) => void;
};

/** 三列看板：会话平铺，不分类别。只靠拖动改变归属；勾选多个后拖动其中一个即可一起移动。 */
export function ScopeBoard({ rows, placement, onMove, onRemove }: Props) {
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
      {selected.size > 0 && <div className="flex items-center gap-2">
        <span className="text-sm text-ink-secondary">已选 {selected.size} 个，拖动其中任意一个即可一起移动</span>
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
        <ul className="grid max-h-80 content-start gap-1.5 overflow-auto lg:max-h-[68vh]">
          {!column.shown.length && <li className="px-1 py-3 text-xs text-ink-muted">{needle ? "没有符合搜索的会话。" : "这一列还没有会话。"}</li>}
          {column.shown.map(row => <li key={row.id} draggable data-session={row.id}
            onDragStart={event => { event.dataTransfer.setData("text/plain", row.id); event.dataTransfer.effectAllowed = "move"; }}
            className="grid cursor-grab gap-0.5 rounded-md border border-hairline bg-card px-2.5 py-1.5 active:cursor-grabbing">
            <div className="flex items-center justify-between gap-2">
              <Checkbox checked={selected.has(row.id)} onChange={on => toggle(row.id, on)} label={row.name} />
              <div className="flex shrink-0 items-center gap-1">
                <Badge tone="neutral">{row.kind === "group" ? "群聊" : "私聊"}</Badge>
                {onRemove && <Button size="sm" variant="ghost" className="min-h-0 h-auto px-1.5 py-0.5 text-xs text-ink-muted"
                  aria-label={`移除 ${row.name}`} title="从这条规则的命中里排除，改为「待确认」"
                  onClick={() => onRemove(row.id)}>移除</Button>}
              </div>
            </div>
            <p className="truncate pl-6 text-xs text-ink-secondary" title={`${row.reason} · 最近活跃 ${row.last_active}${row.message_count == null ? "" : ` · ${row.message_count} 条`}`}>
              {row.reason}<span className="text-ink-muted tabular-nums"> · {row.last_active.slice(5)}{row.message_count == null ? "" : ` · ${row.message_count} 条`}</span></p>
          </li>)}
        </ul>
      </section>)}
    </div>
  </div>;
}
