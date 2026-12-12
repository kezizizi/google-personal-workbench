/// <reference types="vite/client" />
import { useEffect, useEffectEvent, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { DiagnosticEvent, DiagnosticKind, DiagnosticResult, IdentityProfileState, Report, UpdateResult } from "@/lib/apiTypes";
import type { Setup } from "@/lib/model";
import { formatDateTime, formatMigrationAction, formatMigrationFailure, timeDefaults } from "@/lib/nextSettings";
import { ensureTestPlaceholders } from "@/lib/pageRegistry";
import { PAGE_SWITCH_ITEMS, hasNextPage, readPageVersions, subscribePageVersions, writePageVersion, type PageSwitchId, type PageVersion } from "@/lib/pageSwitch";
import { identityTooLong } from "./IdentityProfile";
import { runStates, stageNames } from "./WechatArchive";
import { useAction } from "./shared";
import { NextIdentityField } from "./NextIdentityField";
import { NextButton, NextEmpty, NextNotice, NextSegmented, NextSelect, NextTimePicker } from "./next-ui";
import { ConfirmBar, Pill, ReasonButton, SettingsField, SettingsNotice, SettingsSection } from "./NextSettingsParts";
import buildVersion from "../../VERSION?raw";

type Toast = (text: string, tone?: "default" | "danger") => void;

export function NextSettingsIdentity() {
  const [state, setState] = useState<IdentityProfileState>();
  const [draft, setDraft] = useState("");
  const [saved, setSaved] = useState(false);
  const action = useAction<"read" | "save">();
  const load = () => action.run(async () => { const r = await api.identityProfile(); setState(r); setDraft(r.text); setSaved(false); }, "read");
  const readIfClean = useEffectEvent(() => { if (!state || draft === state.text) void load(); });
  useEffect(() => {
    const handler = () => readIfClean();
    handler();
    window.addEventListener("identity-profile-changed", handler);
    return () => window.removeEventListener("identity-profile-changed", handler);
  }, []);
  const reason = identityTooLong(draft) ? "身份档案超过 500 字，请先缩短" : undefined;
  return <div className="next-settings-stack" data-feature="SETTINGS-07.01">
    <SettingsNotice error={action.error} />
    {state ? <form className="next-settings-stack" onSubmit={event => {
      event.preventDefault();
      if (reason) return;
      setSaved(false);
      void action.run(async () => { const r = await api.saveIdentityProfile(draft, state.revision); setState(r); setDraft(r.text); setSaved(true); }, "save");
    }}>
      <NextIdentityField text={draft} onChange={text => { setDraft(text); setSaved(false); }} disabled={action.busy} />
      <div className="next-settings-row">
        <ReasonButton type="submit" variant="primary" disabled={action.busy} reason={reason}>{action.operation === "save" ? "正在保存…" : "保存档案"}</ReasonButton>
        {action.error && <NextButton onClick={() => void load()} disabled={action.busy}>放弃修改并重新读取</NextButton>}
        {saved && <span role="status" className="next-settings-hint">档案已保存</span>}
      </div>
    </form> : action.error ? <NextButton className="justify-self-start" onClick={() => void load()}>重试</NextButton> : <NextEmpty>正在读取身份档案…</NextEmpty>}
  </div>;
}

const timeZones = [
  ["auto", "自动跟随浏览器时区"], ["Asia/Shanghai", "Asia/Shanghai（中国标准时间）"], ["Asia/Tokyo", "Asia/Tokyo（日本标准时间）"],
  ["Asia/Singapore", "Asia/Singapore（新加坡时间）"], ["Asia/Hong_Kong", "Asia/Hong_Kong（香港时间）"], ["UTC", "UTC（协调世界时）"],
  ["America/Los_Angeles", "America/Los_Angeles（美国太平洋时间）"], ["America/New_York", "America/New_York（美国东部时间）"],
  ["Europe/London", "Europe/London（英国时间）"], ["Europe/Paris", "Europe/Paris（中欧时间）"], ["Australia/Sydney", "Australia/Sydney（悉尼时间）"],
];

export type TimeForm = ReturnType<typeof useTimeForm>;
export function useTimeForm(setup?: Setup) {
  const initial = timeDefaults(setup);
  const [timezone, setTimezoneRaw] = useState(initial.timezone);
  const [briefMode, setBriefModeRaw] = useState(initial.briefMode);
  const [briefTime, setBriefTimeRaw] = useState(initial.briefTime);
  const touched = useRef(false);
  const filled = useRef(!!setup);
  useEffect(() => { // setup 首次到达且用户未编辑时填充，避免保存时把默认值写回去
    if (filled.current || !setup) return;
    filled.current = true;
    if (touched.current) return;
    const next = timeDefaults(setup);
    setTimezoneRaw(next.timezone); setBriefModeRaw(next.briefMode); setBriefTimeRaw(next.briefTime);
  }, [setup]);
  const mark = (set: (value: string) => void) => (value: string) => { touched.current = true; set(value); };
  return { timezone, setTimezone: mark(setTimezoneRaw), briefMode, setBriefMode: mark(setBriefModeRaw), briefTime, setBriefTime: mark(setBriefTimeRaw) };
}

function updateError(reason: unknown, stage: boolean) {
  const message = reason instanceof Error ? reason.message : "";
  if (message.includes("No update source is reachable")) return "无法连接更新源，请检查网络后重试。";
  if (message.includes("SHA-256")) return "更新包校验失败，请重新下载。";
  if (message.includes("manifest") || message.includes("Version must be")) return "更新源返回的版本信息无效，请稍后重试。";
  if (/[一-鿿]/.test(message)) return message;
  return stage ? "无法下载更新，请检查网络后重试。" : "无法检查更新，请检查网络后重试。";
}

function Updates() {
  const [result, setResult] = useState<UpdateResult>();
  const [current, setCurrent] = useState(buildVersion.trim());
  const action = useAction<"check" | "stage">();
  const run = (stage: boolean) => void action.run(async () => {
    if (!stage) setResult(undefined);
    try { const next = await api.checkUpdate(stage ? { stage: true } : {}); if (next.current) setCurrent(next.current); setResult(next); }
    catch (reason) { throw new Error(updateError(reason, stage)); }
  }, stage ? "stage" : "check");
  return <SettingsSection title="软件更新" description={`当前版本 ${current}`} data-feature="SETTINGS-08.02">
    {result && <NextNotice tone={result.staged ? "success" : "info"}>{result.staged ? `下载和校验完成。关闭工作台并重新启动以备份并应用更新 ${result.latest}。`
      : result.available ? `可更新到 ${result.latest}` : "暂无可用更新"}</NextNotice>}
    <SettingsNotice error={action.error} />
    <div className="next-settings-row">
      <NextButton disabled={action.busy} onClick={() => run(false)}>{action.operation === "check" ? "检查中…" : "检查更新"}</NextButton>
      {result?.available && !result.staged && <NextButton variant="primary" disabled={action.busy} onClick={() => run(true)}>{action.operation === "stage" ? "下载并校验中…" : "下载并校验"}</NextButton>}
    </div>
  </SettingsSection>;
}

export function NextSettingsTime({ setup, form, save, busy }: {
  setup?: Setup; form: TimeForm; busy: boolean; save: <T>(send: (body: T) => Promise<unknown>, body: T) => Promise<void>;
}) {
  const { timezone, setTimezone, briefMode, setBriefMode, briefTime, setBriefTime } = form;
  return <div className="next-settings-stack">
    <SettingsSection title="时区" description="用于日程和行动卡的日期时间、录入日程时的时间解释，以及每日简报的定时。微信定点采集使用电脑时区。" data-feature="SETTINGS-08.01">
      <SettingsField label="时区"><NextSelect value={timezone} onChange={event => setTimezone(event.target.value)}>
        {timeZones.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        {timezone && !timeZones.some(([value]) => value === timezone) && <option value={timezone}>{timezone}（当前值）</option>}</NextSelect></SettingsField>
      <ReasonButton variant="primary" className="justify-self-start" disabled={busy} reason={!timezone.trim() ? "先选择时区" : undefined}
        onClick={() => void save(api.saveTimezone as (b: unknown) => Promise<unknown>, { time_zone: timezone.trim(), browser_time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone })}>保存时区</ReasonButton>
    </SettingsSection>
    <SettingsSection title="每日简报" data-feature="SETTINGS-08.01">
      <SettingsField label="简报生成"><NextSelect value={briefMode} onChange={event => setBriefMode(event.target.value)}>
        <option value="daily">每日定时</option><option value="wechat">微信采集后</option><option value="off">关闭定时生成</option></NextSelect></SettingsField>
      <NextTimePicker label="每日生成时间" value={briefTime} onChange={setBriefTime} />
      {briefMode !== "off" && <p className="next-settings-hint">自动简报可使用近期归档中允许分析的微信消息。服务商与模型 · {setup?.background_model_label || "未配置"}</p>}
      <ReasonButton variant="primary" className="justify-self-start" disabled={busy} reason={!briefTime ? "先选择每日生成时间" : undefined}
        onClick={() => void save(api.saveBriefSettings as (b: unknown) => Promise<unknown>, { mode: briefMode, time: briefTime })}>保存简报设置</ReasonButton>
    </SettingsSection>
    <Updates />
  </div>;
}

export function NextSettingsInterface() {
  ensureTestPlaceholders();
  const [versions, setVersions] = useState(() => readPageVersions());
  useEffect(() => { setVersions(readPageVersions()); return subscribePageVersions(() => setVersions(readPageVersions())); }, []);
  const choose = (id: PageSwitchId, version: PageVersion) => { if (version === "next" && !hasNextPage(id)) return; writePageVersion(id, version); setVersions(readPageVersions()); };
  return <div className="next-settings-section">
    <p className="next-settings-hint">按页面选择旧版或新版界面，设置仅保存在当前浏览器。新版尚未完成的页面暂不可选。</p>
    <ul className="next-settings-list">
      {PAGE_SWITCH_ITEMS.map(item => {
        const available = hasNextPage(item.id);
        const current: PageVersion = available && versions[item.id] === "next" ? "next" : "legacy";
        return <li key={item.id} className="next-settings-list-row">
          <div className="min-w-0"><p className="next-settings-card-title">{item.label}{!available && <span className="next-settings-hint"> · 尚未提供</span>}</p>
            <p className="next-settings-hint">{item.description}</p></div>
          <NextSegmented<PageVersion> aria-label={`${item.label}界面版本`} value={current} onValueChange={value => choose(item.id, value)}
            options={[{ value: "legacy", label: "旧版" }, { value: "next", label: "新版", disabled: !available }]} />
        </li>;
      })}
    </ul>
  </div>;
}

export function NextSettingsLegacy({ googleCredentialPresent, hasMigration, migration, setMigration, refresh, toast, setReport, report }: {
  googleCredentialPresent: boolean; hasMigration: boolean; migration?: Report; setMigration: (r: Report) => void;
  refresh: () => Promise<void>; toast: Toast; report?: Report; setReport: (r?: Report) => void;
}) {
  const action = useAction();
  const removeAction = useAction();
  const [confirming, setConfirming] = useState(false);
  const shown = report ?? migration;
  return <div className="next-settings-stack">
    {googleCredentialPresent && <SettingsSection title="已保存的 Google 授权" label="已保存的 Google 授权" data-feature="SETTINGS-09.01"
      description="升级前保存的 Google 授权已不再被使用，可以移除。只删除这条凭据，不影响已有的日程与任务。">
      <SettingsNotice error={removeAction.error} />
      {confirming ? <ConfirmBar label="确认移除 Google 授权" danger confirmLabel="确认移除" busy={removeAction.busy} lines={["确定移除已保存的 Google 授权吗？此操作不能撤销。"]}
        onCancel={() => setConfirming(false)} onConfirm={() => void removeAction.run(async () => { await api.removeGoogleCredential(); setConfirming(false); toast("已移除 Google 授权"); await refresh(); })} />
        : <NextButton variant="danger-outline" className="justify-self-start" onClick={() => setConfirming(true)}>移除已保存的 Google 授权</NextButton>}
    </SettingsSection>}
    {(hasMigration || !!report) && <SettingsSection title="旧数据迁移" label="迁移预览与结果" data-feature="SETTINGS-09.02"
      description="将旧版本工作台的个人配置、本地日程与微信规则无损导入当前数据目录，不会自动上传云端。">
      <SettingsNotice error={action.error} />
      {shown && <MigrationReport data={shown} />}
      {hasMigration && <ReasonButton variant="primary" className="justify-self-start" disabled={action.busy} reason={!migration ? "迁移预览还在读取" : undefined}
        onClick={() => void action.run(async () => {
          const result = await api.migrateLegacy({ dry_run: false });
          setReport(result);
          setMigration(await api.legacyReport());
          const failures = Array.isArray(result.failures) ? result.failures.length : 0;
          const applied = typeof result.applied === "number" ? result.applied : 0;
          toast(failures ? `迁移完成，但有 ${failures} 项失败` : applied ? `已迁移 ${applied} 项` : "没有需要迁移的内容", failures ? "danger" : "default");
          await refresh();
        })}>确认迁移</ReasonButton>}
    </SettingsSection>}
    {!googleCredentialPresent && !hasMigration && !report && <NextEmpty variant="card">没有发现需要迁移的旧数据。</NextEmpty>}
  </div>;
}

function MigrationReport({ data }: { data: Report }) {
  const actions = Array.isArray(data.actions) ? data.actions : [];
  const failures = Array.isArray(data.failures) ? data.failures : [];
  const dryRun = data.dry_run === true;
  const applied = typeof data.applied === "number" ? data.applied : 0;
  const skipped = typeof data.skipped === "number" ? data.skipped : 0;
  return <div className="next-settings-card">
    <div className="next-settings-row next-settings-between"><span className="next-settings-card-title">{dryRun ? "迁移预览结果" : "迁移执行结果"}</span>
      <Pill tone={failures.length ? "danger" : applied || actions.length ? "success" : "neutral"}>{failures.length ? `失败 ${failures.length} 项` : dryRun ? (actions.length ? `待写入 ${actions.length} 项` : "无需迁移") : applied ? `已写入 ${applied} 项` : "无需迁移"}</Pill></div>
    {!dryRun && <p className="next-settings-hint">{applied ? `本次实际写入或合并 ${applied} 项文件` : "本次没有写入任何文件"}{skipped ? ` · 已跳过 ${skipped} 项（目标已有内容，保持不动）` : ""}</p>}
    {dryRun && !actions.length && !failures.length && <p className="next-settings-hint">当前数据目录已是干净或最新状态，没有检测到需要导入的旧版配置。</p>}
    <ul className="next-settings-stack">{actions.map((item, i) => <li key={i} className="next-settings-text">{formatMigrationAction(item)}</li>)}
      {failures.map((item, i) => <li key={`f${i}`} className="next-settings-text is-danger">{formatMigrationFailure(item)}</li>)}</ul>
  </div>;
}

const events: Record<string, string> = {
  session: "助手已连接", turn_started: "开始运行", turn_ended: "本轮结束", queued: "进入队列", message: "助手消息", user_message: "用户消息", thinking: "思考",
  tool_call: "调用工具", tool_result: "工具结果", file_change: "文件变更", test: "测试", question: "助手提问", error: "错误", assignment_started: "开始分工",
  assignment_ended: "分工结束", assignments_stopped: "分工已停止", orca_launch: "发送到 Orca", dispatch_recorded: "派单记录", activity: "卡片动态",
  collection_started: "开始采集", stage_started: "开始阶段", stage_finished: "阶段结束", stage_progress: "阶段进度", stage_snapshot: "阶段记录",
  collection_finished: "采集结束", artifacts_recorded: "写入归档",
};
const states = { ...runStates, queued: "排队中", done: "已完成", closed: "已结束", launched: "已发送", unknown: "待确认", expired: "已过期" } as Record<string, string>;
const actionNames: Record<string, string> = { started: "开始", ended: "结束", asked: "提问", answered: "回复", created: "创建", updated: "更新", deleted: "删除", assignment_started: "开始分工", assignment_ended: "分工结束" };

function Entry({ event }: { event: DiagnosticEvent }) {
  const state = event.state || event.outcome?.state;
  const activity = event.activity;
  const stage = stageNames[event.stage as keyof typeof stageNames];
  const error = event.error_detail || event.outcome?.error;
  const text = error || event.text || event.summary || event.skip_reason || activity?.summary || activity?.question || activity?.answer || event.outcome?.last_summary;
  return <li className="next-settings-entry">
    <div className="next-settings-row next-settings-between">
      <span className="next-settings-card-title">{events[event.kind] || "其他事件"}{stage && ` · ${stage}`}{activity && actionNames[activity.action] && ` · ${actionNames[activity.action]}`}{state && ` · ${states[state] || "状态未知"}`}</span>
      {event.at && <time dateTime={event.at} className="next-settings-hint tabular-nums">{formatDateTime(event.at)}</time>}
    </div>
    {event.progress && <p className="next-settings-hint tabular-nums">已处理 {event.progress.completed} 项，共 {event.progress.total} 项{event.progress.failed > 0 && ` · 失败 ${event.progress.failed} 项`}</p>}
    {text && <p className={`next-settings-text${error || event.kind === "error" ? " is-danger" : ""}`}>{text}</p>}
    <details><summary className="next-settings-hint">查看详情</summary><pre className="next-settings-pre" tabIndex={0} role="group" aria-label="事件详情原文">{JSON.stringify(event, null, 2)}</pre></details>
  </li>;
}

export function NextSettingsDiagnostics() {
  const [kind, setKind] = useState<DiagnosticKind>("dispatch");
  const [id, setId] = useState("");
  const [result, setResult] = useState<DiagnosticResult>();
  const action = useAction();
  const label = kind === "dispatch" ? "派单编号" : "采集轮次编号";
  return <div className="next-settings-stack" data-feature="SETTINGS-10.01">
    <form className="next-settings-card" onSubmit={event => { event.preventDefault(); if (!id.trim()) return; setResult(undefined); void action.run(async () => setResult(await api.diagnostics(kind, id.trim()))); }}>
      <div className="next-settings-grid2">
        <SettingsField label="记录类型"><NextSelect aria-label="记录类型" value={kind} disabled={action.busy} onChange={event => { setKind(event.target.value === "collection" ? "collection" : "dispatch"); setId(""); setResult(undefined); }}>
          <option value="dispatch">派单</option><option value="collection">微信采集</option></NextSelect></SettingsField>
        <SettingsField label={label}><input className="next-field-input" value={id} maxLength={128} disabled={action.busy} onChange={event => setId(event.target.value)} /></SettingsField>
      </div>
      <ReasonButton type="submit" variant="primary" className="justify-self-start" disabled={action.busy} reason={!id.trim() ? `先填写${label}` : undefined}>{action.busy ? "正在查询…" : "查询"}</ReasonButton>
    </form>
    {action.busy && <NextNotice>正在读取事件记录…</NextNotice>}
    {!action.busy && <SettingsNotice error={result ? "" : action.error} />}
    {result && <SettingsSection title="事件记录" label="查询结果" description={<span className="break-all tabular-nums">{result.id}</span>}>
      {result.kind === "collection" && <div><Pill>{states[result.run.state] || "状态未知"}</Pill>{result.run.error && <p className="next-settings-text is-danger">{result.run.error}</p>}</div>}
      {result.kind === "dispatch" && result.runs.map(run => <div key={run.id} className="next-settings-stack">
        <div className="next-settings-row"><span className="next-settings-card-title">{run.agent || "助手"}</span><Pill>{states[run.state] || "状态未知"}</Pill></div>
        {(run.error || run.conclusion) && <p className={`next-settings-text${run.error ? " is-danger" : ""}`}>{run.error || run.conclusion}</p>}</div>)}
      {result.events.length ? <ol className="next-settings-entries">{result.events.map((event, i) => <Entry key={event.seq ?? `event-${i}`} event={event} />)}</ol> : <NextEmpty>该编号暂无事件记录。</NextEmpty>}
    </SettingsSection>}
  </div>;
}
