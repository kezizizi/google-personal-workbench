import { useEffect, useRef, useState } from "react";
import { Search } from "lucide-react";
import { api } from "@/lib/api";
import type { Setup } from "@/lib/model";
import { assistantKeys, detectedAssistantKeys } from "@/lib/setup";
import {
  confirmText, connectionBadge, handshakeSummary, installLabel, tokenSummary,
  type ConnectionAction, type ConnectionOverview, type ConnectionRow,
} from "@/lib/connections";
import { Badge, Button, Checkbox, useToast } from "@/components/ui";
import { useAssistantStatus } from "./AssistantAccounts";
import { assistantOptions, initialAssistants } from "./SetupControls";
import { Notice, useAction } from "./shared";

type Pending = { agent: string; action: ConnectionAction };
const doneText: Record<ConnectionAction, string> = {
  install: "已写入助手的配置", regenerate: "已重新生成令牌并写入配置", remove: "已移除，令牌已撤销",
  remove_legacy: "已移除旧版遗留条目", revoke: "令牌已撤销",
};

const statusAgents = ["Codex", "Antigravity", "DeepSeek"];

function accountSummary(name: string, status?: ReturnType<typeof useAssistantStatus>["statuses"][string], loading?: boolean) {
  if (name === "Claude") return "账号：由本机 Claude CLI 管理";
  if (name === "DeepSeek") {
    if (!status && loading) return "端点：读取中…";
    return status?.active ? `端点：${status.active}` : "端点：在「模型」页配置";
  }
  if (!status && loading) return "账号：读取中…";
  const active = status?.accounts.find(acc => acc.id === status.active);
  const accountText = active ? `${active.label}${active.email ? ` (${active.email})` : ""}` : "未登录或未保存";
  const quota = status?.quota?.[0];
  const quotaText = quota ? ` · 剩余 ${Math.round(quota.remaining)}%` : "";
  return `账号：${accountText}${quotaText}`;
}

