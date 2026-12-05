import { useEffect, useState } from "react";
import { apiGet, apiPost } from "@/lib/api";
import { Button, Input } from "./ui/controls";
import { DeepSeekEndpoints } from "./EndpointProfiles";
import { Notice, useAction } from "./shared";

const endpoint = "/api/assistant-accounts";
const providers = ["Codex", "Antigravity", "DeepSeek"];

export type AssistantStatus = {
  active: string;
  accounts: { id: string; label: string; email?: string }[];
  models: Record<string, string[]>;
  models_known: boolean;
  quota: { label: string; remaining: number; reset_at?: string }[];
  observed_at?: string;
  identity?: string;
  error?: string;
  supported?: boolean;
  slot_digest?: string;
  slot_source?: string;
};

export function useAssistantStatus(agents: string[], channel?: "orca") {
  const params = new URLSearchParams([...new Set(agents)].filter(name => providers.includes(name)).sort()
    .map(name => ["agent", name]));
  if (channel && params.has("agent")) params.set("channel", channel);
  const query = params.toString();
  const [statuses, setStatuses] = useState<Record<string, AssistantStatus>>({});
  const [loading, setLoading] = useState(false);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    if (!query) return;
    let current = true;
    const load = () => {
      setLoading(true);
      return apiGet<Record<string, AssistantStatus>>(`${endpoint}?${query}`)
        .then(result => { if (current) setStatuses(result); })
        .catch(() => { if (current) setStatuses({}); })
        .finally(() => { if (current) setLoading(false); });
    };
    void load();
    const timer = window.setInterval(load, 30000);
    const update = () => { void load(); };
    window.addEventListener("assistant-account-changed", update);
    window.addEventListener("focus", update);
    return () => {
      current = false;
      window.clearInterval(timer);
      window.removeEventListener("assistant-account-changed", update);
      window.removeEventListener("focus", update);
    };
  }, [query, revision]);
  return { statuses, loading, reload: () => setRevision(value => value + 1) };
}

const date = (value?: string) => value ? new Date(value).toLocaleString() : "未知";

export function AssistantQuota({ status, pending }: { status?: AssistantStatus; pending?: boolean }) {
  if (pending && !status) return <div className="text-xs text-slate">
    <p>正在核实额度…</p>
  </div>;
  return <div className="text-xs text-slate">
    {status?.quota.length ? <ul className="grid gap-1">
      {status.quota.map((quota, index) => <li key={index}>
        {quota.label} · 剩余 {Math.round(quota.remaining)}% · 重置 {date(quota.reset_at)}
      </li>)}
    </ul> : <>
      <p>额度未知 · 重置未知</p>
      {status?.error && <p className="text-muted-foreground">{status.error}</p>}
    </>}
    <p className="text-muted-foreground">更新 {date(status?.observed_at)}</p>
  </div>;
}

type SwitchPreview = {
  agent: string; active: string; account: string; affected: [string, number][];
  slot_digest: string; slot_source?: string;
};
type SwitchResult = SwitchPreview & { switched: boolean };

const slotName = (source?: string) =>
  source === "file" ? "令牌文件" : source === "windows-credential" ? "Windows 凭据" : "";

