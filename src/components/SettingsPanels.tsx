import { McpBindings } from "./McpBindings";
import type { Report, SettingsResult } from "@/lib/apiTypes";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { CheckCircle2, ChevronDown, CircleAlert, Copy, ExternalLink, Plus, Trash2, Upload } from "lucide-react";
import { api } from "@/lib/api";
import type { GoogleImportReport, Overview, Setup } from "@/lib/model";
import { cn } from "@/lib/utils";
import { Badge, Button, Select, Separator, Switch, TimePicker, Tabs, useToast } from "@/components/ui";
import { Field, Notice, useAction } from "./shared";
import { WechatSessionRules } from "./WechatSessionRules";
import { AssistantAccountSettings } from "./AssistantAccounts";
import { AssistantPicker, assistantOptions, CollectorInstaller, initialAssistants, initialRules, ModelConnection, RoutingEditor, SkillInstaller } from "./SetupControls";
import { aiSetupPayload, type RoutingRule } from "@/lib/setup";
import { UpdatePanel } from "./UpdatePanel";

function GoogleImportSettings({ lastReport }: { lastReport?: GoogleImportReport | null }) {
  const action = useAction();
  const [latest, setLatest] = useState<GoogleImportReport>();
  const report = latest ?? lastReport;
  return <section className="grid gap-2" aria-label="Google 一次性导入">
    <h3 className="text-sm font-semibold">Google 一次性导入</h3>
    <p className="text-sm text-ink-secondary">从已保存的 Google 授权读取日历与任务，导入本地工作台。</p>
    <div className="grid gap-2" aria-live="polite">
      {report ? <>
        <p className="text-sm text-ink-secondary">
          上次导入 · {new Date(report.finished_at).toLocaleString()} · {report.errors.length ? "有项目导入失败" : "已完成"}
        </p>
        <p className="text-sm text-ink-secondary">
          读取 {report.calendars} 个日历、{report.task_lists} 个任务列表，新增 {report.entries} 条日程，
          其中 {report.rules} 条保留重复规则、{report.expanded} 条为展开项，跳过 {report.skipped} 条。
        </p>
        {!!report.errors.length && <Notice error>{report.errors.join("；")}</Notice>}
        {!!report.warnings.length && <Notice>{[...new Set(report.warnings)].join("；")}</Notice>}
      </> : <p className="text-sm text-ink-muted">暂无导入记录。</p>}
      {action.error && <Notice error>{action.error}</Notice>}
    </div>
    <Button className="justify-self-start" disabled={action.busy} onClick={() => void action.run(async () => {
      setLatest(await api.retryGoogleImport());
    })}>{action.busy ? "导入中…" : report ? "重新导入" : "导入 Google 日历与任务"}</Button>
  </section>;
}

const tabs = [{ value: "messages", label: "消息来源" }, { value: "ai", label: "AI 与分工" },
  { value: "google", label: "Google 与同步" }, { value: "tools", label: "本机工具与技能" },
  { value: "time", label: "时区与更新" }, { value: "legacy", label: "旧数据迁移" }];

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

