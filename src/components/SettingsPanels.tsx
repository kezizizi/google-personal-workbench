import { useEffect, useRef, useState } from "react";
import { CheckCircle2, ChevronDown, CircleAlert, Copy, ExternalLink, Plus, Trash2, Upload } from "lucide-react";
import { apiGet, apiPost } from "@/lib/api";
import type { Overview, Setup } from "@/lib/model";
import { cn } from "@/lib/utils";
import { Badge, Button, Checkbox, Input, Select, Separator, Switch, Textarea } from "./ui/controls";
import { TimePicker } from "./ui/datetime";
import { Tabs } from "./ui/overlays";
import { useToast } from "./ui/toast";
import { Field, Notice, useAction } from "./shared";
import { WechatSessionRules } from "./WechatSessionRules";
import { AssistantAccountSettings } from "./AssistantAccounts";

const tabs = [{ value: "messages", label: "消息来源" }, { value: "ai", label: "AI 与分工" },
  { value: "google", label: "Google 与同步" }, { value: "tools", label: "本机工具与技能" },
  { value: "time", label: "时区与更新" }, { value: "legacy", label: "旧数据迁移" }];
type Report = Record<string, unknown>;
type RoutingRule = { name: string; agents: string[]; model: string; instruction: string };

function routingRules(setup?: Setup): Record<string, RoutingRule> {
  const custom = setup?.routing?._roles as Record<string, string> | undefined;
  const hidden = setup?.routing?._disabled_tasks as string[] | undefined;
  return Object.fromEntries(Object.entries({ ...setup?.roles, ...custom }).filter(([id]) => !hidden?.includes(id))
    .map(([id, name]) => {
      const row = setup?.routing?.[id] as (Partial<RoutingRule> & { agent?: string }) | undefined;
      return [id, { name, agents: row?.agents || (row?.agent && row.agent !== "手动选择" ? [row.agent] : []),
        model: row?.model || "", instruction: row?.instruction || "" }];
    }));
}
type InstalledTool = { label?: string; command?: string; path?: string };
const timeZones = [
  { value: "auto", label: "自动跟随浏览器时区" },
  { value: "Asia/Shanghai", label: "Asia/Shanghai（中国标准时间）" },
  { value: "Asia/Tokyo", label: "Asia/Tokyo（日本标准时间）" },
  { value: "Asia/Singapore", label: "Asia/Singapore（新加坡时间）" },
  { value: "Asia/Hong_Kong", label: "Asia/Hong_Kong（香港时间）" },
  { value: "UTC", label: "UTC（协调世界时）" },
  { value: "America/Los_Angeles", label: "America/Los_Angeles（美国太平洋时间）" },
  { value: "America/New_York", label: "America/New_York（美国东部时间）" },
  { value: "Europe/London", label: "Europe/London（英国时间）" },
  { value: "Europe/Paris", label: "Europe/Paris（中欧时间）" },
  { value: "Australia/Sydney", label: "Australia/Sydney（悉尼时间）" },
];