export function AssistantAccountSettings({ refresh }: { refresh: () => Promise<void> }) {
  const { statuses, loading, reload } = useAssistantStatus(providers);
  const [label, setLabel] = useState("");
  const [notice, setNotice] = useState("");
  const [pending, setPending] = useState<SwitchPreview>();
  const action = useAction();
  const codex = statuses.Codex;
  const agy = statuses.Antigravity;

  const login = (account = "") => void action.run(async () => {
    await apiPost(endpoint, { action: "login", agent: "Codex", account, label });
    setLabel("");
    setNotice("请在浏览器中完成 Codex 登录，返回工作台后点击启用。");
    reload();
  });

  const saveCurrent = () => void action.run(async () => {
    await apiPost(endpoint, { action: "save", agent: "Antigravity", label });
    setLabel("");
    setNotice("已保存 agy 当前登录，可在需要时切回。");
    reload();
  });

  const remove = (agent: string, account: string) => void action.run(async () => {
    await apiPost(endpoint, { action: "remove", agent, account });
    reload();
  });

  const activate = (agent: string, account: string, confirmation?: SwitchPreview) => void action.run(async () => {
    const { switched, ...preview } = await apiPost<SwitchResult>(endpoint, { action: "switch", agent, account, confirmation });
    if (!switched) {
      setPending(preview);
      return;
    }
    setPending(undefined);
    setNotice(`${agent} 生效账号已切换`);
    window.dispatchEvent(new Event("assistant-account-changed"));
    await refresh();
  });

  const accountRows = (agent: string, status?: AssistantStatus) => status?.accounts.map(account =>
    <div className="flex flex-wrap items-center gap-2" key={account.id}>
      <span className="mr-auto text-sm">{account.label}{account.email ? ` · ${account.email}` : ""}</span>
      {status.active === account.id ? <span className="text-xs text-muted-foreground">已生效</span> : <>
        {agent === "Codex" && <Button size="sm" variant="secondary" disabled={action.busy || !!pending}
          onClick={() => login(account.id)}>登录</Button>}
        <Button size="sm" variant="secondary" disabled={action.busy || !!pending}
          onClick={() => activate(agent, account.id)}>启用</Button>
        <Button size="sm" variant="ghost" disabled={action.busy || !!pending}
          onClick={() => remove(agent, account.id)}>删除</Button>
      </>}
    </div>);

  const confirmDialog = (agent: string, status?: AssistantStatus) => pending?.agent === agent &&
    <div role="group" aria-label={`确认切换 ${agent} 账号`} className="grid gap-2 rounded-node border border-input p-3">
      <p className="text-sm">
        {pending.affected.length
          ? `启用 ${status?.accounts.find(account => account.id === pending.account)?.label || "该账号"} 将中断以下 ${pending.affected.length} 个运行，保留已有输出：`
          : `启用 ${status?.accounts.find(account => account.id === pending.account)?.label || "该账号"} 当前没有正在运行的会话，切换会立即生效。`}
      </p>
      <p className="text-xs text-slate">
        目标助手 {agent}
        {pending.account && status?.accounts.find(account => account.id === pending.account)?.email
          ? ` · ${status?.accounts.find(account => account.id === pending.account)?.email}` : ""}
        {slotName(pending.slot_source) ? ` · 写入 ${slotName(pending.slot_source)}` : ""}
      </p>
      {pending.affected.length > 0 && <ul className="grid gap-0.5 text-xs text-slate">
        {pending.affected.map(([id, turn]) => <li key={id}>
          {turn === 0 ? "直发派单 · " : `第 ${turn} 回合 · `}<span className="tabular-nums">{id}</span>
        </li>)}
      </ul>}
      <div className="flex gap-2">
        <Button size="sm" disabled={action.busy} onClick={() => activate(agent, pending.account, pending)}>确认切换</Button>
        <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => setPending(undefined)}>取消</Button>
      </div>
    </div>;

  return <section aria-label="助手账号与额度" className="grid gap-4 border-t border-input pt-3">
    <h3 className="font-semibold">助手账号与额度</h3>
    {(action.error || notice) && <Notice error={!!action.error}>{action.error || notice}</Notice>}
    {providers.map(agent => <div key={agent} className="grid gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="font-medium">{agent}</h4>
        {agent !== "DeepSeek" && <Button type="button" size="sm" variant="secondary" disabled={action.busy}
          onClick={() => void action.run(async () => {
            await apiPost(endpoint, { action: "refresh", agent });
            window.dispatchEvent(new Event("assistant-account-changed"));
          })}>刷新额度</Button>}
      </div>
      {agent === "Codex" && <>
        <p className="text-sm">当前账号 · {codex?.accounts.find(account => account.id === codex.active)?.label || "本机 CLI 登录"}{codex?.identity ? ` · ${codex.identity}` : ""}</p>
        {accountRows(agent, codex)}
        <form className="flex flex-wrap gap-2" onSubmit={event => { event.preventDefault(); login(); }}>
          <Input aria-label="Codex 账号名称" placeholder="账号名称" maxLength={80} value={label} onChange={event => setLabel(event.target.value)} />
          <Button type="submit" size="sm" variant="secondary" disabled={action.busy || !!pending || !label.trim()}>添加账号并登录</Button>
        </form>
        {confirmDialog(agent, codex)}
      </>}
      {agent === "Antigravity" && <>
        <p className="text-sm">agy 当前登录 · {agy?.identity || "未检测到"}{agy?.slot_source ? ` · ${agy.slot_source === "file" ? "令牌文件" : "Windows 凭据"}` : ""}</p>
        {agy?.supported === false && <p className="text-sm text-muted-foreground">仅支持 Windows；macOS 走 Keychain、Linux 走 Secret Service，尚未接入。</p>}
        {agy?.error && <Notice error>{agy.error}</Notice>}
        {accountRows(agent, agy)}
        {agy?.supported !== false && <form className="flex flex-wrap gap-2" onSubmit={event => { event.preventDefault(); saveCurrent(); }}>
          <Input aria-label="Antigravity 账号名称" placeholder="账号名称" maxLength={80} value={label} onChange={event => setLabel(event.target.value)} />
          <Button type="submit" size="sm" variant="secondary" disabled={action.busy || !!pending || !label.trim() || !agy?.identity}>保存当前 agy 登录</Button>
        </form>}
        {confirmDialog(agent, agy)}
      </>}
      {agent === "DeepSeek" && <DeepSeekEndpoints />}
      <AssistantQuota status={statuses[agent]} pending={loading} />
    </div>)}
  </section>;
}

export function hasAssistantStatus(name: string) {
  return providers.includes(name);
}