function HumanReport({ data, onGoLegacy }: { data: Report; onGoLegacy?: () => void }) {
  const installed = Array.isArray(data.installed) ? (data.installed as InstalledTool[]) : null;
  if (installed) {
    return <div className="grid gap-2 rounded-md border border-hairline bg-secondary p-4 text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold">本机助手探测结果</span>
        <Badge tone="success">已探测 {installed.length} 项</Badge>
      </div>
      {!installed.length ? <p className="text-ink-secondary">未检测到已安装的命令行助手，可先安装后重新探测。</p> :
        <div className="grid gap-2 sm:grid-cols-2">{installed.map((item, idx) => <div key={idx} className="flex items-center justify-between gap-2 rounded-md bg-card px-3 py-2">
          <div className="min-w-0">
            <p className="truncate font-medium">{item.label || item.command || "本机助手"}</p>
            {item.command && <p className="truncate text-xs text-muted-foreground">命令 · {item.command}</p>}
          </div>
          <Badge tone="success"><CheckCircle2 className="size-3" />已就绪</Badge>
        </div>)}</div>}
    </div>;
  }
  if ("available" in data && "ready" in data) {
    const ready = data.ready === true;
    return <div className="grid gap-2 rounded-md border border-hairline bg-secondary p-4 text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold">微信采集工具状态</span>
        <Badge tone={ready ? "success" : "attention"}>{ready ? "已就绪" : "未配置完成"}</Badge>
      </div>
      <p className="text-ink-secondary">{typeof data.reason === "string" && data.reason ? data.reason : ready ? "微信采集工具可正常使用。" : "尚未检测到可用的微信采集工具。"}</p>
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
    return <div className="grid gap-2 rounded-md border border-hairline bg-secondary p-4 text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold">{dryRun ? "迁移预览结果" : "迁移执行结果"}</span>
        <Badge tone={failures.length ? "danger" : applied || actions.length ? "success" : "neutral"}>
          {failures.length ? `失败 ${failures.length} 项` : dryRun ? (actions.length ? `待写入 ${actions.length} 项` : "无需迁移")
            : applied ? `已写入 ${applied} 项` : "无需迁移"}
        </Badge>
      </div>
      {!dryRun && <p className="text-ink-secondary">
        {applied ? `本次实际写入或合并 ${applied} 项文件` : "本次没有写入任何文件"}
        {skipped ? ` · 已跳过 ${skipped} 项（目标已有内容，保持不动）` : ""}
      </p>}
      {dryRun && !actions.length && !failures.length && <p className="text-ink-secondary">当前数据目录已是干净或最新状态，没有检测到需要导入的旧版配置。</p>}
      {actions.map((item, idx) => <p key={idx} className="flex items-center gap-1.5 text-ink-secondary"><CheckCircle2 className="size-3.5 shrink-0 text-primary" />{typeof item === "string" ? item : JSON.stringify(item)}</p>)}
      {failures.map((item, idx) => <p key={idx} className="flex items-center gap-1.5 text-danger"><CircleAlert className="size-3.5 shrink-0" />{typeof item === "string" ? item : JSON.stringify(item)}</p>)}
    </div>;
  }
  const summary = typeof data.message === "string" ? data.message :
    typeof data.warning === "string" ? data.warning :
      data.available === false ? "当前已是最新版本，或暂未获取到更新信息。" : "操作已完成。";
  return <Notice>{summary}</Notice>;
}

