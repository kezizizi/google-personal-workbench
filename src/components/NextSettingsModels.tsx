import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { AssistantStatus, BalanceLine, Preview, Snapshot, SwitchPreview } from "@/lib/apiTypes";
import type { ModelSource, Setup } from "@/lib/model";
import { formatDateTime } from "@/lib/nextSettings";
import { useAssistantStatus } from "./AssistantAccounts";
import { useAction } from "./shared";
import { NextButton, NextSelect } from "./next-ui";
import { ConfirmBar, Pill, ReasonButton, SettingsField, SettingsNotice, SettingsSection } from "./NextSettingsParts";

type Toast = (text: string, tone?: "default" | "danger") => void;
const sources: { value: ModelSource; label: string }[] = [
  { value: "api", label: "API 服务" }, { value: "claude", label: "Claude Code 订阅" }, { value: "codex", label: "Codex 订阅" },
];
const endpoints = [["硅基流动", "https://api.siliconflow.cn/v1"], ["玻尔", "https://openapi.dp.tech/openapi/v1"],
  ["DeepSeek", "https://api.deepseek.com/v1"], ["OpenRouter", "https://openrouter.ai/api/v1"]] as const;
const providers = ["Codex", "Antigravity", "DeepSeek"];
const money = (line: BalanceLine) => `${line.label} ${line.unit ? `${line.unit} ` : ""}${Number.isInteger(line.amount) ? line.amount : line.amount.toFixed(2)}`;
const slotName = (source?: string) => source === "file" ? "令牌文件" : source === "windows-credential" ? "Windows 凭据" : "";

function destination(source: ModelSource, settings?: Setup["settings"]) {
  if (source === "claude") return "Anthropic";
  if (source === "codex") return "OpenAI";
  if (!settings?.builtin_model) return "";
  if (settings.custom_api) { try { return new URL(settings.custom_api).host; } catch { return ""; } }
  return settings.builtin_provider || settings.provider || "";
}