function HumanReport({ data, onGoLegacy, onOverwriteSkill }: { data: Report; onGoLegacy?: () => void; onOverwriteSkill?: () => void }) {
  const installed = Array.isArray(data.installed) ? (data.installed as InstalledTool[]) : null;
  if (installed) {
    return <div className="grid gap-2 rounded-node border border-[var(--border-hairline)] bg-secondary p-4 text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold">本机助手探测结果</span>
        <Badge tone="sage">已探测 {installed.length} 项</Badge>
      </div>
      {!installed.length ? <p className="text-slate">未检测到已安装的命令行助手，可先安装后重新探测。</p> :
        <div className="grid gap-2 sm:grid-cols-2">{installed.map((item, idx) => <div key={idx} className="flex items-center justify-between gap-2 rounded-input bg-card px-3 py-2 shadow-paper">
          <div className="min-w-0">
            <p className="truncate font-medium">{item.label || item.command || "本机助手"}</p>
            {item.command && <p className="truncate text-xs text-muted-foreground">命令 · {item.command}</p>}
          </div>
          <Badge tone="sage"><CheckCircle2 className="size-3" />已就绪</Badge>
        </div>)}</div>}
    </div>;
  }
  if ("available" in data && "ready" in data) {
    const ready = data.ready === true;
    return <div className="grid gap-2 rounded-node border border-[var(--border-hairline)] bg-secondary p-4 text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold">微信采集工具状态</span>
        <Badge tone={ready ? "sage" : "amber"}>{ready ? "已就绪" : "未配置完成"}</Badge>
      </div>
      <p className="text-slate">{typeof data.reason === "string" && data.reason ? data.reason : ready ? "微信采集工具可正常使用。" : "尚未检测到可用的微信采集工具。"}</p>
      {!ready && <div className="grid gap-1.5 pt-1">
        <p className="text-xs text-muted-foreground">若此前已在旧版或其他数据目录配置过微信采集，可核对当前实例的数据目录，或前往「旧数据迁移」导入。</p>
        {onGoLegacy && <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="secondary" onClick={onGoLegacy}>前往旧数据迁移</Button>
        </div>}
      </div>}
    </div>;
  }
  if ("actions" in data && "failures" in data) {
    const actions = Array.isArray(data.actions) ? (data.actions as unknown[]) : [];
    const failures = Array.isArray(data.failures) ? (data.failures as unknown[]) : [];
    const dryRun = data.dry_run === true;
    const applied = typeof data.applied === "number" ? data.applied : 0;
    const skipped = typeof data.skipped === "number" ? data.skipped : 0;
    return <div className="grid gap-2 rounded-node border border-[var(--border-hairline)] bg-secondary p-4 text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold">{dryRun ? "迁移预览结果" : "迁移执行结果"}</span>
        <Badge tone={failures.length ? "clay" : applied || actions.length ? "sage" : "neutral"}>
          {failures.length ? `失败 ${failures.length} 项` : dryRun ? (actions.length ? `待写入 ${actions.length} 项` : "无需迁移")
            : applied ? `已写入 ${applied} 项` : "无需迁移"}
        </Badge>
      </div>
      {!dryRun && <p className="text-slate">
        {applied ? `本次实际写入或合并 ${applied} 项文件` : "本次没有写入任何文件"}
        {skipped ? ` · 已跳过 ${skipped} 项（目标已有内容，保持不动）` : ""}
      </p>}
      {dryRun && !actions.length && !failures.length && <p className="text-slate">当前数据目录已是干净或最新状态，没有检测到需要导入的旧版配置。</p>}
      {actions.map((item, idx) => <p key={idx} className="flex items-center gap-1.5 text-slate"><CheckCircle2 className="size-3.5 shrink-0 text-primary" />{typeof item === "string" ? item : JSON.stringify(item)}</p>)}
      {failures.map((item, idx) => <p key={idx} className="flex items-center gap-1.5 text-clay"><CircleAlert className="size-3.5 shrink-0" />{typeof item === "string" ? item : JSON.stringify(item)}</p>)}
    </div>;
  }
  if (data.state === "exists" && onOverwriteSkill) {
    return <div className="grid gap-2 rounded-node border border-[var(--border-hairline)] bg-secondary p-4 text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold">已存在同名工作台技能，当前未覆盖</span>
        <Badge tone="amber">待确认</Badge>
      </div>
      {typeof data.target === "string" && data.target && <p className="break-all text-xs text-muted-foreground">目标目录 · {data.target}</p>}
      <div className="flex flex-wrap gap-2 pt-1">
        <Button size="sm" onClick={onOverwriteSkill}>覆盖升级技能</Button>
      </div>
    </div>;
  }
  const summary = typeof data.message === "string" ? data.message :
    typeof data.warning === "string" ? data.warning :
      data.available === false ? "当前已是最新版本，或暂未获取到更新信息。" : "操作已完成。";
  return <Notice>{summary}</Notice>;
}
type McpBindingRow = { agent: string; format: string; path: string; available: boolean; installed: boolean; note?: string; changed?: boolean };

