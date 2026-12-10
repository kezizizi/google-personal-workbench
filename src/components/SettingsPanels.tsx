import type { Report, SettingsResult } from "@/lib/apiTypes";
import { useEffect, useState } from "react";
import { CheckCircle2, CircleAlert, Plus, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import type { Setup } from "@/lib/model";
import { MemoryPanel } from "./AssistantPanels";
import { IdentityProfilePanel } from "./IdentityProfile";
import { Badge, Button, Select, Separator, Switch, TimePicker, Tabs, useToast } from "@/components/ui";
import { Field, Notice, useAction } from "./shared";
import { WechatSessionRules } from "./WechatSessionRules";
import { ModelSettings } from "./ModelSettings";
import { DispatchPreferencesPanel } from "./DispatchPreferences";
import { AssistantConnections } from "./AssistantConnections";
import { AssistantPicker, assistantOptions, CollectorInstaller, initialAssistants, initialRules, RoutingEditor } from "./SetupControls";
import { aiSetupPayload, type RoutingRule } from "@/lib/setup";
import { UpdatePanel } from "./UpdatePanel";
import { DiagnosticsPanel } from "./DiagnosticsPanel";

function GoogleCredentialSettings({ present, refresh }: { present: boolean; refresh: () => Promise<void> }) {
  const action = useAction();
  const toast = useToast();
  const [confirming, setConfirming] = useState(false);
  if (!present) return null;
  return <section className="grid gap-2" aria-label="已保存的 Google 授权">
    <h3 className="text-sm font-semibold">已保存的 Google 授权</h3>
    <p className="text-sm text-ink-secondary">升级前保存的 Google 授权已不再被使用，可以移除。只删除这条凭据，不影响已有的日程与任务。</p>
    {action.error && <Notice error>{action.error}</Notice>}
    {confirming ? <div className="flex flex-wrap items-center gap-2" role="group" aria-label="确认移除 Google 授权">
      <span className="text-sm">确定移除已保存的 Google 授权吗？此操作不能撤销。</span>
      <Button disabled={action.busy} onClick={() => void action.run(async () => {
        await api.removeGoogleCredential();
        setConfirming(false);
        toast("已移除 Google 授权", "success");
        await refresh();
      })}>确认移除</Button>
      <Button variant="secondary" disabled={action.busy} onClick={() => setConfirming(false)}>取消</Button>
    </div> : <Button className="justify-self-start" variant="secondary" onClick={() => setConfirming(true)}>移除已保存的 Google 授权</Button>}
  </section>;
}

const tabs = [{ value: "messages", label: "消息来源" }, { value: "models", label: "模型" }, { value: "ai", label: "AI 与分工" }, { value: "preferences", label: "派单偏好" },
  { value: "tools", label: "助手连接" }, { value: "identity", label: "身份档案" }, { value: "memory", label: "个人记忆" },
  { value: "time", label: "时区与更新" }, { value: "legacy", label: "旧数据迁移" }, { value: "diagnostics", label: "诊断" }];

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
      {!ready && onGoLegacy && <Button size="sm" variant="secondary" className="justify-self-start"
        onClick={onGoLegacy}>前往旧数据迁移</Button>}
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

export function SettingsPanel({ setup, refresh, initial = "messages" }: { setup?: Setup; refresh: () => Promise<void>; initial?: string }) {
  const [selectedTab, setTab] = useState(tabs.some(item => item.value === initial) ? initial : "messages");
  const [message, setMessage] = useState("");
  const [report, setReport] = useState<Report>();
  const [migration, setMigration] = useState<Report>();
  const googleCredentialPresent = !!setup?.keys?.includes("google:bundle");
  const hasMigration = (Array.isArray(migration?.actions) && migration.actions.length > 0)
    || (Array.isArray(migration?.failures) && migration.failures.length > 0);
  const showLegacy = googleCredentialPresent || hasMigration;
  const visibleTabs = showLegacy ? tabs : tabs.filter(item => item.value !== "legacy");
  const tab = selectedTab === "legacy" && !showLegacy ? "messages" : selectedTab;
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
  const [timezone, setTimezone] = useState(setup?.settings.time_zone || setup?.time_zone || "auto");
  const [briefMode, setBriefMode] = useState(setup?.settings.brief_mode || "daily");
  const [briefTime, setBriefTime] = useState(setup?.settings.brief_time || "09:00");
  const [agents, setAgents] = useState(() => initialAssistants(setup));
  const [rules, setRules] = useState(() => initialRules(setup));
  const [rulesDirty, setRulesDirty] = useState(false);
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
    const controller = new AbortController();
    api.legacyReport(controller.signal).then(setMigration).catch(() => undefined);
    return () => controller.abort();
  }, []);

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
  return <Tabs items={visibleTabs} value={tab} onChange={value => { setTab(value); setReport(undefined); setMessage(""); }}>
    <div className="grid gap-3">
      {(action.error || message) && <Notice error={!!action.error}>{action.error || message}</Notice>}
      {tab === "identity" && <IdentityProfilePanel />}
      {tab === "memory" && <MemoryPanel />}
      {tab === "models" && <ModelSettings setup={setup} refresh={refresh} />}
      {tab === "diagnostics" && <DiagnosticsPanel />}
      {tab === "messages" && <>
        <Switch checked={wechat} onCheckedChange={setWechat} label="启用微信采集" />
        <p className="pl-12 text-xs leading-relaxed text-muted-foreground">采集后，只有允许分析的会话才会发送给后台模型。识别到的事项会进入收件箱。</p>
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
        {wechat && scheduleMode !== "manual" && <p className="text-xs text-ink-muted">
          定时采集会发送规则允许分析的会话消息。服务商与模型 · {setup?.background_model_label || "未配置"}
        </p>}
        <div className="flex flex-wrap gap-2"><Button disabled={action.busy} onClick={() => void saveSetting(api.saveMessages, {
          wechat,
          schedule_mode: scheduleMode,
          ...(scheduleMode === "interval" ? { interval_hours: Number(intervalHours) || 2 } : {}),
          ...(scheduleMode === "fixed_times" ? { fixed_times: fixedTimes } : {}),
        })}>保存消息来源</Button>
        <Button variant="secondary" disabled={action.busy} onClick={() => void saveSetting(() => api.probeWechat(), undefined, true)}>检测采集工具</Button>
</div>
        <CollectorInstaller setup={setup} refresh={refresh} />
      </>}
      {tab === "ai" && <div className="grid gap-4">
        <section className="grid gap-3 rounded-md border border-hairline bg-secondary/70 p-4">
          <div className="grid gap-0.5">
            <h3 className="text-sm font-semibold text-foreground">外部派单与协作助手</h3>
            <p className="text-xs text-muted-foreground">勾选你常用的 AI 工具，用于行动卡步骤分配与一键派单</p>
          </div>
          <AssistantPicker setup={setup} selected={agents} onChange={setAgents} />
          <details className="grid gap-2" open>
            <summary className="mb-3 cursor-pointer font-semibold">各类任务交给谁</summary>
            <RoutingEditor rules={rules} agents={agents} labels={assistantOptions(setup)} onChange={editRule} />
          </details>
          <Button className="justify-self-start" disabled={action.busy || Object.values(rules).some(rule => !rule.name.trim())}
            onClick={() => void saveSetting(api.saveAi, aiSetupPayload(agents, rules))}>保存助手与分工</Button>
        </section>
      </div>}
      {tab === "preferences" && <DispatchPreferencesPanel setup={setup} />}
      {tab === "tools" && <>
        <div className="flex flex-wrap gap-2">
          <Button disabled={action.busy} onClick={() => void saveSetting(() => api.detectAgents(), undefined, true)}>检测本机助手</Button>
        </div>
        <AssistantConnections />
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
        {briefMode !== "off" && <p className="text-xs text-ink-muted">
          自动简报可使用近期归档中允许分析的微信消息。服务商与模型 · {setup?.background_model_label || "未配置"}
        </p>}
        <Button className="justify-self-start" disabled={action.busy || !briefTime} onClick={() => void saveSetting(api.saveBriefSettings, { mode: briefMode, time: briefTime })}>保存简报设置</Button>
        <Separator />
        <UpdatePanel />
      </>}
      {tab === "legacy" && <>
        <GoogleCredentialSettings present={googleCredentialPresent} refresh={refresh} />
        {hasMigration && <>
          <Notice>旧数据迁移用于将旧版本工作台的个人配置、本地日程与微信规则无损导入当前数据目录，不会自动上传云端。</Notice>
          {migration && <HumanReport data={migration} />}
          <Button className="justify-self-start" disabled={action.busy || !migration} onClick={() => void action.run(async () => {
            const result = await api.migrateLegacy({ dry_run: false });
            setReport(result);
            setMigration(await api.legacyReport());
            const failures = Array.isArray(result.failures) ? result.failures.length : 0;
            const applied = typeof result.applied === "number" ? result.applied : 0;
            toast(failures ? `迁移完成，但有 ${failures} 项失败` : applied ? `已迁移 ${applied} 项` : "没有需要迁移的内容",
              failures ? "error" : applied ? "success" : "info");
            setMessage(failures ? `迁移执行结束，有 ${failures} 项失败，请核对下方结果。` : "迁移执行结束，请核对结果。");
            await refresh();
          })}>确认迁移</Button>
        </>}
      </>}
      {report && <HumanReport data={report} onGoLegacy={hasMigration ? () => { setTab("legacy"); setReport(undefined); setMessage(""); } : undefined} />}
    </div>
  </Tabs>;
}
