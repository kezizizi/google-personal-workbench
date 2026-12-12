import { useCallback, useEffect, useState } from "react";
import type { DispatchPreference, PreferenceScope } from "@/lib/apiTypes";
import { api } from "@/lib/api";
import type { Setup } from "@/lib/model";
import { scopeLabel } from "./DispatchPreferences";
import { assistantOptions } from "./SetupControls";
import { useAction } from "./shared";
import { NextButton, NextDisclosure, NextEmpty, NextSelect, NextSwitch } from "./next-ui";
import { Pill, ReasonButton, SettingsField, SettingsNotice, SettingsSection } from "./NextSettingsParts";

const kindNames: Record<PreferenceScope["kind"], string> = { global: "全局", category: "分类", task_type: "任务类型", agent: "执行助手" };
const taskTypes = ["工程实现", "文案与统筹", "检索与取证", "整理与批处理", "审校与第二意见"];
type Draft = { scope: PreferenceScope; content: string; default_agent: string };
const blank: Draft = { scope: { kind: "global", value: "" }, content: "", default_agent: "" };

function ScopeSelect({ scope, categories, agents, onChange }: { scope: PreferenceScope; categories: string[]; agents: string[]; onChange: (scope: PreferenceScope) => void }) {
  const list = scope.kind === "category" ? categories : scope.kind === "task_type" ? taskTypes : agents;
  return <div className="next-settings-row">
    <NextSelect aria-label="偏好范围" value={scope.kind} onChange={event => onChange({ kind: event.target.value as PreferenceScope["kind"], value: "" })}>
      {Object.entries(kindNames).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</NextSelect>
    {scope.kind !== "global" && <NextSelect aria-label={kindNames[scope.kind]} value={scope.value} onChange={event => onChange({ ...scope, value: event.target.value })}>
      <option value="">请选择</option>{list.map(name => <option key={name} value={name}>{name}</option>)}
      {scope.value && !list.includes(scope.value) && <option value={scope.value}>{scope.value}</option>}</NextSelect>}
  </div>;
}

export function NextSettingsPreferences({ setup }: { setup?: Setup }) {
  const [rows, setRows] = useState<DispatchPreference[]>();
  const [categories, setCategories] = useState<string[]>([]);
  const [legacyMemory, setLegacyMemory] = useState<{ content: string; dismissed?: boolean }>();
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [fresh, setFresh] = useState<Draft>(blank);
  const load = useAction();
  const action = useAction();
  const agents = Object.keys(assistantOptions(setup));
  const reload = useCallback(async () => {
    const [list, overview, mem] = await Promise.all([api.dispatchPreferences(), api.overview(), api.memory().catch(() => ({ content: "", dismissed: true }))]);
    setRows(list.preferences); setCategories(overview.categories.map(c => c.name)); setLegacyMemory(mem);
  }, []);
  useEffect(() => { void load.run(reload); }, [reload]); // eslint-disable-line react-hooks/exhaustive-deps
  const draftOf = (row: DispatchPreference): Draft => drafts[row.id] || { scope: row.scope, content: row.content, default_agent: row.default_agent || "" };
  /** 返回是否保存成功：失败（如 409）时调用方不能清掉用户的草稿。 */
  const save = async (body: Parameters<typeof api.saveDispatchPreference>[0]) => {
    let ok = false;
    await action.run(async () => { await api.saveDispatchPreference(body); ok = true; await reload(); });
    return ok;
  };
  const dirty = (row: DispatchPreference) => { const d = draftOf(row);
    return d.content !== row.content || d.default_agent !== (row.default_agent || "") || d.scope.kind !== row.scope.kind || d.scope.value !== row.scope.value; };
  const invalidReason = (d: Draft) => !d.content.trim() && !d.default_agent ? "内容和「默认交给」不能同时为空"
    : d.scope.kind !== "global" && !d.scope.value ? "先选择范围里的具体项" : undefined;
  const showMemory = !!legacyMemory?.content.trim() && !legacyMemory.dismissed;

  return <div className="next-settings-stack">
    {showMemory && <NextDisclosure title="旧记忆（只读，可复制）" data-feature="SETTINGS-06.01">
      <p className="next-settings-hint">原“个人记忆”页面已合并，原有内容保留在文件中不再使用。需要时可复制为下方派单偏好或身份档案。</p>
      <textarea readOnly rows={5} className="next-field-textarea" aria-label="旧记忆内容" value={legacyMemory?.content || ""} />
      <NextButton size="sm" className="justify-self-start" disabled={action.busy} onClick={() => void action.run(async () => {
        await api.dismissLegacyMemory(); setLegacyMemory(cur => cur ? { ...cur, dismissed: true } : cur); })}>已处理，不再显示</NextButton>
    </NextDisclosure>}
    <p className="next-settings-hint">这里的偏好会按范围写进派单提示词，并可在派单时自动预选“默认交给”的助手。每累计 10 次派单结束，收件箱会提醒你回顾一次，给出新的偏好建议。</p>
    <SettingsNotice error={load.error || action.error} />
    {rows && !rows.length && <NextEmpty variant="card">还没有派单偏好。可以在下面新增，或等收件箱里的派单回顾给出建议。</NextEmpty>}
    {!rows && !load.error && <NextEmpty>正在读取派单偏好…</NextEmpty>}
    <div data-feature="SETTINGS-06.02" className="next-settings-stack">
      {rows?.map(row => {
        const d = draftOf(row);
        const reason = !dirty(row) ? "没有修改，无需保存" : invalidReason(d);
        return <article key={row.id} aria-label={`派单偏好：${row.content || row.default_agent || scopeLabel(row.scope)}`} className="next-settings-card">
          <div className="next-settings-row next-settings-between">
            <div className="next-settings-row"><Pill>{scopeLabel(row.scope)}</Pill>{row.default_agent && <Pill tone="info">默认交给 · {row.default_agent}</Pill>}
              <span className="next-settings-hint">已使用 {row.use_count} 次</span></div>
            <label className="next-settings-inline"><NextSwitch checked={row.enabled} disabled={action.busy} aria-label="启用"
              onCheckedChange={checked => void save({ action: "update", id: row.id, expected_revision: row.revision, enabled: checked })} />启用</label>
          </div>
          <div className="next-settings-row">
            <ScopeSelect scope={d.scope} categories={categories} agents={agents} onChange={scope => setDrafts(cur => ({ ...cur, [row.id]: { ...d, scope } }))} />
            <NextSelect aria-label="默认交给" value={d.default_agent} onChange={event => setDrafts(cur => ({ ...cur, [row.id]: { ...d, default_agent: event.target.value } }))}>
              <option value="">默认交给：不指定</option>{agents.map(name => <option key={name} value={name}>默认交给：{name}</option>)}</NextSelect>
          </div>
          <textarea className="next-field-textarea" rows={2} aria-label="偏好内容" placeholder="可选：补充派单要求（若已选默认交给可留空）" value={d.content}
            onChange={event => setDrafts(cur => ({ ...cur, [row.id]: { ...d, content: event.target.value } }))} />
          {row.evidence && <p className="next-settings-hint">依据：{row.evidence}</p>}
          <div className="next-settings-row">
            <ReasonButton size="sm" variant="primary" disabled={action.busy} reason={reason}
              onClick={() => void save({ action: "update", id: row.id, expected_revision: row.revision, scope: d.scope, content: d.content, default_agent: d.default_agent })
                .then(ok => { if (ok) setDrafts(({ [row.id]: _gone, ...rest }) => rest); })}>保存修改</ReasonButton>
            <NextButton size="sm" variant="danger-outline" disabled={action.busy} onClick={() => void save({ action: "delete", id: row.id, expected_revision: row.revision })}>删除</NextButton>
          </div>
        </article>;
      })}
      <SettingsSection title="新增偏好" label="新增派单偏好">
        <SettingsField label="范围"><ScopeSelect scope={fresh.scope} categories={categories} agents={agents} onChange={scope => setFresh({ ...fresh, scope })} /></SettingsField>
        <SettingsField label="默认交给（可选）"><NextSelect aria-label="新偏好默认交给" value={fresh.default_agent} onChange={event => setFresh({ ...fresh, default_agent: event.target.value })}>
          <option value="">不指定</option>{agents.map(name => <option key={name} value={name}>{name}</option>)}</NextSelect></SettingsField>
        <SettingsField label="内容（可选）"><textarea className="next-field-textarea" rows={2} aria-label="新偏好内容" placeholder="例如：动手前先给出方案，等我确认（已选默认交给时可留空）" value={fresh.content}
          onChange={event => setFresh({ ...fresh, content: event.target.value })} /></SettingsField>
        <ReasonButton variant="primary" className="justify-self-start" disabled={action.busy} reason={invalidReason(fresh)}
          onClick={() => void save({ action: "create", scope: fresh.scope, content: fresh.content, default_agent: fresh.default_agent }).then(ok => { if (ok) setFresh(blank); })}>添加偏好</ReasonButton>
      </SettingsSection>
    </div>
  </div>;
}
