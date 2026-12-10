import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import {
  confirmText, connectionBadge, handshakeSummary, installLabel, tokenSummary,
  type ConnectionAction, type ConnectionOverview, type ConnectionRow,
} from "@/lib/connections";
import { Badge, Button, useToast } from "@/components/ui";
import { Notice, useAction } from "./shared";

type Pending = { agent: string; action: ConnectionAction };
const doneText: Record<ConnectionAction, string> = {
  install: "已写入助手的配置", regenerate: "已重新生成令牌并写入配置", remove: "已移除，令牌已撤销",
  remove_legacy: "已移除旧版遗留条目", revoke: "令牌已撤销",
};

export function AssistantConnections() {
  const [overview, setOverview] = useState<ConnectionOverview>();
  const [pending, setPending] = useState<Pending>();
  const [outcome, setOutcome] = useState<Record<string, string>>({});
  const action = useAction();
  const toast = useToast();
  const load = () => action.run(async () => { setOverview(await api.assistantConnections()); });
  useEffect(() => { void load(); }, []);

  const perform = (row: ConnectionRow, kind: ConnectionAction) => action.run(async () => {
    const result = await api.assistantConnectionAction({ agent: row.id, action: kind, confirm: kind === "revoke" ? undefined : true });
    setPending(undefined);
    setOutcome(current => ({ ...current, [row.id]: [doneText[kind], handshakeSummary(result.handshake),
      result.restricted ? "" : "没能把文件权限收紧到仅当前用户，请自行检查"].filter(Boolean).join("；") }));
    setOverview(await api.assistantConnections());
    toast(`${row.name}：${doneText[kind]}`);
  });

  const confirmBox = (row: ConnectionRow) => pending?.agent === row.id && <div role="group" aria-label={`确认修改 ${row.name} 的配置`}
    className="grid gap-2 rounded-md border border-strong p-3">
    {confirmText(pending.action, row).map(line => <p key={line} className="break-all text-sm text-ink-secondary">{line}</p>)}
    <div className="flex flex-wrap gap-2">
      <Button size="sm" disabled={action.busy} onClick={() => void perform(row, pending.action)}>{action.busy ? "处理中…" : "确认修改"}</Button>
      <Button size="sm" variant="ghost" disabled={action.busy} onClick={() => setPending(undefined)}>取消</Button>
    </div>
  </div>;

  const rowView = (row: ConnectionRow) => {
    const badge = connectionBadge(row.state);
    const install = installLabel(row);
    const installed = row.state === "current" || row.state === "outdated" || row.state === "broken";
    const ask = (kind: ConnectionAction) => setPending({ agent: row.id, action: kind });
    return <div key={row.id} className="grid gap-2 rounded-md border border-hairline bg-card p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-semibold">{row.name}</span>
        <Badge tone={badge.tone}>{badge.label}</Badge>
        {row.legacy && <Badge tone="attention">发现旧版遗留条目</Badge>}
      </div>
      {row.available && <p className="break-all text-xs text-muted-foreground">{row.config_path}</p>}
      {row.issues.length > 0 && <ul className="grid gap-0.5 text-xs text-ink-secondary">{row.issues.map(issue => <li key={issue}>{issue}</li>)}</ul>}
      {row.available && <p className="text-xs text-ink-secondary">{tokenSummary(row.token)}</p>}
      {outcome[row.id] && <p role="status" className="text-xs text-ink-secondary">{outcome[row.id]}</p>}
      {row.available && !pending && <div className="flex flex-wrap gap-2">
        {install && <Button size="sm" disabled={action.busy} onClick={() => ask("install")}>{install}</Button>}
        {installed && <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => ask("remove")}>移除</Button>}
        {installed && row.token.state === "active" && <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => void perform(row, "revoke")}>撤销令牌</Button>}
        {installed && <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => ask("regenerate")}>重新生成令牌</Button>}
        {row.legacy && <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => ask("remove_legacy")}>移除旧条目</Button>}
      </div>}
      {confirmBox(row)}
    </div>;
  };

  return <section aria-label="助手连接" className="grid gap-3 rounded-md border border-hairline bg-secondary/70 p-4">
    <div className="grid gap-0.5">
      <h3 className="text-sm font-semibold text-foreground">助手连接</h3>
      <p className="text-xs leading-relaxed text-muted-foreground">
        在助手里自己开会话时，也能把进展回写到工作台：安装后，该助手带着一个长期令牌，可以读取所有未归档的卡片，写入只会进收件箱、由你确认，不能直接改卡片或日历，也不能启动分工。令牌写在助手的配置文件里，不会过期，不想用时请撤销。
        不安装则只能从工作台派单，派单令牌 24 小时有效、派单结束即作废。
      </p>
    </div>
    {action.error && <Notice error>{action.error}</Notice>}
    {overview && !overview.enabled && <Notice>{overview.reason}</Notice>}
    {!overview && !action.error && <p className="text-xs text-ink-secondary">正在读取各助手的连接状态…</p>}
    {overview?.agents.map(rowView)}
  </section>;
}
