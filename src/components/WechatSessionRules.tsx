import { useEffect, useState } from "react";
import { Plus, RefreshCw, Trash2 } from "lucide-react";
import { apiGet, apiPost } from "@/lib/api";
import type { Setup, WechatRule, WechatSessionRow } from "@/lib/model";
import { Badge, Button, Input, Select, Switch } from "./ui/controls";
import { Field, Notice, useAction } from "./shared";

/** 三态：每一条会话只有一个动作，界面不再出现"看起来正常其实被排除"。 */
const ACTIONS = [
  { value: "collect", label: "采集" },
  { value: "archive_only", label: "仅归档" },
  { value: "exclude", label: "不采集" },
] as const;
const MATCHES = [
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
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [rules, setRules] = useState<WechatRule[]>(filters?.rules ?? []);
  const [sessionRules, setSessionRules] = useState<Record<string, string>>(filters?.session_rules ?? {});
  const [rulesOpen, setRulesOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [tab, setTab] = useState<Filter>("all");
  const [message, setMessage] = useState("");

  useEffect(() => { setRules(filters?.rules ?? []); }, [filters?.rules]);
  useEffect(() => { setSessionRules(filters?.session_rules ?? {}); }, [filters?.session_rules]);

  const groups = filters?.sources?.groups ?? true;
  const privates = filters?.sources?.private ?? true;

  const save = (patch: { rules?: WechatRule[]; sources?: { groups: boolean; private: boolean }; session_rules?: Record<string, string> }) =>
    action.run(async () => {
      setMessage("");
      await apiPost("/api/setup/messages", patch);
      await refresh();
      if (rows) await reload();
    });

  async function reload() {
    const result = await apiGet<{ sessions: WechatSessionRow[]; counts: Record<string, number> }>(
      "/api/wechat/sessions", AbortSignal.timeout(20000));
    setRows(result.sessions);
    setCounts(result.counts);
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
    const next = { ...sessionRules };
    // 默认就是采集，重新选「采集」不该留下一条多余的例外。
    if (value === "collect" && row.source === "default" && row.kind !== undefined) delete next[row.id];
    else next[row.id] = value;
    setSessionRules(next);
    setRows(current => (current ?? []).map(item => item.id === row.id
      ? { ...item, action: value as WechatSessionRow["action"], reason: "手动设定", source: "session" } : item));
    void save({ session_rules: next });
  };

  const visible = (rows ?? []).filter(row => {
    if (tab !== "all" && row.action !== tab) return false;
    const needle = query.trim().toLowerCase();
    return !needle || `${row.name} ${row.id}`.toLowerCase().includes(needle);
  });
  const collected = rows?.filter(row => row.action === "collect") ?? [];
  const collectedGroups = collected.filter(row => row.kind === "group").length;

  const updateRule = (index: number, patch: Partial<WechatRule>) => {
    const next = rules.map((rule, position) => position === index ? { ...rule, ...patch } : rule);
    setRules(next);
    void save({ rules: next });
  };
  const idRules = rules.filter(rule => rule.match === "id").length;

  return <section className="grid gap-2 rounded-node bg-secondary p-3">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="text-sm font-medium">会话规则</h3>
      {rows && <Badge tone="neutral">本轮将采集 {collected.length} 个会话（{collectedGroups} 群 · {collected.length - collectedGroups} 私聊）</Badge>}
    </div>
    <p className="text-xs text-slate">每条会话只有三种状态：采集、仅归档、不采集。默认全部采集，你只需要管例外——不想要哪个群就设「不采集」，想留档但不进分析与简报就设「仅归档」。</p>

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

    {(action.error || message) && <Notice error={!!action.error}>{action.error || message}</Notice>}

    {rulesOpen && <div className="grid gap-2 rounded-node border border-[var(--border-hairline)] bg-card p-3">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium text-slate">批量规则（命中即按状态处理；会话 ID 最精确，其次会话名，最后关键词）</span>
        <Button size="sm" variant="secondary" onClick={() => {
          const next = [...rules, { match: "keyword" as const, value: "新规则", scope: "group" as const, action: "exclude" as const }];
          setRules(next);
          void save({ rules: next });
        }}><Plus className="size-3" />新增规则</Button>
      </div>
      {!rules.length && <p className="text-xs text-slate">还没有规则。默认全部采集，规则只用来做例外。</p>}
      <div className="grid max-h-64 gap-1 overflow-auto">
        {rules.map((rule, index) => <div key={index} className="grid items-center gap-1.5 sm:grid-cols-[7rem_7rem_1fr_auto]">
          <Select aria-label="匹配方式" value={rule.match} onChange={event => updateRule(index, { match: event.target.value as WechatRule["match"] })}>
            {MATCHES.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
          </Select>
          <Select aria-label="作用范围" value={rule.scope} onChange={event => updateRule(index, { scope: event.target.value as WechatRule["scope"] })}>
            {SCOPES.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
          </Select>
          <Input aria-label="匹配内容" value={rule.value}
            onChange={event => setRules(current => current.map((row, position) => position === index ? { ...row, value: event.target.value } : row))}
            onBlur={event => updateRule(index, { value: event.target.value })} />
          <div className="flex items-center gap-1">
            <Select aria-label="状态" value={rule.action} onChange={event => updateRule(index, { action: event.target.value as WechatRule["action"] })}>
              {ACTIONS.map(option => <option key={option.value} value={option.value}>{actionLabel(option.value)}</option>)}
            </Select>
            <Button size="icon" variant="ghost" aria-label="删除规则" onClick={() => {
              const next = rules.filter((_, position) => position !== index);
              setRules(next);
              void save({ rules: next });
            }}><Trash2 className="size-3.5" /></Button>
          </div>
        </div>)}
      </div>
      {idRules > 0 && <p className="text-xs text-slate">
        按会话 ID 的规则有 {idRules} 条：ID 永不改变，群改名也不会失效；按名称的规则更直观，但群改名后会失效。
      </p>}
      <Button size="sm" className="justify-self-start" disabled={action.busy}
        onClick={() => void save({ rules })}>保存规则</Button>
    </div>}

    {rows && <>
      <div className="flex flex-wrap gap-1.5">
        {([["all", `全部 ${rows.length}`], ["collect", `采集 ${counts.collect ?? 0}`],
          ["archive_only", `仅归档 ${counts.archive_only ?? 0}`], ["exclude", `不采集 ${counts.exclude ?? 0}`]] as const)
          .map(([value, label]) => <Button key={value} size="sm" variant={tab === value ? "primary" : "ghost"}
            onClick={() => setTab(value as Filter)}>{label}</Button>)}
      </div>
      <Field label="搜索会话"><Input value={query} onChange={event => setQuery(event.target.value)} placeholder="按名称或 ID 搜索" /></Field>
      <div className="grid max-h-72 gap-1 overflow-auto">
        {!visible.length && <p className="text-xs text-slate">没有符合条件的会话。</p>}
        {visible.map(row => <div key={row.id} className="grid items-center gap-2 rounded-input bg-card px-2 py-1.5 sm:grid-cols-[auto_1fr_auto]">
          <Badge tone={row.kind === "group" ? "neutral" : "sage"}>{row.kind === "group" ? "群聊" : "私聊"}</Badge>
          <div className="min-w-0">
            <div className="truncate text-sm" title={row.id}>{row.name}</div>
            <div className="truncate text-xs text-slate">{row.reason}</div>
          </div>
          <Select aria-label={`${row.name}的采集状态`} value={row.action}
            onChange={event => setSessionAction(row, event.target.value)}>
            {ACTIONS.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
          </Select>
        </div>)}
      </div>
    </>}

    {!rows && <p className="text-xs text-slate">还没读取会话。点「读取近期微信会话」后，这里会列出每个会话的真实状态和原因。</p>}
  </section>;
}