export function SettingsPanel({ setup, overview, refresh, initial = "messages", extra = {} }: { setup?: Setup; overview?: Overview; refresh: () => Promise<void>; initial?: string;
  /** 区域页在某个标签末尾追加的内容，例如「Google 与同步」下的手动同步。 */ extra?: Partial<Record<string, ReactNode>> }) {
  const [tab, setTab] = useState(tabs.some(item => item.value === initial) ? initial : "messages");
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
  const [archiveToDrive, setArchiveToDrive] = useState(!!setup?.wechat_filters?.drive_archive_enabled);
  const [folderSaved, setFolderSaved] = useState(setup?.wechat_filters?.drive_archive_folder || "");
  const [timezone, setTimezone] = useState(setup?.settings.time_zone || setup?.time_zone || "auto");
  const [briefMode, setBriefMode] = useState(setup?.settings.brief_mode || "daily");
  const [briefTime, setBriefTime] = useState(setup?.settings.brief_time || "09:00");
  const [agents, setAgents] = useState(() => initialAssistants(setup));
  const [rules, setRules] = useState(() => initialRules(setup));
  const [rulesDirty, setRulesDirty] = useState(false);
  const oauthFileRef = useRef<HTMLInputElement>(null);
  const toast = useToast();
  const action = useAction();

  useEffect(() => {
    if (!setup) return;
    if (!rulesDirty) setRules(initialRules(setup));
  }, [setup]);

  const editRule = (id: string, rule?: RoutingRule) => {
    setRulesDirty(true);
    setRules(current => {
      const { [id]: _removed, ...rest } = current;
      return rule ? { ...current, [id]: rule } : rest;
    });
  };

  useEffect(() => {
    if (tab !== "legacy") return;
    void action.run(async () => { setMigration(await api.legacyReport()); });
  }, [tab]);

  const saveSetting = <T,>(send: (body: T) => Promise<SettingsResult>, body: T, showReport = false) => action.run(async () => {
    setMessage("");
    const result = await send(body);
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
        <p className="pl-12 text-xs leading-relaxed text-muted-foreground">微信采集后会自动分析，识别结果进入收件箱候选，由你确认后才写入卡片或日程。</p>
        {typeof setup?.wechat_filters?.drive_archive_enabled === "boolean" && <section className="grid gap-2 rounded-md bg-secondary p-3">
          <Field label="微信聊天原文归档"><Select value={archiveToDrive ? "drive" : "local"} onChange={event => setArchiveToDrive(event.target.value === "drive")}>
            <option value="local">仅保存在本机</option>
            <option value="drive">同时上传聊天原文到 Google Drive</option>
          </Select></Field>
          <p className="text-xs text-ink-secondary">上传文件含未脱敏的会话名、发送者、时间和消息正文。仅归档会话保存在本机。选择后点「保存消息来源」生效。</p>
          {archiveToDrive && <>
            <p className="text-xs text-ink-secondary">{overview?.google_capabilities?.drive ? "Drive 已连接" : "请先在「Google 与同步」连接并启用 Drive"} · {folderSaved ? "归档目录已就绪" : "尚未创建归档目录"}</p>
            <p className="text-xs text-ink-secondary">上传位置固定为 <code>Personal_Workbench/02_inbox/wechat</code>，不需要另选文件夹。</p>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => void action.run(async () => {
                const result = await api.createWechatFolder();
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
        {scheduleMode === "fixed_times" && <div className="grid gap-2 rounded-md bg-secondary p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-medium text-ink-secondary">每日定点时间</span>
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
        <div className="flex flex-wrap gap-2"><Button disabled={action.busy} onClick={() => void saveSetting(api.saveMessages, {
          wechat,
          ...(typeof setup?.wechat_filters?.drive_archive_enabled === "boolean" ? { drive_archive_enabled: archiveToDrive } : {}),
          schedule_mode: scheduleMode,
          ...(scheduleMode === "interval" ? { interval_hours: Number(intervalHours) || 2 } : {}),
          ...(scheduleMode === "fixed_times" ? { fixed_times: fixedTimes } : {}),
        })}>保存消息来源</Button>
        <Button variant="secondary" disabled={action.busy} onClick={() => void saveSetting(() => api.probeWechat(), undefined, true)}>检测采集工具</Button>
</div>
        <CollectorInstaller setup={setup} refresh={refresh} />
      </>}
      {tab === "ai" && <div className="grid gap-4">
        <AssistantAccountSettings refresh={refresh} />
        <section className="grid gap-3 rounded-md border border-hairline bg-secondary/70 p-4">
          <div className="grid gap-0.5">
            <h3 className="text-sm font-semibold text-foreground">外部派单与协作助手</h3>
            <p className="text-xs text-muted-foreground">勾选你常用的 AI 工具，用于行动卡步骤分配与一键派单</p>
          </div>
          <AssistantPicker setup={setup} selected={agents} onChange={setAgents} />
          <details className="grid gap-2" open>
            <summary className="mb-3 cursor-pointer font-semibold">任务分工偏好</summary>
            <RoutingEditor rules={rules} agents={agents} labels={assistantOptions(setup)} onChange={editRule} instructions />
          </details>
          <Button className="justify-self-start" disabled={action.busy || Object.values(rules).some(rule => !rule.name.trim())}
            onClick={() => void saveSetting(api.saveAi, aiSetupPayload(agents, rules))}>保存助手与分工</Button>
        </section>
        <ModelConnection setup={setup} refresh={refresh} />
      </div>}
      {tab === "google" && <>
        <Switch checked={setup?.settings.google_enabled ?? !!overview?.google_capabilities.enabled} disabled={action.busy || !setup} label="Google 总开关"
          onCheckedChange={enabled => void saveSetting(api.saveGooglePreferences, { google_enabled: enabled })} />
        <Switch checked={setup?.settings.drive_enabled ?? !!overview?.drive_sync.enabled} disabled={action.busy || !setup} label="Drive 独立开关"
          onCheckedChange={enabled => void saveSetting(api.saveGooglePreferences, { drive_enabled: enabled })} />
        <Switch checked={setup?.settings.drive_card_sync === true} disabled={action.busy || !setup?.settings.drive_enabled}
          label="自动双向同步卡片状态"
          onCheckedChange={enabled => void saveSetting(api.saveGooglePreferences, { drive_card_sync: enabled })} />
        <Field label="日程模式"><Select value={setup?.settings.schedule_mode || "local"} disabled={action.busy || !setup}
          onChange={event => void saveSetting(api.saveScheduleMode, { mode: event.target.value })}><option value="local">本地日程</option>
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
                void saveSetting(api.saveGooglePreferences, { google_source_category_map: mapping });
              }}>
                <option value="">自动匹配</option>
                {overview.categories.map(category => <option key={category.id} value={category.id}>{category.name}</option>)}
              </Select>
            </Field>)}
          </div>
        </details>}
        <Field label="OAuth 客户端配置">
          <div className="flex flex-wrap items-center gap-2 rounded-md border border-hairline bg-secondary/70 px-3 py-2">
            <input ref={oauthFileRef} type="file" accept=".json,application/json" className="hidden" aria-label="OAuth 客户端 JSON 文件"
              onChange={event => setClient(event.target.files?.[0])} />
            <Button type="button" size="sm" variant="secondary" onClick={() => oauthFileRef.current?.click()}>
              <Upload className="size-3.5" />选择 JSON 文件
            </Button>
            <span className="min-w-0 flex-1 truncate text-xs text-ink-secondary">{client ? client.name : setup?.google_has_client ? "已保存客户端凭据，可直接授权或重新选择" : "未选择文件"}</span>
          </div>
        </Field>
        <div className="grid gap-2.5 rounded-md border border-hairline bg-secondary p-3.5 text-sm">
          <button type="button" onClick={() => setOauthGuide(!oauthGuide)} aria-expanded={oauthGuide}
            className="flex items-center justify-between gap-2 text-left font-medium text-accent-foreground">
            <span>配置引导与避免 7 日凭证失效说明</span>
            <ChevronDown className={cn("size-4 transition-transform", oauthGuide && "rotate-180")} />
          </button>
          {oauthGuide && <div className="grid gap-3">
            <ol className="grid list-decimal gap-2 pl-5 text-xs leading-relaxed text-ink-secondary">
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
          const result = await api.setupGoogle({ enabled: true, ...payload });
          if (result.url) location.assign(result.url);
          else await refresh();
        })}>授权 Google</Button>
      </>}
      {tab === "tools" && <>
        <div className="flex flex-wrap gap-2">
          <Button disabled={action.busy} onClick={() => void saveSetting(() => api.detectAgents(), undefined, true)}>检测本机助手</Button>
        </div>
        <SkillInstaller />
        <Separator />
        <McpBindings />
      </>}
      {tab === "time" && <>
        <Field label="时区"><Select value={timezone} onChange={event => setTimezone(event.target.value)}>
          {timeZones.map(zone => <option value={zone.value} key={zone.value}>{zone.label}</option>)}
          {timezone && !timeZones.some(zone => zone.value === timezone) && <option value={timezone}>{timezone}（当前值）</option>}
        </Select></Field>
        <p className="text-xs text-muted-foreground">用于日程和行动卡的日期时间、录入日程时的时间解释，以及每日简报的定时。微信定点采集使用电脑时区。</p>
        <Button className="justify-self-start" disabled={action.busy || !timezone.trim()} onClick={() => void saveSetting(api.saveTimezone, {
          time_zone: timezone.trim(), browser_time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        })}>保存时区</Button>
        <Separator />
        <Field label="简报生成"><Select value={briefMode} onChange={event => setBriefMode(event.target.value)}><option value="daily">每日定时</option>
          <option value="wechat">微信采集后</option><option value="off">关闭定时生成</option></Select></Field>
        <Field label="每日生成时间"><TimePicker value={briefTime} onChange={setBriefTime} ariaLabel="每日生成时间" /></Field>
        <Button className="justify-self-start" disabled={action.busy || !briefTime} onClick={() => void saveSetting(api.saveBriefSettings, { mode: briefMode, time: briefTime })}>保存简报设置</Button>
        <Separator />
        <UpdatePanel />
      </>}
      {tab === "legacy" && <>
        <GoogleImportSettings lastReport={setup?.google_import} />
        <Separator />
        <Notice>旧数据迁移用于将旧版本工作台的个人配置、本地日程与微信规则无损导入当前数据目录，不会自动上传云端。</Notice>
        {migration ? <HumanReport data={migration} /> : <Notice>正在读取旧数据迁移预览。</Notice>}
        <Button className="justify-self-start" disabled={action.busy || !migration} onClick={() => void action.run(async () => {
          const result = await api.migrateLegacy({ dry_run: false });
          setMigration(result);
          const failures = Array.isArray(result.failures) ? result.failures.length : 0;
          const applied = typeof result.applied === "number" ? result.applied : 0;
          toast(failures ? `迁移完成，但有 ${failures} 项失败` : applied ? `已迁移 ${applied} 项` : "没有需要迁移的内容",
            failures ? "error" : applied ? "success" : "info");
          setMessage(failures ? `迁移执行结束，有 ${failures} 项失败，请核对下方结果。` : "迁移执行结束，请核对结果。");
          await refresh();
        })}>确认迁移</Button>
      </>}
      {extra[tab]}
      {report && <HumanReport data={report} onGoLegacy={() => { setTab("legacy"); setReport(undefined); setMessage(""); }} />}
    </div>
  </Tabs>;
}