function McpBindings() {
  const [rows, setRows] = useState<McpBindingRow[]>();
  const [server, setServer] = useState<{ name: string; command?: string }>();
  const [unsupported, setUnsupported] = useState<string[]>([]);
  const [prompt, setPrompt] = useState("");
  const [showPrompt, setShowPrompt] = useState(false);
  const [pending, setPending] = useState("");
  const [error, setError] = useState("");
  const toast = useToast();
  useEffect(() => {
    void apiGet<{ server?: { name: string; command?: string }; bindings?: McpBindingRow[]; unsupported?: string[]; prompt?: string }>("/api/mcp/bindings")
      .then(result => {
        setServer(result.server);
        setRows(result.bindings || []);
        setUnsupported(result.unsupported || []);
        setPrompt(result.prompt || "");
      })
      .catch(reason => setError(reason instanceof Error ? reason.message : String(reason)));
  }, []);
  const copyPrompt = async () => {
    try {
      await navigator.clipboard.writeText(prompt);
      toast("已复制：给任意 Agent 的 MCP 接入提示词", "success");
    } catch {
      toast("复制失败，请检查浏览器剪贴板权限", "error");
    }
  };
  const toggle = async (row: McpBindingRow, enabled: boolean) => {
    setPending(row.agent);
    setError("");
    try {
      const result = await apiPost<{ binding: McpBindingRow }>("/api/mcp/bindings", { agent: row.agent, enabled });
      setRows(current => (current || []).map(item => item.agent === row.agent ? { ...item, ...result.binding } : item));
      toast(enabled ? `已给 ${row.agent} 装载工作台 MCP` : `已从 ${row.agent} 移除工作台 MCP`, enabled ? "success" : "info");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setPending("");
    }
  };
  return <section className="grid gap-2.5 rounded-node border border-[var(--border-hairline)] bg-secondary p-3.5 text-sm">
    <div className="flex items-center justify-between gap-2">
      <span className="font-semibold">给 Agent 装载工作台 MCP</span>
      {server?.name && <Badge tone="neutral">{server.name}</Badge>}
    </div>
    <p className="text-xs leading-relaxed text-muted-foreground">
      装载后该助手下次启动就会带上工作台的行动卡片工具（列卡片、取派单上下文、回写步骤与进展），不必再手工粘贴配置；卸载只删这一条服务器，其它 MCP 配置与其余内容原样保留。
    </p>
    <div className="flex flex-wrap items-center gap-2">
      <Button size="sm" variant="secondary" disabled={!prompt} onClick={() => void copyPrompt()}>
        <Copy className="size-3.5" />一键复制给任意 Agent 的提示词
      </Button>
      <Button size="sm" variant="ghost" disabled={!prompt} onClick={() => setShowPrompt(value => !value)}>
        {showPrompt ? "收起提示词" : "看看这段提示词"}
      </Button>
      <span className="text-xs text-muted-foreground">粘给任意支持 MCP 的助手（Codex / Claude / Gemini / Cursor / DSH…），它就能自己接上同样的工具（路径已按本机写好）。</span>
    </div>
    {showPrompt && <pre className="max-h-60 overflow-auto whitespace-pre-wrap rounded-input bg-card p-3 text-xs leading-relaxed text-slate">{prompt}</pre>}
    {error && <Notice error>{error}</Notice>}
    {!rows ? <p className="text-xs text-slate">正在读取各助手的 MCP 配置…</p> : <div className="grid gap-1.5">
      {rows.map(row => <div key={row.agent} className="flex items-center justify-between gap-3 rounded-input bg-card px-3 py-2 shadow-paper">
        <div className="min-w-0">
          <p className="flex flex-wrap items-center gap-2 font-medium">{row.agent}{row.installed && <Badge tone="sage">已装载</Badge>}</p>
          <p className="truncate text-xs text-muted-foreground">{row.available ? row.path : row.note || row.path}</p>
        </div>
        {row.available
          ? <Button size="sm" variant="secondary" disabled={pending === row.agent}
            onClick={() => void toggle(row, !row.installed)}>{pending === row.agent ? "处理中…" : row.installed ? "卸载" : "装载"}</Button>
          : <span className="shrink-0 text-xs text-muted-foreground">不可用</span>}
      </div>)}
    </div>}
    {!!unsupported.length && <p className="text-xs leading-relaxed text-muted-foreground">
      {unsupported.join("、")} 没有稳定的 MCP 配置文件约定，这里不提供一键装载；可以用上面的提示词让它们自己接。
    </p>}
  </section>;
}

type SyncPreview = { direction: string; idempotency_key: string; remote_count: number; local: object[]; create_count?: number; update_count?: number;
  conflict_detail?: { id: string; name?: string; resolution: string }[]; conflict_policy?: string; cards?: Record<string, number>; targets?: { name?: string; count?: number }[] };
type Receipt = { direction: string; completed_at?: string; status?: string; state?: string; counts?: Record<string, number>;
  items?: { name?: string; state?: string; error?: string }[]; warnings?: string[] };
