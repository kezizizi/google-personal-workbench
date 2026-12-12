import { useEffect, useState } from "react";
import { Plus, RefreshCw, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import type { Setup, WechatRule, WechatSessionRow } from "@/lib/model";
import { contentKey } from "@/lib/nextSettings";
import { useAction } from "./shared";
import { NextScopeAssistant } from "./NextScopeAssistant";
import { NextButton, NextDisclosure, NextEmpty, NextSelect, NextSwitch } from "./next-ui";
import { Pill, SettingsNotice } from "./NextSettingsParts";

const ACTIONS = [
  { value: "collect", label: "采集并分析" },
  { value: "archive_only", label: "仅归档" },
  { value: "exclude", label: "不采集" },
] as const;
const MATCHES = [
  { value: "kind", label: "群聊 / 私聊" }, { value: "keyword", label: "关键词" },
  { value: "name", label: "群名 / 会话名" }, { value: "id", label: "会话 ID" },
] as const;
const SCOPES = [{ value: "group", label: "群聊" }, { value: "private", label: "私聊" }, { value: "any", label: "全部" }] as const;
type Filter = "all" | "collect" | "archive_only" | "exclude";

/** 采集范围：助手向导入口、撤销、高级规则（默认折叠）与单会话覆盖。逻辑与旧版 WechatSessionRules 一致，只换样式。 */
export function NextWechatScope({ setup, refresh, goDetect }: { setup?: Setup; refresh: () => Promise<void>; goDetect: () => void }) {
  const action = useAction();
  const filters = setup?.wechat_filters;
  const [rows, setRows] = useState<WechatSessionRow[]>();
  const [loadError, setLoadError] = useState("");
  const [rules, setRules] = useState<WechatRule[]>(filters?.rules ?? []);
  const [sessionRules, setSessionRules] = useState<Record<string, string>>(filters?.session_rules ?? {});
  const [rulesOpen, setRulesOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [tab, setTab] = useState<Filter>("all");
  const [message, setMessage] = useState("");
  const [assistantOpen, setAssistantOpen] = useState(false);
  const [undoAvailable, setUndoAvailable] = useState(false);

  const readUndo = () => api.scopeStatus().then(result => setUndoAvailable(result.undo_available), () => undefined);
  useEffect(() => { void readUndo(); }, []);
  // setup 每次轮询都会生成新数组：只在保存值的内容真的变化时才重置，未保存的编辑不会被清掉
  const rulesKey = contentKey(filters?.rules);
  const sessionKey = contentKey(filters?.session_rules);
  useEffect(() => { setRules(filters?.rules ?? []); }, [rulesKey]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setSessionRules(filters?.session_rules ?? {}); }, [sessionKey]); // eslint-disable-line react-hooks/exhaustive-deps

  const groups = filters?.sources?.groups ?? true;
  const privates = filters?.sources?.private ?? true;

  async function reload() {
    const result = await api.wechatSessions(AbortSignal.timeout(20000));
    setRows(result.sessions);
    setLoadError("");
  }
  const save = (patch: { rules?: WechatRule[]; sources?: { groups: boolean; private: boolean }; session_rules?: Record<string, string> }) =>
    action.run(async () => {
      setMessage("");
      await api.saveMessages(patch);
      await refresh();
      if (rows) await reload();
    });
  const undoScope = () => action.run(async () => {
    setMessage("");
    await api.scopeUndo();
    setUndoAvailable(false);
    setMessage("已撤销最近一次助手设置，规则恢复到应用之前。");
    await refresh();
    if (rows) await reload();
  });
  const readSessions = () => action.run(async () => {
    setMessage("");
    try { await reload(); } catch (error) {
      setRows(undefined);
      setLoadError(error instanceof Error ? error.message : "读取微信会话失败");
    }
  });
  const patchRow = (row: WechatSessionRow, next: Partial<WechatSessionRow>) =>
    setRows(current => (current ?? []).map(item => item.id === row.id ? { ...item, ...next } : item));
  const setSessionAction = (row: WechatSessionRow, value: string) => {
    const next = { ...sessionRules, [row.id]: value };
    setSessionRules(next);
    patchRow(row, { action: value as WechatSessionRow["action"], reason: "手动设定", source: "session" });
    void save({ session_rules: next });
  };
  const setSessionPending = (row: WechatSessionRow) => {
    const next = { ...sessionRules, [row.id]: "pending" };
    setSessionRules(next);
    patchRow(row, { action: "archive_only", reason: "已从规则移除，待确认", source: "pending" });
    void save({ session_rules: next });
  };

  const needle = query.trim().toLowerCase();
  const visible = (rows ?? []).filter(row => (tab === "all" || row.action === tab) && (!needle || `${row.name} ${row.id}`.toLowerCase().includes(needle)));
  const collected = rows?.filter(row => row.action === "collect") ?? [];
  const collectedGroups = collected.filter(row => row.kind === "group").length;
  const counts = { collect: collected.length, archive_only: rows?.filter(row => row.action === "archive_only").length ?? 0, exclude: rows?.filter(row => row.action === "exclude").length ?? 0 };
  const updateRule = (index: number, patch: Partial<WechatRule>) => setRules(rules.map((rule, position) => position === index ? { ...rule, ...patch } : rule));
  const idRules = rules.filter(rule => rule.match === "id").length;

  return <div className="next-settings-stack">
    <div className="next-settings-row" data-feature="SETTINGS-02.01">
      <NextButton variant="primary" onClick={() => setAssistantOpen(true)}>让助手帮我设置</NextButton>
      {undoAvailable && <NextButton disabled={action.busy} onClick={() => void undoScope()}>撤销最近一次应用</NextButton>}
    </div>
    {assistantOpen && <NextScopeAssistant onClose={() => setAssistantOpen(false)}
      onApplied={() => { setUndoAvailable(true); void refresh(); if (rows) void reload(); }} />}
    <SettingsNotice error={action.error} message={message} />

    <NextDisclosure title="高级规则" count={rules.length} countUnit="条" data-feature="SETTINGS-03.01"
      summary={<Pill>{groups && privates ? "群聊与私聊都采集" : groups ? "只含群聊" : privates ? "只含私聊" : "群聊与私聊都不含"}</Pill>}>
      <div className="next-settings-stack">
        <div className="next-settings-row">
          <label className="next-settings-inline"><NextSwitch checked={groups} disabled={action.busy} aria-label="包含群聊"
            onCheckedChange={value => void save({ sources: { groups: value, private: privates } })} />包含群聊</label>
          <label className="next-settings-inline"><NextSwitch checked={privates} disabled={action.busy} aria-label="包含私聊"
            onCheckedChange={value => void save({ sources: { groups, private: value } })} />包含私聊</label>
        </div>
        <div className="next-settings-row">
          <NextButton size="sm" data-feature="SETTINGS-03.03" disabled={action.busy} onClick={() => void readSessions()}><RefreshCw className="size-3.5" aria-hidden="true" />读取近期微信会话</NextButton>
          <NextButton size="sm" data-feature="SETTINGS-03.02" aria-expanded={rulesOpen} onClick={() => setRulesOpen(open => !open)}>管理规则（{rules.length}）</NextButton>
          {rows && <Pill>本轮将采集 {collected.length} 个会话（{collectedGroups} 群 · {collected.length - collectedGroups} 私聊）</Pill>}
        </div>

        {rulesOpen && <div className="next-settings-card" aria-label="批量规则编辑器" role="group" data-feature="SETTINGS-03.02">
          <div className="next-settings-row next-settings-between">
            <p className="next-settings-hint">批量规则：命中即按状态处理；会话 ID 最精确，其次会话名，最后关键词。</p>
            <NextButton size="sm" onClick={() => setRules([...rules, { match: "keyword", value: "新规则", scope: "group", action: "exclude" }])}><Plus className="size-3.5" aria-hidden="true" />新增规则</NextButton>
          </div>
          {!rules.length && <NextEmpty>还没有规则。你可以为整类会话设置采集方式。</NextEmpty>}
          <div className="next-settings-rules">
            {rules.map((rule, index) => <div key={index} className="next-settings-rule">
              <NextSelect aria-label="匹配方式" value={rule.match} onChange={event => updateRule(index, { match: event.target.value as WechatRule["match"] })}>
                {MATCHES.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}</NextSelect>
              <NextSelect aria-label="作用范围" value={rule.scope} onChange={event => updateRule(index, { scope: event.target.value as WechatRule["scope"] })}>
                {SCOPES.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}</NextSelect>
              {rule.match === "kind" ? <span /> : <input className="next-field-input" aria-label="匹配内容" value={rule.value} onChange={event => updateRule(index, { value: event.target.value })} />}
              <NextSelect aria-label="状态" value={rule.action} onChange={event => updateRule(index, { action: event.target.value as WechatRule["action"] })}>
                {ACTIONS.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}</NextSelect>
              <NextButton size="icon" variant="ghost" aria-label="删除规则" onClick={() => setRules(rules.filter((_, position) => position !== index))}><Trash2 className="size-4" aria-hidden="true" /></NextButton>
            </div>)}
          </div>
          {idRules > 0 && <p className="next-settings-hint">按会话 ID 的规则有 {idRules} 条：ID 永不改变，群改名也不会失效；按名称的规则更直观，但群改名后会失效。</p>}
          <NextButton variant="primary" className="justify-self-start" disabled={action.busy} onClick={() => void save({ rules })}>保存规则</NextButton>
        </div>}

        {rows ? <div className="next-settings-stack" data-feature="SETTINGS-03.03">
          <div className="next-settings-row" role="group" aria-label="按状态筛选会话">
            {([["all", `全部 ${rows.length}`], ["collect", `采集 ${counts.collect}`], ["archive_only", `仅归档 ${counts.archive_only}`], ["exclude", `不采集 ${counts.exclude}`]] as const)
              .map(([value, label]) => <NextButton key={value} size="sm" variant={tab === value ? "primary" : "secondary"} aria-pressed={tab === value} onClick={() => setTab(value)}>{label}</NextButton>)}
          </div>
          <label className="next-settings-label"><span>搜索会话</span>
            <input className="next-field-input" value={query} placeholder="按名称或 ID 搜索" onChange={event => setQuery(event.target.value)} /></label>
          <p className="next-settings-hint">点「移除」会从当前规则的命中里排除该会话，改为「待确认」，不影响同组其他会话。</p>
          <ul className="next-settings-sessions">
            {!visible.length && <li><NextEmpty>没有符合条件的会话。</NextEmpty></li>}
            {visible.map(row => <li key={row.id} className="next-settings-session">
              <Pill tone={row.kind === "group" ? "neutral" : "success"}>{row.kind === "group" ? "群聊" : "私聊"}</Pill>
              <div className="min-w-0"><p className="next-settings-session-name" title={row.id}>{row.name}</p><p className="next-settings-hint">{row.reason}</p></div>
              <div className="next-settings-row">
                <NextSelect aria-label={`${row.name}的采集状态`} value={row.action} disabled={action.busy} onChange={event => setSessionAction(row, event.target.value)}>
                  {ACTIONS.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}</NextSelect>
                {row.source !== "pending" && <NextButton size="sm" variant="ghost" aria-label={`移除 ${row.name}`} title="从这条规则的命中里排除，改为「待确认」" disabled={action.busy} onClick={() => setSessionPending(row)}>移除</NextButton>}
              </div>
            </li>)}
          </ul>
        </div> : loadError ? <div className="next-settings-card" role="alert" data-feature="SETTINGS-03.03">
          <p className="next-settings-card-title">没能读取微信会话</p>
          <p className="next-settings-hint">{loadError}</p>
          <div className="next-settings-row">
            <NextButton size="sm" disabled={action.busy} onClick={() => void readSessions()}>重试</NextButton>
            <NextButton size="sm" variant="secondary" onClick={goDetect}>去检测采集工具</NextButton>
          </div>
        </div> : <NextEmpty variant="card" data-feature="SETTINGS-03.03">还没读取会话。点「读取近期微信会话」后，这里会列出每个会话的真实状态和原因。</NextEmpty>}
      </div>
    </NextDisclosure>
  </div>;
}
