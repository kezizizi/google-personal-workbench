import { useEffect, useState } from "react";
import { apiGet, apiPost } from "@/lib/api";
import { Button, Input, Select } from "./ui/controls";
import { Notice, useAction } from "./shared";

const endpoint = "/api/endpoint-profiles";

type BalanceLine = { label: string; amount: number; unit: string };
type Balance = { available: boolean; lines: BalanceLine[]; error?: string; observed_at?: string };
type Profile = {
  id: string; label: string; platform: string; platform_label: string; base_url: string; model: string;
  has_key: boolean; executable: boolean; active: boolean; balance: Balance;
};
type Platform = { id: string; label: string; base_url: string; executable: boolean };
type Snapshot = { active: string; profiles: Profile[]; platforms: Platform[] };
type Preview = { agent: string; active: string; account: string; affected: [string, number][]; slot_digest: string };

const when = (value?: string) => value ? new Date(value).toLocaleString() : "未知";

const money = (line: BalanceLine) =>
  `${line.label} ${line.unit ? `${line.unit} ` : ""}${Number.isInteger(line.amount) ? line.amount : line.amount.toFixed(2)}`;

/**
 * The platform DeepSeek is billed to. Deliberately not an account: DeepSeek's
 * adapter exposes no login, so this is the only way to choose between the
 * official API, Bohrium and anything else the user has a key for.
 */
export function DeepSeekEndpoints() {
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [label, setLabel] = useState("");
  const [platform, setPlatform] = useState("deepseek");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [key, setKey] = useState("");
  const [pending, setPending] = useState<Preview>();
  const action = useAction();

  const load = () => apiGet<Snapshot>(endpoint).then(setSnapshot).catch(() => setSnapshot(undefined));
  useEffect(() => { void load(); }, []);

  const run = (work: () => Promise<unknown>) => void action.run(async () => {
    await work();
    await load();
  });

  const save = () => run(async () => {
    await apiPost(endpoint, { action: "save", label, platform, base_url: baseUrl, model, key });
    setLabel(""); setBaseUrl(""); setModel(""); setKey("");
  });

  const activate = (profile: string, confirmation?: Preview) => run(async () => {
    const { switched, ...preview } = await apiPost<Preview & { switched: boolean }>(
      endpoint, { action: "switch", profile, confirmation });
    if (!switched) { setPending(preview); return; }
    setPending(undefined);
    window.dispatchEvent(new Event("assistant-account-changed"));
  });

  const selected = snapshot?.platforms.find(item => item.id === platform);

  return <div className="grid gap-2">
    {(action.error) && <Notice error>{action.error}</Notice>}
      <p className="text-sm">
        当前平台 · {snapshot?.profiles.find(item => item.id === snapshot.active)?.label || "跟随 Harness 本机配置"}
      </p>
      {snapshot?.profiles.some(item => !item.executable) && <p className="text-xs text-muted-foreground">
        标为「不可启用」的平台本机执行尚未接入：档案会保存、能查余额，但不参与派单，也不能设为生效。
      </p>}
    {snapshot?.profiles.map(profile => <div className="grid gap-0.5" key={profile.id}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="mr-auto text-sm">
          {profile.label} · {profile.platform_label}
          {profile.executable ? "" : "（该平台未接入本机执行）"}
        </span>
        {profile.active ? <span className="text-xs text-muted-foreground">已生效</span> : <>
          {profile.executable
            ? <Button size="sm" variant="secondary" disabled={action.busy || !!pending}
              onClick={() => activate(profile.id)}>启用</Button>
            : <span className="text-xs text-muted-foreground">不可启用 · 未接入本机执行</span>}
          <Button size="sm" variant="ghost" disabled={action.busy || !!pending}
            onClick={() => run(() => apiPost(endpoint, { action: "remove", profile: profile.id }))}>删除</Button>
        </>}
      </div>
      <p className="text-xs text-slate">
        {profile.base_url}{profile.model ? ` · ${profile.model}` : ""}{profile.has_key ? "" : " · 未保存密钥"}
      </p>
      <p className="text-xs text-slate">
        {profile.balance.available
          ? profile.balance.lines.map(money).join(" · ")
          : `余额未知${profile.balance.error ? ` · ${profile.balance.error}` : ""}`}
        {profile.balance.available ? ` · 更新 ${when(profile.balance.observed_at)}` : ""}
      </p>
    </div>)}
    {pending?.agent === "DeepSeek" && <div role="group" aria-label="确认切换 DeepSeek 平台"
      className="grid gap-2 rounded-node border border-input p-3">
      <p className="text-sm">
        {pending.affected.length
          ? `启用 ${snapshot?.profiles.find(item => item.id === pending.account)?.label || "该平台"} 将中断以下 ${pending.affected.length} 个运行，保留已有输出：`
          : `启用 ${snapshot?.profiles.find(item => item.id === pending.account)?.label || "该平台"} 当前没有正在运行的会话，切换会立即生效。`}
      </p>
      {pending.affected.length > 0 && <ul className="grid gap-0.5 text-xs text-slate">
        {pending.affected.map(([id, turn]) => <li key={id}>
          {turn === 0 ? "直发派单 · " : `第 ${turn} 回合 · `}<span className="tabular-nums">{id}</span>
        </li>)}
      </ul>}
      <div className="flex gap-2">
        <Button size="sm" disabled={action.busy} onClick={() => activate(pending.account, pending)}>确认切换</Button>
        <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => setPending(undefined)}>取消</Button>
      </div>
    </div>}
    <form className="grid gap-2" onSubmit={event => { event.preventDefault(); save(); }}>
      <div className="flex flex-wrap gap-2">
        <Input aria-label="平台名称" placeholder="档案名称" maxLength={80} value={label}
          onChange={event => setLabel(event.target.value)} />
        <Select aria-label="平台" value={platform} onChange={event => {
          setPlatform(event.target.value);
          setBaseUrl(snapshot?.platforms.find(item => item.id === event.target.value)?.base_url || "");
        }}>
          {snapshot?.platforms.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
        </Select>
      </div>
      <Input aria-label="接口地址" placeholder={selected?.base_url || "https://…/v1"} value={baseUrl}
        onChange={event => setBaseUrl(event.target.value)} />
      <div className="flex flex-wrap gap-2">
        <Input aria-label="默认模型" placeholder="默认模型（可留空）" value={model}
          onChange={event => setModel(event.target.value)} />
        <Input aria-label="API 密钥" type="password" autoComplete="off" placeholder="API 密钥"
          value={key} onChange={event => setKey(event.target.value)} />
        <Button type="submit" size="sm" variant="secondary"
          disabled={action.busy || !!pending || !label.trim()}>保存平台档案</Button>
      </div>
      <p className="text-xs text-muted-foreground">
        密钥用 DPAPI 密封在本机；余额按各平台自己的接口查，查不到就写明原因。硅基流动等平台本机执行尚未接入，档案会保存但不参与派单。
      </p>
    </form>
  </div>;
}