export function AssistantsSettings({ setup, refresh }: { setup?: Setup; refresh: () => Promise<void> }) {
  const options = assistantOptions(setup);
  const [selected, setSelected] = useState<string[]>(() => initialAssistants(setup));
  const [dirty, setDirty] = useState(false);
  const [detected, setDetected] = useState<string[]>();
  const [overview, setOverview] = useState<ConnectionOverview>();
  const [pending, setPending] = useState<Pending>();
  const [outcome, setOutcome] = useState<Record<string, string>>({});
  const saveAction = useAction();
  const detectAction = useAction();
  const connAction = useAction();
  const toast = useToast();
  const latestSelected = useRef(selected);
  latestSelected.current = selected;
  const { statuses, loading: statusLoading } = useAssistantStatus(statusAgents);

  useEffect(() => {
    if (setup && !dirty) setSelected(initialAssistants(setup));
  }, [setup, dirty]);

  const loadConnections = () => connAction.run(async () => {
    setOverview(await api.assistantConnections());
  });
  useEffect(() => { void loadConnections(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const detect = () => void detectAction.run(async () => {
    const result = await api.detectAgents();
    const keys = detectedAssistantKeys(result.installed, options, setup?.agent_aliases);
    setDetected(keys);
    const current = latestSelected.current;
    if (keys.length) {
      const merged = [...current, ...keys.filter(key => !current.includes(key))];
      if (merged.length !== current.length) {
        setSelected(merged);
        setDirty(true);
      }
    }
    toast(keys.length ? `检测到 ${keys.length} 个本机助手` : "未检测到本机命令行助手", keys.length ? "success" : "info");
  });

  const saveSelected = () => void saveAction.run(async () => {
    await api.saveAi({ selected, preserve_routes: true, roles: {}, routing: {} });
    setDirty(false);
    toast("已保存启用助手", "success");
    await refresh();
  });

  const perform = (row: ConnectionRow, kind: ConnectionAction) => connAction.run(async () => {
    const result = await api.assistantConnectionAction({ agent: row.id, action: kind, confirm: kind === "revoke" ? undefined : true });
    setPending(undefined);
    setOutcome(current => ({
      ...current,
      [row.id]: [doneText[kind], handshakeSummary(result.handshake),
        result.restricted ? "" : "没能把文件权限收紧到仅当前用户，请自行检查"].filter(Boolean).join("；"),
    }));
    setOverview(await api.assistantConnections());
    toast(`${row.name}：${doneText[kind]}`);
  });

  const confirmBox = (row: ConnectionRow) => pending?.agent === row.id && <div role="group" aria-label={`确认修改 ${row.name} 的配置`}
    className="grid gap-2 rounded-md border border-strong bg-secondary/50 p-3">
    {confirmText(pending.action, row).map(line => <p key={line} className="break-all text-sm text-ink-secondary">{line}</p>)}
    <div className="flex flex-wrap gap-2">
      <Button size="sm" disabled={connAction.busy} onClick={() => void perform(row, pending.action)}>{connAction.busy ? "处理中…" : "确认修改"}</Button>
      <Button size="sm" variant="ghost" disabled={connAction.busy} onClick={() => setPending(undefined)}>取消</Button>
    </div>
  </div>;

  const findConnection = (key: string, label: string) => overview?.agents.find(row =>
    row.name === label || row.id === key.toLowerCase() || assistantKeys([row.name], options, setup?.agent_aliases)[0] === key);

  return <div className="grid gap-3">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <p className="text-xs leading-relaxed text-muted-foreground">
        勾选常用助手用于行动卡步骤分配与派单，并统一查看本机安装、账号与 MCP 连接状态。
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="secondary" disabled={detectAction.busy} onClick={detect}>
          <Search className="size-3.5" />{detectAction.busy ? "正在检测…" : "检测本机助手"}
        </Button>
        <Button size="sm" disabled={saveAction.busy} onClick={saveSelected}>
          {saveAction.busy ? "保存中…" : "保存启用助手"}
        </Button>
      </div>
    </div>
    {(saveAction.error || detectAction.error || connAction.error) && (
      <Notice error>{saveAction.error || detectAction.error || connAction.error}</Notice>
    )}
    {overview && !overview.enabled && <Notice>{overview.reason}</Notice>}
    {!overview && !connAction.error && <p className="text-xs text-ink-secondary">正在读取各助手的连接状态…</p>}
    <div className="grid gap-2.5">
      {Object.entries(options).map(([key, label]) => {
        const conn = findConnection(key, label);
        const badge = conn ? connectionBadge(conn.state) : undefined;
        const install = conn ? installLabel(conn) : "";
        const installed = !!conn && (conn.state === "current" || conn.state === "outdated" || conn.state === "broken");
        const isDetected = detected?.includes(key);
        const ask = (kind: ConnectionAction) => conn && setPending({ agent: conn.id, action: kind });
        return <article key={key} aria-label={label} className="grid gap-2 rounded-md border border-hairline bg-card p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex min-w-0 flex-wrap items-center gap-2">
              <Checkbox label={label} checked={selected.includes(key)} onChange={checked => {
                setDirty(true);
                setSelected(cur => checked ? (cur.includes(key) ? cur : [...cur, key]) : cur.filter(item => item !== key));
              }} />
              {detected && <Badge tone={isDetected ? "success" : "neutral"}>{isDetected ? "本机已安装" : "未检测到"}</Badge>}
              {badge && <Badge tone={badge.tone}>{badge.label}</Badge>}
              {conn?.legacy && <Badge tone="attention">发现旧版遗留条目</Badge>}
            </div>
            {conn?.available && !pending && <div className="flex flex-wrap items-center gap-1.5">
              {install && <Button size="sm" variant="secondary" disabled={connAction.busy} onClick={() => ask("install")}>{install}</Button>}
              {installed && <Button size="sm" variant="secondary" disabled={connAction.busy} onClick={() => ask("remove")}>移除</Button>}
              {installed && conn.token.state === "active" && <Button size="sm" variant="ghost" disabled={connAction.busy} onClick={() => void perform(conn, "revoke")}>撤销令牌</Button>}
              {installed && <Button size="sm" variant="ghost" disabled={connAction.busy} onClick={() => ask("regenerate")}>重新生成令牌</Button>}
              {conn.legacy && <Button size="sm" variant="secondary" disabled={connAction.busy} onClick={() => ask("remove_legacy")}>移除旧条目</Button>}
            </div>}
          </div>
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-muted">
            <span>{accountSummary(label, statuses[label], statusLoading)}</span>
            {conn?.available && <span>{tokenSummary(conn.token)}</span>}
            {conn?.available && conn.config_path && <span className="break-all">{conn.config_path}</span>}
          </div>
          {conn && conn.issues.length > 0 && <ul className="grid gap-0.5 text-xs text-ink-secondary">{conn.issues.map(issue => <li key={issue}>{issue}</li>)}</ul>}
          {conn && outcome[conn.id] && <p role="status" className="text-xs text-ink-secondary">{outcome[conn.id]}</p>}
          {conn && confirmBox(conn)}
        </article>;
      })}
    </div>
  </div>;
}
