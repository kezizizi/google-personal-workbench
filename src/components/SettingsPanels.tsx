import { useEffect, useState } from "react";
import { apiGet, apiPost } from "@/lib/api";
import type { Overview, Setup } from "@/lib/model";
import { Badge, Button, Checkbox, Input, Select, Separator, Switch } from "./ui/controls";
import { Tabs } from "./ui/overlays";
import { Field, Notice, useAction } from "./shared";

const tabs = [{ value: "messages", label: "消息来源" }, { value: "ai", label: "AI 与分工" },
  { value: "google", label: "Google 与同步" }, { value: "tools", label: "本机工具与技能" },
  { value: "time", label: "时区与更新" }, { value: "legacy", label: "旧数据迁移" }];
type Report = Record<string, unknown>;
function ReportView({ data }: { data: Report }) {
  return <pre className="max-h-56 overflow-auto whitespace-pre-wrap break-all rounded-input bg-secondary p-3 font-mono text-xs">{JSON.stringify(data, null, 2)}</pre>;
}
type SyncPreview = { direction: string; idempotency_key: string; remote_count: number; local: object[]; create_count?: number; update_count?: number;
  conflict_detail?: { id: string; name?: string; resolution: string }[]; conflict_policy?: string; cards?: Record<string, number>; targets?: { name?: string; count?: number }[] };
type Receipt = { direction: string; completed_at?: string; status?: string; state?: string; counts?: Record<string, number>;
  items?: { name?: string; state?: string; error?: string }[]; warnings?: string[] };
const directions: Record<string, string> = { push: "推送本地日程", pull: "从 Google 拉取", cards: "推送卡片状态" };
const outcome: Record<string, string> = { created: "已创建", updated: "已更新", skipped: "已跳过", failed: "失败", conflict: "冲突", completed: "已完成", partial: "部分完成" };

export function SyncPanel({ overview, driveEnabled, refresh }: { overview?: Overview; driveEnabled?: boolean; refresh: () => Promise<void> }) {
  const [direction, setDirection] = useState("push");
  const [preview, setPreview] = useState<SyncPreview>();
  const [receipts, setReceipts] = useState<Receipt[]>();
  const action = useAction();
  const enabled = overview?.google_capabilities.enabled === true;
  const drive = driveEnabled ?? overview?.drive_sync.enabled ?? overview?.google_capabilities.drive;
  return <div className="grid gap-3">
    {!enabled && <Notice>Google 未启用，日程与卡片保存在本机。</Notice>}
    {action.error && <Notice error>{action.error}</Notice>}
    <div className="flex flex-wrap gap-2">
      <Select aria-label="同步方向" value={direction} disabled={!enabled || action.busy} onChange={event => { setDirection(event.target.value); setPreview(undefined); }}>
        {Object.entries(directions).map(([value, label]) => <option value={value} key={value} disabled={value === "cards" && !drive}>{label}</option>)}
      </Select>
      <Button disabled={!enabled || action.busy || (direction === "cards" && !drive)} onClick={() => void action.run(async () => {
        setPreview(undefined);
        setPreview(await apiPost<SyncPreview>("/api/sync/manual/preview", { direction }));
      })}>预览变更</Button>
      <Button variant="secondary" disabled={action.busy} onClick={() => void action.run(async () => {
        setReceipts((await apiGet<{ receipts: Receipt[] }>("/api/sync/manual/receipts?limit=10")).receipts);
      })}>查看回执</Button>
    </div>
    {preview && <section className="grid gap-2 rounded-node bg-secondary p-4 text-sm">
      <h3 className="font-semibold">{directions[preview.direction]}</h3>
      {preview.direction === "cards" ? <p>行动卡 {preview.cards?.projects ?? 0} 张</p> : <p>{preview.direction === "push" ?
        `新建 ${preview.create_count ?? 0} 项 · 更新 ${preview.update_count ?? 0} 项` : `远端 ${preview.remote_count} 项`} · 本地 {preview.local.length} 项</p>}
      {!!preview.targets?.length && <p>{preview.targets.map(target => [target.name, target.count].filter(part => part !== undefined).join(" · ")).join("、")}</p>}
      <p>冲突 {preview.conflict_detail?.length || 0} 项</p>
      {preview.conflict_detail?.map(row => <p key={row.id} className="text-clay">{row.name || row.id} · {outcome[row.resolution] || row.resolution}</p>)}
      {preview.conflict_policy && <p className="text-slate">{preview.conflict_policy}</p>}
      <Button className="justify-self-start" disabled={!enabled || action.busy || (preview.direction === "cards" && !drive)} onClick={() => void action.run(async () => {
        const result = await apiPost<{ receipt: Receipt }>("/api/sync/manual/confirm", {
          direction: preview.direction, confirmed: true, idempotency_key: preview.idempotency_key,
        });
        setPreview(undefined);
        setReceipts([result.receipt]);
        await refresh();
      })}>确认同步</Button>
    </section>}
    {receipts && (!receipts.length ? <Notice>暂无同步回执。</Notice> : receipts.map((receipt, index) => <article key={index} className="grid gap-1 rounded-node bg-secondary p-3 text-sm">
      <p className="font-semibold">{directions[receipt.direction]} · {outcome[receipt.state || receipt.status || ""] || "回执"}</p>
      {receipt.completed_at && <p className="text-slate">{receipt.completed_at.slice(0, 16).replace("T", " ")}</p>}
      {receipt.counts && <p>{Object.entries(receipt.counts).map(([key, count]) => `${outcome[key] || key} ${count} 项`).join(" · ")}</p>}
      {receipt.items?.map((item, itemIndex) => <p key={itemIndex}>{[item.name, outcome[item.state || ""], item.error].filter(Boolean).join(" · ")}</p>)}
      {receipt.warnings?.map(warning => <Notice key={warning}>{warning}</Notice>)}
    </article>))}
  </div>;
}

