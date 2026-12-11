import { useEffect, useRef, useState } from "react";
import { Search } from "lucide-react";
import { api } from "@/lib/api";
import type { Setup } from "@/lib/model";
import { assistantKeys, detectedAssistantKeys } from "@/lib/setup";
import { confirmText, connectionBadge, handshakeSummary, installLabel, type ConnectionAction, type ConnectionOverview, type ConnectionRow } from "@/lib/connections";
import { formatDateTime } from "@/lib/nextSettings";
import { useAssistantStatus } from "./AssistantAccounts";
import { assistantOptions, initialAssistants } from "./SetupControls";
import { useAction } from "./shared";
import { NextButton, NextCheckbox, NextDisclosure, NextEmpty, NextNotice } from "./next-ui";
import { ConfirmBar, Pill, SettingsNotice, SettingsSection } from "./NextSettingsParts";

type Toast = (text: string, tone?: "default" | "danger") => void;
type Pending = { agent: string; action: ConnectionAction };
const doneText: Record<ConnectionAction, string> = {
  install: "已写入助手的配置", regenerate: "已重新生成令牌并写入配置", remove: "已移除，令牌已撤销",
  remove_legacy: "已移除旧版遗留条目", revoke: "令牌已撤销",
};
const statusAgents = ["Codex", "Antigravity", "DeepSeek"];

function accountSummary(name: string, status?: ReturnType<typeof useAssistantStatus>["statuses"][string], loading?: boolean) {
  if (name === "Claude") return "账号：由本机 Claude CLI 管理";
  if (name === "DeepSeek") return !status && loading ? "端点：读取中…" : status?.active ? `端点：${status.active}` : "端点：在「模型」页配置";
  if (!status && loading) return "账号：读取中…";
  const active = status?.accounts.find(acc => acc.id === status.active);
  const quota = status?.quota?.[0];
  return `账号：${active ? `${active.label}${active.email ? ` (${active.email})` : ""}` : "未登录或未保存"}${quota ? ` · 剩余 ${Math.round(quota.remaining)}%` : ""}`;
}

/** 令牌时间改成统一的 24 小时制：tokenSummary 里的时间是旧格式，这里只在新版里重写一遍。 */
function tokenLine(conn: ConnectionRow) {
  const t = conn.token;
  if (t.state === "none") return "尚未生成长期令牌";
  if (t.state === "revoked") return `令牌已于 ${formatDateTime(t.revoked_at, "seconds")} 撤销，助手暂时无法回写`;
  return `令牌创建于 ${formatDateTime(t.created_at, "seconds")} · ${t.last_used_at ? `最近使用 ${formatDateTime(t.last_used_at, "seconds")}` : "尚未使用"}`;
}