const directions: Record<string, string> = { push: "推送本地日程", pull: "从 Google 拉取", cards: "推送卡片状态", cards_pull: "从 Drive 拉取卡片状态" };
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
        {Object.entries(directions).map(([value, label]) => <option value={value} key={value} disabled={value.startsWith("cards") && !drive}>{label}</option>)}
      </Select>
      <Button disabled={!enabled || action.busy || (direction.startsWith("cards") && !drive)} onClick={() => void action.run(async () => {
        setPreview(undefined);
        setPreview(await apiPost<SyncPreview>("/api/sync/manual/preview", { direction }));
      })}>预览变更</Button>
      <Button variant="secondary" disabled={action.busy} onClick={() => void action.run(async () => {
        setReceipts((await apiGet<{ receipts: Receipt[] }>("/api/sync/manual/receipts?limit=10")).receipts);
      })}>查看回执</Button>
    </div>
    {preview && <section className="grid gap-2 rounded-node bg-secondary p-4 text-sm">
      <h3 className="font-semibold">{directions[preview.direction]}</h3>
      {preview.direction.startsWith("cards") ? <p>本机行动卡 {preview.cards?.projects ?? 0} 张</p> : <p>{preview.direction === "push" ?
        `新建 ${preview.create_count ?? 0} 项 · 更新 ${preview.update_count ?? 0} 项` : `远端 ${preview.remote_count} 项`} · 本地 {preview.local.length} 项</p>}
      {!!preview.targets?.length && <p>{preview.targets.map(target => [target.name, target.count].filter(part => part !== undefined).join(" · ")).join("、")}</p>}
      <p>冲突 {preview.conflict_detail?.length || 0} 项</p>
      {preview.conflict_detail?.map(row => <p key={row.id} className="text-clay">{row.name || row.id} · {outcome[row.resolution] || row.resolution}</p>)}
      {preview.conflict_policy && <p className="text-slate">{preview.conflict_policy}</p>}
      <Button className="justify-self-start" disabled={!enabled || action.busy || (preview.direction.startsWith("cards") && !drive)} onClick={() => void action.run(async () => {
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
  const [oauthGuide, setOauthGuide] = useState(false);
  const [wechat, setWechat] = useState(!!setup?.settings.wechat);
  const initialMode = setup?.settings.wechat_schedule_mode ||
    (setup?.settings.frequency === "custom" ? (setup?.settings.custom_mode === "fixed" ? "fixed_times" : "interval") :
      setup?.settings.frequency === "manual" || !setup?.settings.frequency ? "manual" : "interval");
  const [scheduleMode, setScheduleMode] = useState(initialMode);
  const [intervalHours, setIntervalHours] = useState(String(setup?.settings.interval_hours || setup?.settings.custom_hours || 2));
  const [fixedTimes, setFixedTimes] = useState<string[]>(() => {
    if (setup?.settings.fixed_times?.length) return setup.settings.fixed_times;
    if (setup?.settings.custom_times?.length) return setup.settings.custom_times.map(h => `${String(h).padStart(2, "0")}:00`);
    return ["09:00", "21:00"];
  });
  const [automation, setAutomation] = useState(!!setup?.settings.wechat_automation);
  const [archiveToDrive, setArchiveToDrive] = useState(!!setup?.wechat_filters?.drive_archive_enabled);
  const [folderSaved, setFolderSaved] = useState(setup?.wechat_filters?.drive_archive_folder || "");
  const [timezone, setTimezone] = useState(setup?.settings.time_zone || setup?.time_zone || "auto");
  const [briefMode, setBriefMode] = useState(setup?.settings.brief_mode || "daily");
  const [briefTime, setBriefTime] = useState(setup?.settings.brief_time || "09:00");
  const [model, setModel] = useState(setup?.settings.builtin_model || "");
  const [key, setKey] = useState("");
  const [customApi, setCustomApi] = useState(setup?.settings.custom_api || "");
  const [agents, setAgents] = useState(setup?.settings.tools || []);
  const [rules, setRules] = useState(() => routingRules(setup));
  const [rulesDirty, setRulesDirty] = useState(false);
  const oauthFileRef = useRef<HTMLInputElement>(null);
  const toast = useToast();
  const action = useAction();

  useEffect(() => {
    if (!setup) return;
    if (!model && setup.settings.builtin_model) setModel(setup.settings.builtin_model);
    if (!customApi && setup.settings.custom_api) setCustomApi(setup.settings.custom_api);
    if (!rulesDirty) setRules(routingRules(setup));
  }, [setup]);

  const editRule = (id: string, rule: RoutingRule) => {
    setRulesDirty(true);
    setRules(current => ({ ...current, [id]: rule }));
  };

  useEffect(() => {
    if (tab !== "legacy") return;
    void action.run(async () => { setMigration(await apiGet<Report>("/api/migration/legacy")); });
  }, [tab]);

  const post = (path: string, payload: object = {}, showReport = false) => action.run(async () => {
    setMessage("");
    const result = await apiPost<Report & { warning?: string; message?: string }>("/api/" + path, payload);
    if (showReport) {
      setReport(result);
    } else {
      const notice = result.warning || result.message || "设置已保存";
      setMessage(notice);
      toast(notice);
    }
    await refresh();
  });
  return <Tabs items={tabs} value={tab} onChange={value => { setTab(value); setReport(undefined); setMessage(""); }}>
    <div className="grid gap-3">
      {(action.error || message) && <Notice error={!!action.error}>{action.error || message}</Notice>}
      {tab === "messages" && <>
        <Switch checked={wechat} onCheckedChange={setWechat} label="启用微信采集" />
        <div className="grid gap-1">
          <Switch checked={automation} onCheckedChange={setAutomation} disabled={!wechat} label="开启自动整理" />
          <p className="pl-12 text-xs leading-relaxed text-muted-foreground">微信采集后会自动分析。开启后，符合条件的日程、待办和进展会直接保存。关闭时，结果进入候选卡待审。</p>
        </div>
        {typeof setup?.wechat_filters?.drive_archive_enabled === "boolean" && <section className="grid gap-2 rounded-node bg-secondary p-3">
          <Field label="微信聊天原文归档"><Select value={archiveToDrive ? "drive" : "local"} onChange={event => setArchiveToDrive(event.target.value === "drive")}>
            <option value="local">仅保存在本机</option>
            <option value="drive">同时上传聊天原文到 Google Drive</option>
          </Select></Field>
          <p className="text-xs text-slate">上传文件含未脱敏的会话名、发送者、时间和消息正文。仅归档会话保存在本机。选择后点「保存消息来源」生效。</p>
          {archiveToDrive && <>
            <p className="text-xs text-slate">{overview?.google_capabilities?.drive ? "Drive 已连接" : "请先在「Google 与同步」连接并启用 Drive"} · {folderSaved ? "归档目录已就绪" : "尚未创建归档目录"}</p>
            <p className="text-xs text-slate">上传位置固定为 <code>Personal_Workbench/02_inbox/wechat</code>，不需要另选文件夹。</p>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => void action.run(async () => {
                const result = await apiPost<{ folder: { id: string; name: string } }>("/api/wechat/drive/folder");
                setFolderSaved(result.folder.id);
                setMessage(`归档目录已就绪 · ${result.folder.name}`);
                await refresh();
              })}>检查并创建归档目录</Button>
            </div>
          </>}
        </section>}
        <WechatSessionRules setup={setup} refresh={refresh} />
        <Field label="采集调度方式"><Select value={scheduleMode} onChange={event => setScheduleMode(event.target.value)} disabled={!wechat}>
          <option value="manual">仅手动触发</option>
          <option value="interval">按固定间隔</option>
          <option value="fixed_times">每日定点采集</option>
        </Select></Field>
        {scheduleMode === "interval" && <Field label="间隔小时数">
          <Select value={intervalHours} disabled={!wechat} onChange={event => setIntervalHours(event.target.value)}>
            {[1, 2, 3, 4, 6, 8, 12, 24].map(h => <option key={h} value={String(h)}>每 {h} 小时</option>)}
          </Select>
        </Field>}
        {scheduleMode === "fixed_times" && <div className="grid gap-2 rounded-node bg-secondary p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-medium text-slate">每日定点时间</span>
            <Button size="sm" variant="secondary" disabled={!wechat || fixedTimes.length >= 6} onClick={() => setFixedTimes(cur => [...cur, "12:00"])}>
              <Plus className="size-3" />添加时间点
            </Button>
          </div>
          <div className="grid gap-2 sm:grid-cols-2">
            {fixedTimes.map((timeVal, idx) => <div key={idx} className="flex items-center gap-1.5">
              <div className="flex-1"><TimePicker value={timeVal} onChange={val => setFixedTimes(cur => cur.map((t, i) => i === idx ? val : t))} ariaLabel={`定点时间 ${idx + 1}`} /></div>
              {fixedTimes.length > 1 && <Button size="icon" variant="ghost" aria-label="移除时间点" onClick={() => setFixedTimes(cur => cur.filter((_, i) => i !== idx))}><Trash2 className="size-3.5" /></Button>}
            </div>)}
          </div>
        </div>}
        <div className="flex flex-wrap gap-2"><Button disabled={action.busy} onClick={() => void post("setup/messages", {
          wechat, automation,
          ...(typeof setup?.wechat_filters?.drive_archive_enabled === "boolean" ? { drive_archive_enabled: archiveToDrive } : {}),
          schedule_mode: scheduleMode,
          ...(scheduleMode === "interval" ? { interval_hours: Number(intervalHours) || 2 } : {}),
          ...(scheduleMode === "fixed_times" ? { fixed_times: fixedTimes } : {}),
        })}>保存消息来源</Button>
        <Button variant="secondary" disabled={action.busy} onClick={() => void post("setup/probe-wechat", {}, true)}>检测采集工具</Button>
        <Button variant="secondary" disabled={action.busy} onClick={() => void post("setup/install-wechat-collector", {}, true)}>安装采集工具</Button></div>
      </>}
      {tab === "ai" && <div className="grid gap-4">
        <AssistantAccountSettings refresh={refresh} />
        <section className="grid gap-3 rounded-node border border-[var(--border-hairline)] bg-secondary/70 p-4">
          <div className="grid gap-0.5">
            <h3 className="text-sm font-semibold text-foreground">外部派单与协作助手</h3>
            <p className="text-xs text-muted-foreground">勾选你常用的 AI 工具，用于行动卡步骤分配与一键派单</p>
          </div>
          <div className="flex flex-wrap gap-3">{Object.entries(setup?.catalog || {}).map(([name]) => <Checkbox key={name}
            label={name} checked={agents.includes(name)} onChange={checked => setAgents(current => checked ? [...current, name] : current.filter(agent => agent !== name))} />)}</div>
          <details className="grid gap-2" open>
            <summary className="cursor-pointer font-semibold">任务分工偏好</summary>
            {Object.entries(rules).map(([id, rule]) => <div key={id} className="mt-3 grid gap-2 border-t border-input pt-3">
              {id.startsWith("custom_") ? <Input aria-label="任务类别" value={rule.name} onChange={event => editRule(id, { ...rule, name: event.target.value })} />
                : <span className="text-sm font-medium">{rule.name}</span>}
              <div className="flex flex-wrap gap-3">{agents.map(name => <Checkbox key={name} label={name} checked={rule.agents.includes(name)}
                onChange={checked => editRule(id, { ...rule, agents: checked ? [...rule.agents, name] : rule.agents.filter(agent => agent !== name) })} />)}</div>
              <Textarea aria-label={`${rule.name || "自定义任务"}的分工说明`} rows={2} placeholder="填写这一类工作如何分工" value={rule.instruction}
                onChange={event => editRule(id, { ...rule, instruction: event.target.value })} />
            </div>)}
            <Button className="mt-3" size="sm" variant="secondary" onClick={() => editRule(`custom_${crypto.randomUUID()}`, { name: "", agents: [], model: "", instruction: "" })}><Plus className="size-4" />添加任务类别</Button>
          </details>
          <Button className="justify-self-start" disabled={action.busy || Object.values(rules).some(rule => !rule.name.trim())}
            onClick={() => void post("setup/ai", { selected: agents,
              roles: Object.fromEntries(Object.entries(rules).map(([id, rule]) => [id, rule.name])), routing: rules, preserve_routes: true })}>保存助手与分工</Button>
        </section>
        <section className="grid gap-3 rounded-node border border-[var(--border-hairline)] bg-secondary/70 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="grid gap-0.5">
              <h3 className="text-sm font-semibold text-foreground">内置工作台模型</h3>
              <p className="text-xs text-muted-foreground">驱动内置 AI 助手、每日简报与智能整理，支持硅基流动、玻尔、DeepSeek、OpenRouter 及任意 OpenAI 兼容接口</p>
            </div>
            <Badge tone={setup?.model_label ? "sage" : "neutral"}>{setup?.model_label || "未配置"}</Badge>
          </div>
          <Field label="接口地址 Base URL">
            <Input value={customApi} placeholder="https://api.siliconflow.cn/v1" onChange={event => setCustomApi(event.target.value)} />
          </Field>
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-xs text-muted-foreground">常用接口示例：</span>
            {([
              ["硅基流动", "https://api.siliconflow.cn/v1"],
              ["玻尔", "https://openapi.dp.tech/openapi/v1"],
              ["DeepSeek", "https://api.deepseek.com/v1"],
              ["OpenRouter", "https://openrouter.ai/api/v1"],
            ] as const).map(([label, url]) => <Button key={label} type="button" size="sm" variant="secondary" onClick={() => setCustomApi(url)}>{label}</Button>)}
          </div>
          <Field label="模型名称"><Input value={model} placeholder="例如 deepseek-ai/DeepSeek-V3 或 gemini-2.5-pro" onChange={event => setModel(event.target.value)} /></Field>
          <Field label="API 密钥"><Input type="password" autoComplete="off" value={key} placeholder="输入接口密钥，留空沿用已保存密钥" onChange={event => setKey(event.target.value)} /></Field>
          <Button className="justify-self-start" disabled={action.busy || !customApi.trim() || !model.trim()} onClick={() => void action.run(async () => {
            await apiPost("/api/setup/credential", { provider: "OpenAI 兼容", key, builtin_model: model.trim(), custom_api: customApi.trim() });
            setKey("");
            setMessage("模型连接已保存");
            toast("模型连接已保存");
            await refresh();
          })}>测试并保存模型</Button>
        </section>
      </div>}
      {tab === "google" && <>
        <Switch checked={setup?.settings.google_enabled ?? !!overview?.google_capabilities.enabled} disabled={action.busy || !setup} label="Google 总开关"
          onCheckedChange={enabled => void post("settings/google-preferences", { google_enabled: enabled })} />
        <Switch checked={setup?.settings.drive_enabled ?? !!overview?.drive_sync.enabled} disabled={action.busy || !setup} label="Drive 独立开关"
          onCheckedChange={enabled => void post("settings/google-preferences", { drive_enabled: enabled })} />
        <Switch checked={setup?.settings.drive_card_sync === true} disabled={action.busy || !setup?.settings.drive_enabled}
          label="自动双向同步卡片状态"
          onCheckedChange={enabled => void post("settings/google-preferences", { drive_card_sync: enabled })} />
        <Field label="日程模式"><Select value={setup?.settings.schedule_mode || "local"} disabled={action.busy || !setup}
          onChange={event => void post("setup/schedule", { mode: event.target.value })}><option value="local">本地日程</option>
          <option value="google" disabled={!setup?.google_linked || !setup?.settings.google_enabled}>Google 日程</option></Select></Field>
        {setup?.google_linked && setup.google_containers && overview && <details className="grid gap-3">
          <summary className="cursor-pointer text-sm font-semibold">Google 来源分类映射</summary>
          <div className="mt-2 grid gap-2">
            {[
              ...setup.google_containers.calendars.map(row => ({ id: `event:${row.id}`, label: `日历 · ${row.name}` })),
              ...setup.google_containers.tasklists.map(row => ({ id: `task:${row.id}`, label: `清单 · ${row.title}` })),
            ].map(row => <Field label={row.label} key={row.id}>
              <Select disabled={action.busy} value={setup.google_source_category_map?.[row.id] || ""} onChange={event => {
                const mapping = { ...setup.google_source_category_map };
                if (event.target.value) mapping[row.id] = event.target.value;
                else delete mapping[row.id];
                void post("settings/google-preferences", { google_source_category_map: mapping });
              }}>
                <option value="">自动匹配</option>
                {overview.categories.map(category => <option key={category.id} value={category.id}>{category.name}</option>)}
              </Select>
            </Field>)}
          </div>
        </details>}
        <Field label="OAuth 客户端配置">
          <div className="flex flex-wrap items-center gap-2 rounded-input border border-[var(--border-hairline)] bg-secondary/70 px-3 py-2">
            <input ref={oauthFileRef} type="file" accept=".json,application/json" className="hidden" aria-label="OAuth 客户端 JSON 文件"
              onChange={event => setClient(event.target.files?.[0])} />
            <Button type="button" size="sm" variant="secondary" onClick={() => oauthFileRef.current?.click()}>
              <Upload className="size-3.5" />选择 JSON 文件
            </Button>
            <span className="min-w-0 flex-1 truncate text-xs text-slate">{client ? client.name : setup?.google_has_client ? "已保存客户端凭据，可直接授权或重新选择" : "未选择文件"}</span>
          </div>
        </Field>
        <div className="grid gap-2.5 rounded-node border border-[var(--border-hairline)] bg-secondary p-3.5 text-sm">
          <button type="button" onClick={() => setOauthGuide(!oauthGuide)} aria-expanded={oauthGuide}
            className="flex items-center justify-between gap-2 text-left font-medium text-accent-foreground">
            <span>配置引导与避免 7 日凭证失效说明</span>
            <ChevronDown className={cn("size-4 transition-transform", oauthGuide && "rotate-180")} />
          </button>
          {oauthGuide && <div className="grid gap-3">
            <ol className="grid list-decimal gap-2 pl-5 text-xs leading-relaxed text-slate">
              <li>打开 <a href="https://console.cloud.google.com/projectcreate" target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-0.5 font-medium text-primary underline underline-offset-2">Google Cloud 创建项目 <ExternalLink className="size-3" /></a>，新建一个专属项目。</li>
              <li>依次启用三个接口：<a href="https://console.cloud.google.com/apis/library/calendar-json.googleapis.com" target="_blank" rel="noopener noreferrer" className="font-medium text-primary underline underline-offset-2">Google Calendar API</a>、<a href="https://console.cloud.google.com/apis/library/tasks.googleapis.com" target="_blank" rel="noopener noreferrer" className="font-medium text-primary underline underline-offset-2">Google Tasks API</a>、<a href="https://console.cloud.google.com/apis/library/drive.googleapis.com" target="_blank" rel="noopener noreferrer" className="font-medium text-primary underline underline-offset-2">Google Drive API</a>。</li>
              <li>关键防过期：进入 <a href="https://console.cloud.google.com/apis/credentials/consent" target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-0.5 font-medium text-primary underline underline-offset-2">OAuth 同意屏幕 <ExternalLink className="size-3" /></a>，选择外部用户类型并填写应用名称后，点击「发布应用」将状态切换为「已发布 · 生产环境」，否则刷新令牌会在 7 天后自动失效。</li>
              <li>前往 <a href="https://console.cloud.google.com/apis/credentials" target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-0.5 font-medium text-primary underline underline-offset-2">凭据页面 <ExternalLink className="size-3" /></a>，点击「创建凭据 · OAuth 客户端 ID」，应用类型选「桌面应用」。</li>
              <li>下载生成的 JSON 文件，点击上方「选择 JSON 文件」上传后点击「授权 Google」。</li>
            </ol>
            <div className="flex flex-wrap items-center gap-2 pt-1">
              <Button type="button" size="sm" variant="secondary" onClick={() => {
                const promptText = [
                  "请帮我在当前浏览器中完成 Google Cloud OAuth 桌面应用凭据配置，目标如下：",
                  "1. 打开 Google Cloud Console（https://console.cloud.google.com/projectcreate）新建或选择一个项目；",
                  "2. 为该项目启用 Google Calendar API、Google Tasks API 与 Google Drive API；",
                  "3. 进入 OAuth 同意屏幕（https://console.cloud.google.com/apis/credentials/consent），配置外部应用并把发布状态从「测试中」发布为「生产环境」，避免 7 天后刷新令牌失效；",
                  "4. 进入凭据页（https://console.cloud.google.com/apis/credentials），创建类型为「桌面应用」的 OAuth 客户端 ID 并下载 JSON 文件；",
                  "5. 如遇账号登录或验证码页面请暂停提示我手动接管，完成后把下载好的 JSON 文件路径告诉我。",
                ].join("\n");
                void navigator.clipboard.writeText(promptText).then(
                  () => toast("已复制给 AI 助手的代办提示词"),
                  () => toast("复制失败，请检查浏览器剪贴板权限", "error"),
                );
              }}><Copy className="size-3.5" />一键复制给 AI 助手代办的提示词</Button>
            </div>
          </div>}
        </div>
        <Button className="justify-self-start" disabled={action.busy || (!client && !setup?.google_has_client)} onClick={() => void action.run(async () => {
          const payload = client ? { client: JSON.parse(await client.text()), services: { calendar: true, tasks: true } } : { reuse_saved: true };
          const result = await apiPost<{ url?: string }>("/api/setup/google", { enabled: true, ...payload });
          if (result.url) location.assign(result.url);
          else await refresh();
        })}>授权 Google</Button>
      </>}
      {tab === "tools" && <>
        <div className="flex flex-wrap gap-2">
          <Button disabled={action.busy} onClick={() => void post("setup/detect-agents", {}, true)}>探测本机助手</Button>
          <Button variant="secondary" disabled={action.busy} onClick={() => void post("setup/install-skill", {}, true)}>安装工作台技能</Button>
        </div>
        <Separator />
        <McpBindings />
      </>}
      {tab === "time" && <>
        <Field label="时区"><Select value={timezone} onChange={event => setTimezone(event.target.value)}>
          {timeZones.map(zone => <option value={zone.value} key={zone.value}>{zone.label}</option>)}
          {timezone && !timeZones.some(zone => zone.value === timezone) && <option value={timezone}>{timezone}（当前值）</option>}
        </Select></Field>
        <p className="text-xs text-muted-foreground">用于日程和行动卡的日期时间、录入日程时的时间解释，以及每日简报的定时。微信定点采集使用电脑时区。</p>
        <Button className="justify-self-start" disabled={action.busy || !timezone.trim()} onClick={() => void post("setup/timezone", {
          time_zone: timezone.trim(), browser_time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        })}>保存时区</Button>
        <Separator />
        <Field label="简报生成"><Select value={briefMode} onChange={event => setBriefMode(event.target.value)}><option value="daily">每日定时</option>
          <option value="wechat">微信采集后</option><option value="off">关闭定时生成</option></Select></Field>
        <Field label="每日生成时间"><TimePicker value={briefTime} onChange={setBriefTime} ariaLabel="每日生成时间" /></Field>
        <div className="flex flex-wrap gap-2"><Button disabled={action.busy || !briefTime} onClick={() => void post("setup/brief", { mode: briefMode, time: briefTime })}>保存简报设置</Button>
        <Button variant="secondary" disabled={action.busy} onClick={() => void post("update", {}, true)}>检查更新</Button></div>
      </>}
      {tab === "legacy" && <>
        <Notice>旧数据迁移用于将旧版本工作台的个人配置、本地日程与微信规则无损导入当前数据目录，不会自动上传云端。</Notice>
        {migration ? <HumanReport data={migration} /> : <Notice>正在读取旧数据迁移预览。</Notice>}
        <Button className="justify-self-start" disabled={action.busy || !migration} onClick={() => void action.run(async () => {
          const result = await apiPost<Report>("/api/migration/legacy", { dry_run: false });
          setMigration(result);
          const failures = Array.isArray(result.failures) ? result.failures.length : 0;
          const applied = typeof result.applied === "number" ? result.applied : 0;
          toast(failures ? `迁移完成，但有 ${failures} 项失败` : applied ? `已迁移 ${applied} 项` : "没有需要迁移的内容",
            failures ? "error" : applied ? "success" : "info");
          setMessage(failures ? `迁移执行结束，有 ${failures} 项失败，请核对下方结果。` : "迁移执行结束，请核对结果。");
          await refresh();
        })}>确认迁移</Button>
      </>}
      {report && <HumanReport data={report} onGoLegacy={() => { setTab("legacy"); setReport(undefined); setMessage(""); }}
        onOverwriteSkill={() => void post("setup/install-skill", { overwrite: true }, true)} />}
    </div>
  </Tabs>;
}
