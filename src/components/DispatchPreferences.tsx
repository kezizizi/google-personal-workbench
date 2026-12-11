import { useCallback, useEffect, useState } from "react";
import type { DispatchPreference, PreferenceScope } from "@/lib/apiTypes";
import { api } from "@/lib/api";
import type { Setup } from "@/lib/model";
import { Badge, Button, Select, Switch, Textarea } from "@/components/ui";
import { Field, Notice, useAction } from "./shared";
import { assistantOptions } from "./SetupControls";

export const kindNames: Record<PreferenceScope["kind"], string> = {
  global: "全局",
  category: "分类",
  task_type: "任务类型",
  agent: "执行助手",
};
export const taskTypeOptions = ["工程实现", "文案与统筹", "检索与取证", "整理与批处理", "审校与第二意见"];

export const scopeLabel = (scope: PreferenceScope) => kindNames[scope.kind] + (scope.value ? `·${scope.value}` : "");

/** 选范围：全局 / 某个分类 / 某个任务类型 / 某个执行助手。 */
export function ScopePicker({ scope, categories, agents, onChange }: {
  scope: PreferenceScope; categories: string[]; agents: string[]; onChange: (scope: PreferenceScope) => void;
}) {
  const options = scope.kind === "category" ? categories : scope.kind === "task_type" ? taskTypeOptions : agents;
  return <div className="flex flex-wrap gap-2">
    <Select aria-label="偏好范围" value={scope.kind} className="w-auto"
      onChange={event => onChange({ kind: event.target.value as PreferenceScope["kind"], value: "" })}>
      {Object.entries(kindNames).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
    </Select>
    {scope.kind !== "global" && <Select aria-label={kindNames[scope.kind]} value={scope.value} className="w-auto"
      onChange={event => onChange({ ...scope, value: event.target.value })}>
      <option value="">请选择</option>
      {options.map(name => <option key={name} value={name}>{name}</option>)}
      {scope.value && !options.includes(scope.value) && <option value={scope.value}>{scope.value}</option>}
    </Select>}
  </div>;
}

type Draft = { scope: PreferenceScope; content: string; default_agent: string };

/** 设置页的派单偏好管理：范围（含任务类型）、默认交给、内容、依据、启用、使用次数，可新增、修改、删除。 */
export function DispatchPreferencesPanel({ setup }: { setup?: Setup }) {
  const [rows, setRows] = useState<DispatchPreference[]>();
  const [categories, setCategories] = useState<string[]>([]);
  const [legacyMemory, setLegacyMemory] = useState<{ content: string; dismissed?: boolean }>();
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [fresh, setFresh] = useState<Draft>({ scope: { kind: "global", value: "" }, content: "", default_agent: "" });
  const load = useAction();
  const action = useAction();
  const agents = Object.keys(assistantOptions(setup));

  const reload = useCallback(async () => {
    const [list, overview, mem] = await Promise.all([
      api.dispatchPreferences(),
      api.overview(),
      api.memory().catch(() => ({ content: "", dismissed: true })),
    ]);
    setRows(list.preferences);
    setCategories(overview.categories.map(category => category.name));
    setLegacyMemory(mem);
  }, []);
  useEffect(() => { void load.run(reload); }, [reload]);

  const draftOf = (row: DispatchPreference): Draft =>
    drafts[row.id] || { scope: row.scope, content: row.content, default_agent: row.default_agent || "" };
  const save = (body: Parameters<typeof api.saveDispatchPreference>[0]) => action.run(async () => {
    await api.saveDispatchPreference(body);
    await reload();
  });
  const dirty = (row: DispatchPreference) => {
    const draft = draftOf(row);
    return draft.content !== row.content
      || draft.default_agent !== (row.default_agent || "")
      || draft.scope.kind !== row.scope.kind
      || draft.scope.value !== row.scope.value;
  };
  const invalid = (draft: Draft) =>
    (!draft.content.trim() && !draft.default_agent) || (draft.scope.kind !== "global" && !draft.scope.value);

  const showLegacyMemory = !!legacyMemory?.content.trim() && !legacyMemory.dismissed;

  return <div className="grid gap-3">
    {showLegacyMemory && <details className="grid gap-2 rounded-md border border-hairline bg-secondary/70 p-3">
      <summary className="cursor-pointer text-sm font-medium text-foreground">旧记忆（只读，可复制）</summary>
      <p className="mt-2 text-xs text-muted-foreground">原“个人记忆”页面已合并，原有内容保留在文件中不再使用。需要时可复制为下方派单偏好或身份档案。</p>
      <Textarea readOnly rows={5} className="mt-1 bg-card" aria-label="旧记忆内容" value={legacyMemory?.content || ""} />
      <Button size="sm" variant="secondary" className="justify-self-start" disabled={action.busy}
        onClick={() => void action.run(async () => {
          await api.dismissLegacyMemory();
          setLegacyMemory(cur => cur ? { ...cur, dismissed: true } : cur);
        })}>已处理，不再显示</Button>
    </details>}
    <p className="text-xs leading-relaxed text-muted-foreground">
      这里的偏好会按范围写进派单提示词，并可在派单时自动预选“默认交给”的助手。每累计 10 次派单结束，收件箱会提醒你回顾一次，给出新的偏好建议。
    </p>
    {(load.error || action.error) && <Notice error>{load.error || action.error}</Notice>}
    {rows && !rows.length && <Notice>还没有派单偏好。可以在下面新增，或等收件箱里的派单回顾给出建议。</Notice>}
    {!rows && !load.error && <Notice>正在读取派单偏好…</Notice>}
    {rows?.map(row => {
      const draft = draftOf(row);
      return <article key={row.id} aria-label={`派单偏好：${row.content || row.default_agent || scopeLabel(row.scope)}`} className="grid gap-2 rounded-md border border-hairline bg-card p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge>{scopeLabel(row.scope)}</Badge>
            {row.default_agent && <Badge tone="info">默认交给 · {row.default_agent}</Badge>}
            <span className="text-xs text-muted-foreground">已使用 {row.use_count} 次</span>
          </div>
          <Switch checked={row.enabled} disabled={action.busy} label="启用"
            onCheckedChange={checked => void save({ action: "update", id: row.id, expected_revision: row.revision, enabled: checked })} />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <ScopePicker scope={draft.scope} categories={categories} agents={agents}
            onChange={scope => setDrafts(current => ({ ...current, [row.id]: { ...draft, scope } }))} />
          <Select aria-label="默认交给" value={draft.default_agent} className="w-auto"
            onChange={event => setDrafts(current => ({ ...current, [row.id]: { ...draft, default_agent: event.target.value } }))}>
            <option value="">默认交给：不指定</option>
            {agents.map(name => <option key={name} value={name}>默认交给：{name}</option>)}
          </Select>
        </div>
        <Textarea rows={2} aria-label="偏好内容" placeholder="可选：补充派单要求（若已选默认交给可留空）" value={draft.content}
          onChange={event => setDrafts(current => ({ ...current, [row.id]: { ...draft, content: event.target.value } }))} />
        {row.evidence && <p className="text-xs text-muted-foreground">依据：{row.evidence}</p>}
        <div className="flex flex-wrap gap-2">
          <Button size="sm" disabled={action.busy || !dirty(row) || invalid(draft)}
            onClick={() => void save({
              action: "update", id: row.id, expected_revision: row.revision,
              scope: draft.scope, content: draft.content, default_agent: draft.default_agent,
            }).then(() => setDrafts(({ [row.id]: _gone, ...rest }) => rest))}>保存修改</Button>
          <Button size="sm" variant="secondary" disabled={action.busy}
            onClick={() => void save({ action: "delete", id: row.id, expected_revision: row.revision })}>删除</Button>
        </div>
      </article>;
    })}
    <section className="grid gap-2 rounded-md border border-hairline bg-secondary/70 p-3" aria-label="新增派单偏好">
      <h3 className="text-sm font-semibold">新增偏好</h3>
      <Field label="范围"><ScopePicker scope={fresh.scope} categories={categories} agents={agents} onChange={scope => setFresh({ ...fresh, scope })} /></Field>
      <Field label="默认交给（可选）"><Select aria-label="新偏好默认交给" value={fresh.default_agent} className="w-auto"
        onChange={event => setFresh({ ...fresh, default_agent: event.target.value })}>
        <option value="">不指定</option>
        {agents.map(name => <option key={name} value={name}>{name}</option>)}
      </Select></Field>
      <Field label="内容（可选）"><Textarea rows={2} aria-label="新偏好内容" placeholder="例如：动手前先给出方案，等我确认（已选默认交给时可留空）" value={fresh.content}
        onChange={event => setFresh({ ...fresh, content: event.target.value })} /></Field>
      <Button className="justify-self-start" disabled={action.busy || invalid(fresh)}
        onClick={() => void save({
          action: "create", scope: fresh.scope, content: fresh.content, default_agent: fresh.default_agent,
        }).then(() => setFresh({ scope: { kind: "global", value: "" }, content: "", default_agent: "" }))}>添加偏好</Button>
    </section>
  </div>;
}
