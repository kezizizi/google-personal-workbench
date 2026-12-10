import { useEffect, useState } from "react";
import { ChevronRight, Plus, RefreshCw, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import type { Setup, WechatRule, WechatSessionRow } from "@/lib/model";
import { Badge, Button, Input, Select, Switch } from "@/components/ui";
import { ScopeAssistant } from "./ScopeAssistant";
import { Field, Notice, useAction } from "./shared";

/** 三态：每一条会话只有一个动作，界面不再出现"看起来正常其实被排除"。 */
const ACTIONS = [
  { value: "collect", label: "采集并分析" },
  { value: "archive_only", label: "仅归档" },
  { value: "exclude", label: "不采集" },
] as const;
const MATCHES = [
  { value: "kind", label: "群聊 / 私聊" },
  { value: "keyword", label: "关键词" },
  { value: "name", label: "群名 / 会话名" },
  { value: "id", label: "会话 ID" },
] as const;
const SCOPES = [
  { value: "group", label: "群聊" },
  { value: "private", label: "私聊" },
  { value: "any", label: "全部" },
] as const;
type Filter = "all" | "collect" | "archive_only" | "exclude";

function actionLabel(action: string) {
  return ACTIONS.find(row => row.value === action)?.label ?? action;
}

export function WechatSessionRules({ setup, refresh }: { setup?: Setup; refresh: () => Promise<void> | void }) {
  const action = useAction();
  const filters = setup?.wechat_filters;
  const [rows, setRows] = useState<WechatSessionRow[]>();
  const [rules, setRules] = useState<WechatRule[]>(filters?.rules ?? []);
  const [sessionRules, setSessionRules] = useState<Record<string, string>>(filters?.session_rules ?? {});
  const [rulesOpen, setRulesOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [tab, setTab] = useState<Filter>("all");
  const [message, setMessage] = useState("");
  const [assistantOpen, setAssistantOpen] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [undoAvailable, setUndoAvailable] = useState(false);

  const readUndo = () => api.scopeStatus().then(result => setUndoAvailable(result.undo_available), () => undefined);
  useEffect(() => { void readUndo(); }, []);
  const undoScope = () => action.run(async () => {
    setMessage("");
    await api.scopeUndo();
    setUndoAvailable(false);
    setMessage("已撤销最近一次助手设置，规则恢复到应用之前。");
    await refresh();
    if (rows) await reload();
  });

  useEffect(() => { setRules(filters?.rules ?? []); }, [filters?.rules]);
  useEffect(() => { setSessionRules(filters?.session_rules ?? {}); }, [filters?.session_rules]);

  const groups = filters?.sources?.groups ?? true;
  const privates = filters?.sources?.private ?? true;

  const save = (patch: { rules?: WechatRule[]; sources?: { groups: boolean; private: boolean }; session_rules?: Record<string, string> }) =>
    action.run(async () => {
      setMessage("");
      await api.saveMessages(patch);
      await refresh();
      if (rows) await reload();
    });

  async function reload() {
    const result = await api.wechatSessions(AbortSignal.timeout(20000));
    setRows(result.sessions);
    return result.sessions;
  }

  const readSessions = () => action.run(async () => {
    setMessage("");
    try {
      await reload();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "读取微信会话失败");
    }
  });

  const setSessionAction = (row: WechatSessionRow, value: string) => {
    const next = { ...sessionRules, [row.id]: value };
    setSessionRules(next);
    setRows(current => (current ?? []).map(item => item.id === row.id
      ? { ...item, action: value as WechatSessionRow["action"], reason: "手动设定", source: "session" } : item));
    void save({ session_rules: next });
  };

  const setSessionPending = (row: WechatSessionRow) => {
    const next = { ...sessionRules, [row.id]: "pending" };
    setSessionRules(next);
    setRows(current => (current ?? []).map(item => item.id === row.id
      ? { ...item, action: "archive_only", reason: "已从规则移除，待确认", source: "pending" } : item));
    void save({ session_rules: next });
  };

  const visible = (rows ?? []).filter(row => {
    if (tab !== "all" && row.action !== tab) return false;
    const needle = query.trim().toLowerCase();
    return !needle || `${row.name} ${row.id}`.toLowerCase().includes(needle);
  });
  const collected = rows?.filter(row => row.action === "collect") ?? [];
  const collectedGroups = collected.filter(row => row.kind === "group").length;
  const counts = {
    collect: collected.length,
    archive_only: rows?.filter(row => row.action === "archive_only").length ?? 0,
    exclude: rows?.filter(row => row.action === "exclude").length ?? 0,
  };

  const updateRule = (index: number, patch: Partial<WechatRule>) => {
    const next = rules.map((rule, position) => position === index ? { ...rule, ...patch } : rule);
    setRules(next);
  };
  const idRules = rules.filter(rule => rule.match === "id").length;

  return <section className="grid gap-3 rounded-md bg-secondary p-3">
    <div className="grid gap-1">
      <h3 className="text-sm font-medium">采集范围</h3>
      <p className="text-xs text-ink-secondary">决定哪些微信会话被采集和分析。没有规则的新会话会先保存在本机，并出现在收件箱等你确认。</p>
    </div>
    <div className="flex flex-wrap items-center gap-2">
      <Button size="sm" onClick={() => setAssistantOpen(true)}>让助手帮我设置</Button>
      {undoAvailable && <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => void undoScope()}>撤销最近一次应用</Button>}
    </div>
    {assistantOpen && <ScopeAssistant onClose={() => setAssistantOpen(false)}
      onApplied={() => { setUndoAvailable(true); void refresh(); if (rows) void reload(); }} />}
    {(action.error || message) && <Notice error={!!action.error}>{action.error || message}</Notice>}

    <button type="button" aria-expanded={advancedOpen} onClick={() => setAdvancedOpen(open => !open)}
      className="inline-flex items-center gap-1 justify-self-start rounded-sm text-sm text-ink-secondary hover:text-foreground">
      <ChevronRight aria-hidden="true" className={`size-4 transition-transform ${advancedOpen ? "rotate-90" : ""}`} />
      高级规则{rules.length > 0 && <span className="tabular-nums">（{rules.length}）</span>}
    </button>

    {advancedOpen && <div className="grid gap-2">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <span className="text-xs font-medium text-ink-secondary">逐条规则与会话状态</span>
      {rows && <Badge tone="neutral">本轮将采集 {collected.length} 个会话（{collectedGroups} 群 · {collected.length - collectedGroups} 私聊）</Badge>}
    </div>

    <div className="flex flex-wrap items-center gap-4">
      <Switch checked={groups} disabled={action.busy} label="包含群聊"
        onCheckedChange={value => void save({ sources: { groups: value, private: privates } })} />
      <Switch checked={privates} disabled={action.busy} label="包含私聊"
        onCheckedChange={value => void save({ sources: { groups, private: value } })} />
      <Button size="sm" variant="secondary" disabled={action.busy} onClick={readSessions}>
        <RefreshCw className="size-3" />读取近期微信会话
      </Button>
      <Button size="sm" variant="secondary" onClick={() => setRulesOpen(open => !open)}>
        管理规则（{rules.length}）
      </Button>
    </div>

    {rulesOpen && <div className="grid gap-2 rounded-md border border-hairline bg-card p-3">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium text-ink-secondary">批量规则（命中即按状态处理；会话 ID 最精确，其次会话名，最后关键词）</span>
        <Button size="sm" variant="secondary" onClick={() => {
          const next = [...rules, { match: "keyword" as const, value: "新规则", scope: "group" as const, action: "exclude" as const }];
          setRules(next);
        }}><Plus className="size-3" />新增规则</Button>
      </div>
      {!rules.length && <p className="text-xs text-ink-secondary">还没有规则。你可以为整类会话设置采集方式。</p>}
      <div className="grid max-h-64 gap-1 overflow-auto">
        {rules.map((rule, index) => <div key={index} className="grid items-center gap-1.5 sm:grid-cols-[7rem_7rem_1fr_auto]">
          <Select aria-label="匹配方式" value={rule.match} onChange={event => updateRule(index, { match: event.target.value as WechatRule["match"] })}>
            {MATCHES.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
          </Select>
          <Select aria-label="作用范围" value={rule.scope} onChange={event => updateRule(index, { scope: event.target.value as WechatRule["scope"] })}>
            {SCOPES.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
          </Select>
          {rule.match === "kind" ? <span /> : <Input aria-label="匹配内容" value={rule.value}
            onChange={event => setRules(current => current.map((row, position) => position === index ? { ...row, value: event.target.value } : row))}
            onBlur={event => updateRule(index, { value: event.target.value })} />}
          <div className="flex items-center gap-1">
            <Select aria-label="状态" value={rule.action} onChange={event => updateRule(index, { action: event.target.value as WechatRule["action"] })}>
              {ACTIONS.map(option => <option key={option.value} value={option.value}>{actionLabel(option.value)}</option>)}
            </Select>
            <Button size="icon" variant="ghost" aria-label="删除规则" onClick={() => {
              const next = rules.filter((_, position) => position !== index);
              setRules(next);
            }}><Trash2 className="size-3.5" /></Button>
          </div>
        </div>)}
      </div>
      {idRules > 0 && <p className="text-xs text-ink-secondary">
        按会话 ID 的规则有 {idRules} 条：ID 永不改变，群改名也不会失效；按名称的规则更直观，但群改名后会失效。
      </p>}
      <Button size="sm" className="justify-self-start" disabled={action.busy}
        onClick={() => void save({ rules })}>保存规则</Button>
    </div>}

    {rows && <>
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="按状态筛选会话">
        {([["all", `全部 ${rows.length}`], ["collect", `采集 ${counts.collect}`],
          ["archive_only", `仅归档 ${counts.archive_only}`], ["exclude", `不采集 ${counts.exclude}`]] as const)
          .map(([value, label]) => <Button key={value} size="sm" variant="ghost" aria-pressed={tab === value}
            className={tab === value ? "bg-fill font-semibold" : "text-ink-muted"}
            onClick={() => setTab(value as Filter)}>{label}</Button>)}
      </div>
      <Field label="搜索会话"><Input value={query} onChange={event => setQuery(event.target.value)} placeholder="按名称或 ID 搜索" /></Field>
      <p className="text-xs text-ink-muted">点「移除」会从当前规则的命中里排除该会话，改为「待确认」，不影响同组其他会话。</p>
      <div className="grid max-h-72 gap-1 overflow-auto">
        {!visible.length && <p className="text-xs text-ink-secondary">没有符合条件的会话。</p>}
        {visible.map(row => <div key={row.id} className="grid items-center gap-2 rounded-md bg-card px-2 py-1.5 sm:grid-cols-[auto_1fr_auto]">
          <Badge tone={row.kind === "group" ? "neutral" : "success"}>{row.kind === "group" ? "群聊" : "私聊"}</Badge>
          <div className="min-w-0">
            <div className="truncate text-sm" title={row.id}>{row.name}</div>
            <div className="truncate text-xs text-ink-secondary">{row.reason}</div>
          </div>
          <div className="flex items-center gap-1">
            <Select aria-label={`${row.name}的采集状态`} value={row.action}
              disabled={action.busy} onChange={event => setSessionAction(row, event.target.value)}>
              {ACTIONS.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
            </Select>
            {row.source !== "pending" && <Button size="sm" variant="ghost" aria-label={`移除 ${row.name}`}
              title="从这条规则的命中里排除，改为「待确认」" disabled={action.busy}
              onClick={() => setSessionPending(row)}>移除</Button>}
          </div>
        </div>)}
      </div>
    </>}

    {!rows && <p className="text-xs text-ink-secondary">还没读取会话。点「读取近期微信会话」后，这里会列出每个会话的真实状态和原因。</p>}
    </div>}
  </section>;
}
