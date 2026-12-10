import { useCallback, useEffect, useState } from "react";
import type { DispatchPreference, PreferenceScope } from "@/lib/apiTypes";
import { api } from "@/lib/api";
import type { Setup } from "@/lib/model";
import { Badge, Button, Select, Switch, Textarea } from "@/components/ui";
import { Field, Notice, useAction } from "./shared";
import { assistantOptions } from "./SetupControls";

const kindNames: Record<PreferenceScope["kind"], string> = { global: "全局", category: "分类", agent: "执行助手" };
export const scopeLabel = (scope: PreferenceScope) => kindNames[scope.kind] + (scope.value ? `·${scope.value}` : "");

/** 选范围：全局 / 某个分类 / 某个执行助手。 */
export function ScopePicker({ scope, categories, agents, onChange }: {
  scope: PreferenceScope; categories: string[]; agents: string[]; onChange: (scope: PreferenceScope) => void;
}) {
  const options = scope.kind === "category" ? categories : agents;
  return <div className="flex flex-wrap gap-2">
    <Select aria-label="偏好范围" value={scope.kind} className="w-auto"
      onChange={event => onChange({ kind: event.target.value as PreferenceScope["kind"], value: "" })}>
      {Object.entries(kindNames).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
    </Select>
    {scope.kind !== "global" && <Select aria-label={scope.kind === "category" ? "分类" : "执行助手"} value={scope.value} className="w-auto"
      onChange={event => onChange({ ...scope, value: event.target.value })}>
      <option value="">请选择</option>
      {options.map(name => <option key={name} value={name}>{name}</option>)}
      {scope.value && !options.includes(scope.value) && <option value={scope.value}>{scope.value}（当前值）</option>}
    </Select>}
  </div>;
}

/** 设置页的派单偏好管理：范围、内容、依据、启用、使用次数，可新增、修改、删除。 */
export function DispatchPreferencesPanel({ setup }: { setup?: Setup }) {
  const [rows, setRows] = useState<DispatchPreference[]>();
  const [categories, setCategories] = useState<string[]>([]);
  const [drafts, setDrafts] = useState<Record<string, { scope: PreferenceScope; content: string }>>({});
  const [fresh, setFresh] = useState<{ scope: PreferenceScope; content: string }>({ scope: { kind: "global", value: "" }, content: "" });
  const load = useAction();
  const action = useAction();
  const agents = Object.keys(assistantOptions(setup));

  const reload = useCallback(async () => {
    const [list, overview] = await Promise.all([api.dispatchPreferences(), api.overview()]);
    setRows(list.preferences);
    setCategories(overview.categories.map(category => category.name));
  }, []);
  useEffect(() => { void load.run(reload); }, [reload]);

  const draftOf = (row: DispatchPreference) => drafts[row.id] || { scope: row.scope, content: row.content };
  const save = (body: Parameters<typeof api.saveDispatchPreference>[0]) => action.run(async () => {
    await api.saveDispatchPreference(body);
    await reload();
  });
  const dirty = (row: DispatchPreference) => {
    const draft = draftOf(row);
    return draft.content !== row.content || draft.scope.kind !== row.scope.kind || draft.scope.value !== row.scope.value;
  };
  const invalid = (draft: { scope: PreferenceScope; content: string }) =>
    !draft.content.trim() || (draft.scope.kind !== "global" && !draft.scope.value);

  return <div className="grid gap-3">
    <p className="text-xs leading-relaxed text-muted-foreground">
      这里的偏好会按范围写进每次派单的提示词，也供模型润色措辞时参考。每累计 10 次派单结束，收件箱会提醒你回顾一次，给出新的偏好建议。
    </p>
    {(load.error || action.error) && <Notice error>{load.error || action.error}</Notice>}
    {rows && !rows.length && <Notice>还没有派单偏好。可以在下面新增，或等收件箱里的派单回顾给出建议。</Notice>}
    {!rows && !load.error && <Notice>正在读取派单偏好…</Notice>}
    {rows?.map(row => {
      const draft = draftOf(row);
      return <article key={row.id} aria-label={`派单偏好：${row.content}`} className="grid gap-2 rounded-md border border-hairline bg-card p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge>{scopeLabel(row.scope)}</Badge>
            <span className="text-xs text-muted-foreground">已使用 {row.use_count} 次</span>
          </div>
          <Switch checked={row.enabled} disabled={action.busy} label="启用"
            onCheckedChange={checked => void save({ action: "update", id: row.id, expected_revision: row.revision, enabled: checked })} />
        </div>
        <ScopePicker scope={draft.scope} categories={categories} agents={agents}
          onChange={scope => setDrafts(current => ({ ...current, [row.id]: { ...draft, scope } }))} />
        <Textarea rows={2} aria-label="偏好内容" value={draft.content}
          onChange={event => setDrafts(current => ({ ...current, [row.id]: { ...draft, content: event.target.value } }))} />
        {row.evidence && <p className="text-xs text-muted-foreground">依据：{row.evidence}</p>}
        <div className="flex flex-wrap gap-2">
          <Button size="sm" disabled={action.busy || !dirty(row) || invalid(draft)}
            onClick={() => void save({ action: "update", id: row.id, expected_revision: row.revision, scope: draft.scope, content: draft.content })
              .then(() => setDrafts(({ [row.id]: _gone, ...rest }) => rest))}>保存修改</Button>
          <Button size="sm" variant="secondary" disabled={action.busy}
            onClick={() => void save({ action: "delete", id: row.id, expected_revision: row.revision })}>删除</Button>
        </div>
      </article>;
    })}
    <section className="grid gap-2 rounded-md border border-hairline bg-secondary/70 p-3" aria-label="新增派单偏好">
      <h3 className="text-sm font-semibold">新增偏好</h3>
      <Field label="范围"><ScopePicker scope={fresh.scope} categories={categories} agents={agents} onChange={scope => setFresh({ ...fresh, scope })} /></Field>
      <Field label="内容"><Textarea rows={2} aria-label="新偏好内容" placeholder="例如：动手前先给出方案，等我确认" value={fresh.content}
        onChange={event => setFresh({ ...fresh, content: event.target.value })} /></Field>
      <Button className="justify-self-start" disabled={action.busy || invalid(fresh)}
        onClick={() => void save({ action: "create", scope: fresh.scope, content: fresh.content })
          .then(() => setFresh({ scope: { kind: "global", value: "" }, content: "" }))}>添加偏好</Button>
    </section>
  </div>;
}