export function NextSettingsAssistants({ setup, refresh, toast }: { setup?: Setup; refresh: () => Promise<void>; toast: Toast }) {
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
  const latest = useRef(selected);
  latest.current = selected;
  const { statuses, loading } = useAssistantStatus(statusAgents);

  useEffect(() => { if (setup && !dirty) setSelected(initialAssistants(setup)); }, [setup, dirty]);
  useEffect(() => { void connAction.run(async () => setOverview(await api.assistantConnections())); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const detect = () => void detectAction.run(async () => {
    const result = await api.detectAgents();
    const keys = detectedAssistantKeys(result.installed, options, setup?.agent_aliases);
    setDetected(keys);
    const current = latest.current;
    const merged = [...current, ...keys.filter(key => !current.includes(key))];
    if (keys.length && merged.length !== current.length) { setSelected(merged); setDirty(true); }
    toast(keys.length ? `检测到 ${keys.length} 个本机助手` : "未检测到本机命令行助手");
  });
  const saveSelected = () => void saveAction.run(async () => {
    await api.saveAi({ selected, preserve_routes: true, roles: {}, routing: {} });
    setDirty(false); toast("已保存启用助手"); await refresh();
  });
  const perform = (row: ConnectionRow, kind: ConnectionAction) => connAction.run(async () => {
    const result = await api.assistantConnectionAction({ agent: row.id, action: kind, confirm: kind === "revoke" ? undefined : true });
    setPending(undefined);
    setOutcome(current => ({ ...current, [row.id]: [doneText[kind], handshakeSummary(result.handshake), result.restricted ? "" : "没能把文件权限收紧到仅当前用户，请自行检查"].filter(Boolean).join("；") }));
    setOverview(await api.assistantConnections());
    toast(`${row.name}：${doneText[kind]}`);
  });
  const findConnection = (key: string, label: string) => overview?.agents.find(row =>
    row.name === label || row.id === key.toLowerCase() || assistantKeys([row.name], options, setup?.agent_aliases)[0] === key);
  const error = saveAction.error || detectAction.error || connAction.error;

  return <div className="next-settings-stack">
    <SettingsSection title="启用助手" description="勾选常用助手用于行动卡步骤分配与派单，并统一查看本机安装、账号与 MCP 连接状态。" data-feature="SETTINGS-05.01"
      actions={<span className="next-settings-row">
        <NextButton size="sm" disabled={detectAction.busy} onClick={detect}><Search className="size-3.5" aria-hidden="true" />{detectAction.busy ? "正在检测…" : "检测本机助手"}</NextButton>
        <NextButton size="sm" variant="primary" disabled={saveAction.busy} onClick={saveSelected}>{saveAction.busy ? "保存中…" : "保存启用助手"}</NextButton>
      </span>}>
      <SettingsNotice error={error} />
      {overview && !overview.enabled && <NextNotice>{overview.reason}</NextNotice>}
      {!overview && !connAction.error && <NextEmpty>正在读取各助手的连接状态…</NextEmpty>}
      <div className="next-settings-stack" data-feature="SETTINGS-05.02">
        {Object.entries(options).map(([key, label]) => {
          const conn = findConnection(key, label);
          const badge = conn ? connectionBadge(conn.state) : undefined;
          const install = conn ? installLabel(conn) : "";
          const installed = !!conn && ["current", "outdated", "broken"].includes(conn.state);
          const isDetected = detected?.includes(key);
          const ask = (kind: ConnectionAction) => conn && setPending({ agent: conn.id, action: kind });
          return <article key={key} aria-label={label} className="next-settings-card">
            <div className="next-settings-row next-settings-between">
              <div className="next-settings-row">
                <NextCheckbox label={label} checked={selected.includes(key)} onCheckedChange={checked => {
                  setDirty(true);
                  setSelected(cur => checked ? (cur.includes(key) ? cur : [...cur, key]) : cur.filter(item => item !== key));
                }} />
                {detected && <Pill tone={isDetected ? "success" : "neutral"}>{isDetected ? "本机已安装" : "未检测到"}</Pill>}
                {badge && <Pill tone={badge.tone}>{badge.label}</Pill>}
                {conn?.legacy && <Pill tone="attention">发现旧版遗留条目</Pill>}
              </div>
              {conn?.available && !pending && <div className="next-settings-row">
                {install && <NextButton size="sm" disabled={connAction.busy} onClick={() => ask("install")}>{install}</NextButton>}
                {installed && <NextButton size="sm" disabled={connAction.busy} onClick={() => ask("regenerate")}>重新生成令牌</NextButton>}
                {installed && conn.token.state === "active" && <NextButton size="sm" variant="danger-outline" disabled={connAction.busy} onClick={() => ask("revoke")}>撤销令牌</NextButton>}
                {installed && <NextButton size="sm" variant="danger-outline" disabled={connAction.busy} onClick={() => ask("remove")}>移除</NextButton>}
                {conn.legacy && <NextButton size="sm" disabled={connAction.busy} onClick={() => ask("remove_legacy")}>移除旧条目</NextButton>}
              </div>}
            </div>
            <p className="next-settings-hint">{accountSummary(label, statuses[label], loading)}{conn?.available ? ` · ${tokenLine(conn)}` : ""}</p>
            {conn?.available && conn.config_path && <NextDisclosure compact title="详情" aria-label={`${label}的连接详情`}>
              <p className="next-settings-hint">配置文件：<span className="break-all">{conn.config_path}</span></p>
            </NextDisclosure>}
            {conn && conn.issues.length > 0 && <ul className="next-settings-hint">{conn.issues.map(issue => <li key={issue}>{issue}</li>)}</ul>}
            {conn && outcome[conn.id] && <p role="status" className="next-settings-hint">{outcome[conn.id]}</p>}
            {conn && pending?.agent === conn.id && <ConfirmBar label={pending.action === "revoke" ? `确认撤销 ${conn.name} 的令牌` : `确认修改 ${conn.name} 的配置`}
              danger={pending.action === "revoke" || pending.action === "remove" || pending.action === "remove_legacy"}
              confirmLabel={pending.action === "revoke" ? "确认撤销" : "确认修改"} busy={connAction.busy}
              lines={pending.action === "revoke" ? [`撤销后 ${conn.name} 暂时无法回写工作台，需要时可重新生成令牌。配置文件不会被修改。`] : confirmText(pending.action, conn)}
              onConfirm={() => void perform(conn, pending.action)} onCancel={() => setPending(undefined)} />}
          </article>;
        })}
      </div>
    </SettingsSection>
  </div>;
}