export function SettingsPanel({ setup, overview, refresh, initial = "messages" }: { setup?: Setup; overview?: Overview; refresh: () => Promise<void>; initial?: string }) {
  const [tab, setTab] = useState(initial);
  const [message, setMessage] = useState("");
  const [report, setReport] = useState<Report>();
  const [migration, setMigration] = useState<Report>();
  const [client, setClient] = useState<File>();
  const [wechat, setWechat] = useState(!!setup?.settings.wechat);
  const [frequency, setFrequency] = useState(setup?.settings.frequency || "manual");
  const [automation, setAutomation] = useState(!!setup?.settings.wechat_automation);
  const [timezone, setTimezone] = useState(setup?.settings.time_zone || "auto");
  const [briefMode, setBriefMode] = useState(setup?.settings.brief_mode || "daily");
  const [briefTime, setBriefTime] = useState(setup?.settings.brief_time || "09:00");
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const [key, setKey] = useState("");
  const [customApi, setCustomApi] = useState("");
  const [agents, setAgents] = useState(setup?.settings.tools || []);
  const action = useAction();

  useEffect(() => {
    if (tab !== "legacy") return;
    void action.run(async () => { setMigration(await apiGet<Report>("/api/migration/legacy")); });
  }, [tab]);

  const post = (path: string, payload: object = {}, showReport = false) => action.run(async () => {
    setMessage("");
    const result = await apiPost<Report & { warning?: string; message?: string }>("/api/" + path, payload);
    if (showReport) setReport(result);
    setMessage(result.warning || result.message || "操作已完成");
    await refresh();
  });
  return <Tabs items={tabs} value={tab} onChange={value => { setTab(value); setReport(undefined); setMessage(""); }}>
    <div className="grid gap-3">
      {(action.error || message) && <Notice error={!!action.error}>{action.error || message}</Notice>}
      {tab === "messages" && <>
        <Switch checked={wechat} onCheckedChange={setWechat} label="启用微信采集" />
        <Switch checked={automation} onCheckedChange={setAutomation} disabled={!wechat} label="开启自动整理" />
        <Field label="采集频率"><Select value={frequency} onChange={event => setFrequency(event.target.value)} disabled={!wechat}>
          <option value="manual">手动</option><option value="two_hours">每两小时</option><option value="morning_evening">早晚各一次</option>
          {frequency === "custom" && <option value="custom">现有自定义频率</option>}
        </Select></Field>
        <div className="flex flex-wrap gap-2"><Button disabled={action.busy} onClick={() => void post("setup/messages", {
          wechat, automation, frequency, ...(frequency === "custom" ? { custom_mode: setup?.settings.custom_mode,
            custom_hours: setup?.settings.custom_hours, custom_times: setup?.settings.custom_times } : {}),
        })}>保存消息来源</Button>
        <Button variant="secondary" disabled={action.busy} onClick={() => void post("setup/probe-wechat", {}, true)}>检测采集工具</Button>
        <Button variant="secondary" disabled={action.busy} onClick={() => void post("setup/install-wechat-collector", {}, true)}>安装采集工具</Button></div>
      </>}
      {tab === "ai" && <>
        <Badge className="w-fit" tone={setup?.model_label ? "sage" : "neutral"}>{setup?.model_label || "内置助手模型未配置"}</Badge>
        <div className="flex flex-wrap gap-3">{Object.entries(setup?.catalog || {}).map(([name, api]) => <Checkbox key={name}
          label={name} checked={agents.includes(name)} onChange={checked => setAgents(current => checked ? [...current, name] : current.filter(agent => agent !== name))} />)}</div>
        <Button className="justify-self-start" disabled={action.busy} onClick={() => void post("setup/ai", { selected: agents, preserve_routes: true })}>保存可用助手</Button>
        <Separator />
        <Field label="API 服务"><Select value={provider} onChange={event => setProvider(event.target.value)}>
          <option value="">选择服务</option>{Object.entries(setup?.catalog || {}).filter(([, api]) => api).map(([name]) => <option key={name}>{name}</option>)}
        </Select></Field>
        <Field label="模型名称"><Input value={model} onChange={event => setModel(event.target.value)} /></Field>
        <Field label="API 密钥"><Input type="password" autoComplete="off" value={key} onChange={event => setKey(event.target.value)} /></Field>
        <Field label="自定义端点"><Input value={customApi} onChange={event => setCustomApi(event.target.value)} /></Field>
        <Button className="justify-self-start" disabled={action.busy || !provider || !model.trim()} onClick={() => void action.run(async () => {
          await apiPost("/api/setup/credential", { provider, key, builtin_model: model.trim(), ...(customApi.trim() && { custom_api: customApi.trim() }) });
          setKey("");
          setMessage("模型连接已保存");
          await refresh();
        })}>测试并保存模型</Button>
      </>}
      {tab === "google" && <>
        <Switch checked={setup?.settings.google_enabled ?? !!overview?.google_capabilities.enabled} disabled={action.busy || !setup} label="Google 总开关"
          onCheckedChange={enabled => void post("settings/google-preferences", { google_enabled: enabled })} />
        <Switch checked={setup?.settings.drive_enabled ?? !!overview?.drive_sync.enabled} disabled={action.busy || !setup} label="Drive 独立开关"
          onCheckedChange={enabled => void post("settings/google-preferences", { drive_enabled: enabled })} />
        <Field label="日程模式"><Select value={setup?.settings.schedule_mode || "local"} disabled={action.busy || !setup}
          onChange={event => void post("setup/schedule", { mode: event.target.value })}><option value="local">本地日程</option>
          <option value="google" disabled={!setup?.google_linked || !setup?.settings.google_enabled}>Google 日程</option></Select></Field>
        <Field label="OAuth 客户端配置"><Input type="file" accept=".json,application/json" onChange={event => setClient(event.target.files?.[0])} /></Field>
        <Button className="justify-self-start" disabled={action.busy || (!client && !setup?.google_has_client)} onClick={() => void action.run(async () => {
          const payload = client ? { client: JSON.parse(await client.text()), services: { calendar: true, tasks: true } } : { reuse_saved: true };
          const result = await apiPost<{ url?: string }>("/api/setup/google", { enabled: true, ...payload });
          if (result.url) location.assign(result.url);
          else await refresh();
        })}>授权 Google</Button>
      </>}
      {tab === "tools" && <div className="flex flex-wrap gap-2">
        <Button disabled={action.busy} onClick={() => void post("setup/detect-agents", {}, true)}>探测本机助手</Button>
        <Button variant="secondary" disabled={action.busy} onClick={() => void post("setup/install-skill", {}, true)}>安装工作台技能</Button>
      </div>}
      {tab === "time" && <>
        <Field label="时区"><Input value={timezone} placeholder="auto" onChange={event => setTimezone(event.target.value)} /></Field>
        <Button className="justify-self-start" disabled={action.busy || !timezone.trim()} onClick={() => void post("setup/timezone", {
          time_zone: timezone.trim(), browser_time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        })}>保存时区</Button>
        <Separator />
        <Field label="简报生成"><Select value={briefMode} onChange={event => setBriefMode(event.target.value)}><option value="daily">每日定时</option>
          <option value="wechat">微信采集后</option><option value="off">关闭定时生成</option></Select></Field>
        <Field label="每日生成时间"><Input type="time" value={briefTime} onChange={event => setBriefTime(event.target.value)} /></Field>
        <div className="flex flex-wrap gap-2"><Button disabled={action.busy || !briefTime} onClick={() => void post("setup/brief", { mode: briefMode, time: briefTime })}>保存简报设置</Button>
        <Button variant="secondary" disabled={action.busy} onClick={() => void post("update", {}, true)}>检查更新</Button></div>
      </>}
      {tab === "legacy" && <>
        {migration ? <ReportView data={migration} /> : <Notice>正在读取旧数据迁移预览。</Notice>}
        <Button className="justify-self-start" disabled={action.busy || !migration} onClick={() => void action.run(async () => {
          setMigration(await apiPost<Report>("/api/migration/legacy", { dry_run: false }));
          setMessage("迁移执行结束，请核对结果。");
          await refresh();
        })}>确认迁移</Button>
      </>}
      {report && <ReportView data={report} />}
    </div>
  </Tabs>;
}