function ModelSources({ setup, refresh, toast }: { setup?: Setup; refresh: () => Promise<void>; toast: Toast }) {
  const savedChat = setup?.settings.conversation_model_source ?? "api";
  const savedBackground = setup?.settings.background_model_source ?? "follow";
  const [chat, setChat] = useState<ModelSource>(savedChat);
  const [background, setBackground] = useState<ModelSource | "follow">(savedBackground);
  const action = useAction();
  useEffect(() => { setChat(savedChat); setBackground(savedBackground); }, [savedChat, savedBackground]);
  const chatDest = destination(chat, setup?.settings);
  const bgDest = destination(background === "follow" ? chat : background, setup?.settings);
  const unchanged = savedChat === chat && savedBackground === background;
  const options = <>{sources.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
    <option value="agy" disabled>Antigravity 订阅 · 暂不可用</option></>;
  const missing = !chatDest || !bgDest;
  return <SettingsSection title="模型来源" data-feature="SETTINGS-04.01">
    <div className="next-settings-grid2">
      <SettingsField label="对话"><NextSelect aria-label="对话" disabled={action.busy} value={chat} onChange={event => setChat(event.target.value as ModelSource)}>{options}</NextSelect></SettingsField>
      <SettingsField label="后台工作"><NextSelect aria-label="后台工作" disabled={action.busy} value={background} onChange={event => setBackground(event.target.value as ModelSource | "follow")}>
        <option value="follow">跟随对话</option>{options}</NextSelect></SettingsField>
    </div>
    <p className="next-settings-hint">{chatDest ? `对话会发送本轮所用的工作台上下文至 ${chatDest}` : "对话来源还没配置，请在下方配置 API 服务"}
      {bgDest ? `；后台工作会发送分析所需的消息、简报和派单上下文至 ${bgDest}。` : missing ? "；后台工作同样需要先配置 API 服务。" : "。"}</p>
    <SettingsNotice error={action.error} />
    <ReasonButton variant="primary" className="justify-self-start" disabled={action.busy} reason={!setup ? "设置还在读取" : unchanged ? "没有修改，无需保存" : undefined}
      onClick={() => void action.run(async () => {
        await api.saveModelSources({ conversation_model_source: chat, background_model_source: background });
        await refresh();
        toast("模型来源已保存");
      })}>保存模型来源</ReasonButton>
  </SettingsSection>;
}

function ApiService({ setup, refresh, toast }: { setup?: Setup; refresh: () => Promise<void>; toast: Toast }) {
  const [customApi, setCustomApi] = useState(setup?.settings.custom_api || "");
  const [model, setModel] = useState(setup?.settings.builtin_model || "");
  const [key, setKey] = useState("");
  const action = useAction();
  useEffect(() => {
    if (setup?.settings.custom_api) setCustomApi(current => current || setup.settings.custom_api || "");
    if (setup?.settings.builtin_model) setModel(current => current || setup.settings.builtin_model || "");
  }, [setup?.settings.custom_api, setup?.settings.builtin_model]);
  const missing = !customApi.trim() ? "先填写接口地址" : !model.trim() ? "先填写模型名称" : undefined;
  return <SettingsSection title="API 服务" description="支持 OpenAI 兼容接口。" data-feature="SETTINGS-04.02"
    actions={<Pill tone={setup?.settings.builtin_model ? "success" : "neutral"}>{setup?.settings.builtin_model || "未配置"}</Pill>}>
    <SettingsField label="接口地址 Base URL"><input className="next-field-input" value={customApi} placeholder="https://api.siliconflow.cn/v1" onChange={event => setCustomApi(event.target.value)} /></SettingsField>
    <div className="next-settings-row"><span className="next-settings-hint">常用接口示例：</span>
      {endpoints.map(([label, url]) => <NextButton key={label} size="sm" onClick={() => setCustomApi(url)}>{label}</NextButton>)}</div>
    <SettingsField label="模型名称"><input className="next-field-input" value={model} placeholder="例如 deepseek-ai/DeepSeek-V3" onChange={event => setModel(event.target.value)} /></SettingsField>
    <SettingsField label="API 密钥" hint="密钥不会回显；留空沿用已保存的密钥。"><input className="next-field-input" type="password" autoComplete="off" value={key} placeholder="输入接口密钥" onChange={event => setKey(event.target.value)} /></SettingsField>
    <SettingsNotice error={action.error} />
    <ReasonButton variant="primary" className="justify-self-start" disabled={action.busy} reason={missing}
      onClick={() => void action.run(async () => {
        await api.saveCredential({ provider: "OpenAI 兼容", key, builtin_model: model.trim(), custom_api: customApi.trim() });
        setKey("");
        toast("模型连接已保存");
        await refresh();
      })}>{action.busy ? "正在测试…" : "测试并保存模型"}</ReasonButton>
  </SettingsSection>;
}

function Quota({ status, pending }: { status?: AssistantStatus; pending?: boolean }) {
  if (pending && !status) return <p className="next-settings-hint">正在核实额度…</p>;
  return <div className="next-settings-hint">
    {status?.quota.length ? <ul>{status.quota.map((q, i) => <li key={i}>{q.label} · 剩余 {Math.round(q.remaining)}% · 重置 {formatDateTime(q.reset_at)}</li>)}</ul>
      : <p>额度暂时读不到{status?.error ? `：${status.error}` : ""}</p>}
    {status && <p>更新 {formatDateTime(status.observed_at)}</p>}
  </div>;
}

function DeepSeek({ toast }: { toast: Toast }) {
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [label, setLabel] = useState("");
  const [platform, setPlatform] = useState("deepseek");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [key, setKey] = useState("");
  const [pending, setPending] = useState<Preview>();
  const action = useAction();
  const load = () => api.endpointProfiles().then(setSnapshot).catch(() => setSnapshot(undefined));
  useEffect(() => { void load(); }, []);
  const run = (work: () => Promise<unknown>) => void action.run(async () => { await work(); await load(); });
  const activate = (profile: string, confirmation?: Preview) => run(async () => {
    const { switched, ...preview } = await api.switchEndpointProfile({ action: "switch", profile, confirmation });
    if (!switched) { setPending(preview); return; }
    setPending(undefined);
    toast("DeepSeek 生效平台已切换");
    window.dispatchEvent(new Event("assistant-account-changed"));
  });
  const selected = snapshot?.platforms.find(item => item.id === platform);
  const target = snapshot?.profiles.find(item => item.id === pending?.account)?.label || "该平台";
  const formReason = pending ? "先处理上面的切换确认" : !label.trim() ? "先填写档案名称" : undefined;
  return <div className="next-settings-stack" data-feature="SETTINGS-04.04">
    <SettingsNotice error={action.error} />
    {!snapshot?.profiles.some(item => item.id === snapshot.active) && <p className="next-settings-text">当前平台 · 跟随 Harness 本机配置</p>}
    {snapshot?.profiles.some(item => !item.executable) && <p className="next-settings-hint">标为「不可启用」的平台本机执行尚未接入：档案会保存、能查余额，但不参与派单，也不能设为生效。</p>}
    {snapshot?.profiles.map(profile => <div key={profile.id} className="next-settings-card">
      <div className="next-settings-row next-settings-between">
        <span className="next-settings-card-title">{profile.label}<span className="next-settings-hint"> · {profile.platform_label}</span></span>
        {profile.active ? <Pill tone="success">已生效</Pill> : <span className="next-settings-row">
          {profile.executable ? <ReasonButton size="sm" disabled={action.busy} reason={pending ? "先处理上面的切换确认" : undefined} onClick={() => activate(profile.id)}>启用</ReasonButton>
            : <Pill>不可启用 · 未接入本机执行</Pill>}
          <ReasonButton size="sm" variant="danger-outline" disabled={action.busy} reason={pending ? "先处理上面的切换确认" : undefined}
            onClick={() => run(() => api.removeEndpointProfile({ action: "remove", profile: profile.id }))}>删除</ReasonButton>
        </span>}
      </div>
      <p className="next-settings-hint">{profile.base_url}{profile.model ? ` · ${profile.model}` : ""}{profile.has_key ? "" : " · 未保存密钥"}</p>
      <p className="next-settings-hint">{profile.balance.available ? `${profile.balance.lines.map(money).join(" · ")} · 更新 ${formatDateTime(profile.balance.observed_at)}`
        : `余额未知${profile.balance.error ? ` · ${profile.balance.error}` : ""}`}</p>
    </div>)}
    {pending?.agent === "DeepSeek" && <ConfirmBar label="确认切换 DeepSeek 平台" confirmLabel="确认切换" busy={action.busy}
      lines={[pending.affected.length ? `启用 ${target} 将中断以下 ${pending.affected.length} 个运行，保留已有输出：` : `启用 ${target} 当前没有正在运行的会话，切换会立即生效。`]}
      onConfirm={() => activate(pending.account, pending)} onCancel={() => setPending(undefined)}>
      {pending.affected.length > 0 && <ul className="next-settings-hint">{pending.affected.map(([id, turn]) => <li key={id}>{turn === 0 ? "直发派单 · " : `第 ${turn} 回合 · `}<span className="tabular-nums">{id}</span></li>)}</ul>}
    </ConfirmBar>}
    <form className="next-settings-card" aria-label="新增平台档案" onSubmit={event => { event.preventDefault(); if (formReason) return;
      run(async () => { await api.saveEndpointProfile({ action: "save", label, platform, base_url: baseUrl, model, key }); setLabel(""); setBaseUrl(""); setModel(""); setKey(""); }); }}>
      <p className="next-settings-card-title">新增平台档案</p>
      <div className="next-settings-grid2">
        <SettingsField label="档案名称"><input className="next-field-input" aria-label="平台名称" placeholder="档案名称" maxLength={80} value={label} onChange={event => setLabel(event.target.value)} /></SettingsField>
        <SettingsField label="平台"><NextSelect aria-label="平台" value={platform} onChange={event => { setPlatform(event.target.value); setBaseUrl(snapshot?.platforms.find(item => item.id === event.target.value)?.base_url || ""); }}>
          {snapshot?.platforms.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</NextSelect></SettingsField>
      </div>
      <SettingsField label="接口地址"><input className="next-field-input" aria-label="接口地址" placeholder={selected?.base_url || "https://…/v1"} value={baseUrl} onChange={event => setBaseUrl(event.target.value)} /></SettingsField>
      <div className="next-settings-grid2">
        <SettingsField label="默认模型"><input className="next-field-input" aria-label="默认模型" placeholder="可留空" value={model} onChange={event => setModel(event.target.value)} /></SettingsField>
        <SettingsField label="API 密钥"><input className="next-field-input" aria-label="API 密钥" type="password" autoComplete="off" placeholder="API 密钥" value={key} onChange={event => setKey(event.target.value)} /></SettingsField>
      </div>
      <p className="next-settings-hint">密钥用本机系统保护加密保存，不会回显；余额按各平台自己的接口查，查不到就写明原因。硅基流动等平台本机执行尚未接入，档案会保存但不参与派单。</p>
      <ReasonButton type="submit" size="sm" variant="primary" className="justify-self-start" disabled={action.busy} reason={formReason}>保存平台档案</ReasonButton>
    </form>
  </div>;
}

function Accounts({ refresh, toast }: { refresh: () => Promise<void>; toast: Toast }) {
  const { statuses, loading, reload } = useAssistantStatus(providers);
  const [codexLabel, setCodexLabel] = useState("");
  const [agyLabel, setAgyLabel] = useState("");
  const [pending, setPending] = useState<SwitchPreview>();
  const action = useAction();
  const codex = statuses.Codex;
  const agy = statuses.Antigravity;
  const login = (account = "") => void action.run(async () => {
    await api.loginAssistantAccount({ action: "login", agent: "Codex", account, label: codexLabel });
    setCodexLabel(""); toast("请在浏览器中完成 Codex 登录，返回工作台后点击启用。"); reload();
  });
  const saveCurrent = () => void action.run(async () => {
    await api.saveAssistantAccount({ action: "save", agent: "Antigravity", label: agyLabel });
    setAgyLabel(""); toast("已保存 agy 当前登录，可在需要时切回。"); reload();
  });
  const remove = (agent: string, account: string) => void action.run(async () => { await api.removeAssistantAccount({ action: "remove", agent, account }); reload(); });
  const activate = (agent: string, account: string, confirmation?: SwitchPreview) => void action.run(async () => {
    const { switched, ...preview } = await api.switchAssistantAccount({ action: "switch", agent, account, confirmation });
    if (!switched) { setPending(preview); return; }
    setPending(undefined);
    toast(`${agent} 生效账号已切换`);
    window.dispatchEvent(new Event("assistant-account-changed"));
    await refresh();
  });
  const hold = pending ? "先处理上面的切换确认" : undefined;
  const rowsFor = (agent: string, status?: AssistantStatus) => status?.accounts.map(account => <div key={account.id} className="next-settings-row next-settings-between">
    <span className="next-settings-text">{account.label}{account.email ? ` · ${account.email}` : ""}</span>
    {status.active === account.id ? <Pill tone="success">已生效</Pill> : <span className="next-settings-row">
      {agent === "Codex" && <ReasonButton size="sm" disabled={action.busy} reason={hold} onClick={() => login(account.id)}>登录</ReasonButton>}
      <ReasonButton size="sm" disabled={action.busy} reason={hold} onClick={() => activate(agent, account.id)}>启用</ReasonButton>
      <ReasonButton size="sm" variant="danger-outline" disabled={action.busy} reason={hold} onClick={() => remove(agent, account.id)}>删除</ReasonButton>
    </span>}
  </div>);
  const confirm = (agent: string, status?: AssistantStatus) => pending?.agent === agent && (() => {
    const account = status?.accounts.find(item => item.id === pending.account);
    return <ConfirmBar label={`确认切换 ${agent} 账号`} confirmLabel="确认切换" busy={action.busy}
      lines={[pending.affected.length ? `启用 ${account?.label || "该账号"} 将中断以下 ${pending.affected.length} 个运行，保留已有输出：` : `启用 ${account?.label || "该账号"} 当前没有正在运行的会话，切换会立即生效。`,
        `目标助手 ${agent}${account?.email ? ` · ${account.email}` : ""}${slotName(pending.slot_source) ? ` · 写入 ${slotName(pending.slot_source)}` : ""}`]}
      onConfirm={() => activate(agent, pending.account, pending)} onCancel={() => setPending(undefined)}>
      {pending.affected.length > 0 && <ul className="next-settings-hint">{pending.affected.map(([id, turn]) => <li key={id}>{turn === 0 ? "直发派单 · " : `第 ${turn} 回合 · `}<span className="tabular-nums">{id}</span></li>)}</ul>}
    </ConfirmBar>;
  })();
  const refreshButton = (agent: string) => <NextButton size="sm" disabled={action.busy} onClick={() => void action.run(async () => {
    await api.refreshAssistantAccount({ action: "refresh", agent });
    window.dispatchEvent(new Event("assistant-account-changed"));
  })}>刷新额度</NextButton>;
  const nameReason = (label: string, extra?: string) => hold ?? (!label.trim() ? "先填写账号名称" : extra);
  return <div className="next-settings-stack" data-feature="SETTINGS-04.03">
    <SettingsNotice error={action.error} />
    <SettingsSection title="Codex" actions={refreshButton("Codex")}>
      <p className="next-settings-text">当前账号 · {codex?.accounts.find(a => a.id === codex.active)?.label || "本机 CLI 登录"}{codex?.identity ? ` · ${codex.identity}` : ""}</p>
      {rowsFor("Codex", codex)}
      <form className="next-settings-row" onSubmit={event => { event.preventDefault(); if (!nameReason(codexLabel)) login(); }}>
        <input className="next-field-input next-settings-grow" aria-label="Codex 账号名称" placeholder="账号名称" maxLength={80} value={codexLabel} onChange={event => setCodexLabel(event.target.value)} />
        <ReasonButton type="submit" size="sm" disabled={action.busy} reason={nameReason(codexLabel)}>添加账号并登录</ReasonButton>
      </form>
      {confirm("Codex", codex)}
      <Quota status={codex} pending={loading} />
    </SettingsSection>
    <SettingsSection title="Antigravity" actions={refreshButton("Antigravity")}>
      <p className="next-settings-text">agy 当前登录 · {agy?.identity || "未检测到"}{agy?.slot_source ? ` · ${slotName(agy.slot_source)}` : ""}</p>
      {agy?.supported === false && <p className="next-settings-hint">仅支持 Windows；macOS 走 Keychain、Linux 走 Secret Service，尚未接入。</p>}
      <SettingsNotice error={agy?.error} />
      {rowsFor("Antigravity", agy)}
      {agy?.supported !== false && <form className="next-settings-row" onSubmit={event => { event.preventDefault(); if (!nameReason(agyLabel, !agy?.identity ? "还没检测到 agy 的当前登录" : undefined)) saveCurrent(); }}>
        <input className="next-field-input next-settings-grow" aria-label="Antigravity 账号名称" placeholder="账号名称" maxLength={80} value={agyLabel} onChange={event => setAgyLabel(event.target.value)} />
        <ReasonButton type="submit" size="sm" disabled={action.busy} reason={nameReason(agyLabel, !agy?.identity ? "还没检测到 agy 的当前登录" : undefined)}>保存当前 agy 登录</ReasonButton>
      </form>}
      {confirm("Antigravity", agy)}
      <Quota status={agy} pending={loading} />
    </SettingsSection>
    <SettingsSection title="DeepSeek" description="DeepSeek 没有账号登录，这里选择计费平台。"><DeepSeek toast={toast} /></SettingsSection>
  </div>;
}

export function NextSettingsModels({ setup, refresh, toast }: { setup?: Setup; refresh: () => Promise<void>; toast: Toast }) {
  return <div className="next-settings-stack">
    <ModelSources setup={setup} refresh={refresh} toast={toast} />
    <ApiService setup={setup} refresh={refresh} toast={toast} />
    <Accounts refresh={refresh} toast={toast} />
  </div>;
}
