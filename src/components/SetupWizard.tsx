import { useState, type ReactNode } from "react";
import { Check } from "lucide-react";
import { apiPost } from "@/lib/api";
import type { Setup } from "@/lib/model";
import { aiSetupPayload, type ModelDraft, type RoutingRule } from "@/lib/setup";
import { cn } from "@/lib/utils";
import { Button, Select } from "./ui/controls";
import { Notice, useAction } from "./shared";
import { AssistantPicker, assistantOptions, CollectorInstaller, initialAssistants, initialRules, ModelConnection,
  RoutingEditor, SkillInstaller } from "./SetupControls";

const steps = ["欢迎", "消息来源", "AI 与分工", "日程方式", "开始使用"];
const benefits = [["收进微信与日常待办", "零散消息整理成结构化行动卡"], ["一键派给顺手的 AI", "按任务类别指定常用助手"],
  ["定时产出每日简报", "汇总进度与截止提醒"]];
/** Collection cadences; saved hours and times are kept so passing this step again never resets them. */
function wechatSchedules(setup?: Setup): Record<string, { label: string; body: object }> {
  const saved = setup?.wechat_schedule; // the backend's resolved cadence, including legacy frequency fields
  const hours = saved?.interval_hours || setup?.settings.interval_hours || 2;
  const times = saved?.fixed_times?.length ? saved.fixed_times : setup?.settings.fixed_times?.length ? setup.settings.fixed_times : ["09:00", "21:00"];
  return {
    manual: { label: "仅手动触发", body: { schedule_mode: "manual" } },
    interval: { label: `每 ${hours} 小时采集一次`, body: { schedule_mode: "interval", interval_hours: hours } },
    fixed_times: { label: `每天 ${times.join("、")} 采集`, body: { schedule_mode: "fixed_times", fixed_times: times } },
  };
}

function Choice({ name, value, current, title, detail, disabled, onSelect }: {
  name: string; value: string; current: string; title: string; detail: string; disabled?: boolean; onSelect: (value: string) => void;
}) {
  return <label className={cn("flex min-w-0 cursor-pointer gap-3 rounded-node border border-[var(--border-hairline)] bg-card p-3.5 shadow-paper transition-colors",
    current === value && "border-primary bg-accent/60", disabled && "cursor-not-allowed opacity-60")}>
    <input type="radio" name={name} value={value} checked={current === value} disabled={disabled} onChange={() => onSelect(value)}
      className="mt-1 size-4 shrink-0 accent-[var(--primary)]" />
    <span className="grid min-w-0 gap-0.5"><span className="text-sm font-semibold">{title}</span><span className="text-xs leading-relaxed text-slate">{detail}</span></span>
  </label>;
}

function Section({ title, detail, children }: { title: string; detail?: string; children: ReactNode }) {
  return <section className="grid gap-3 rounded-node border border-[var(--border-hairline)] bg-secondary/70 p-4">
    <div className="grid gap-0.5"><h3 className="text-sm font-semibold">{title}</h3>{detail && <p className="text-xs text-muted-foreground">{detail}</p>}</div>
    {children}
  </section>;
}

export function SetupWizard({ setup, refresh, openSettings, startWith, initialStep }: {
  setup?: Setup; refresh: () => Promise<void>; openSettings: (tab: string, resumeStep: number) => void;
  startWith: (next?: "card" | "schedule") => void; initialStep?: number;
}) {
  // The backend records the last saved step (messages → 2, ai → 3, schedule → 4); a reload resumes there.
  // Settings saves write the same field, so this is a best-effort resume, not a progress guarantee.
  const [step, setStep] = useState(() => initialStep ?? Math.min(Math.max(setup?.settings.step || 0, 0), steps.length - 1));
  const [notice, setNotice] = useState("");
  const [source, setSource] = useState(setup?.settings.wechat ? "wechat" : "manual");
  const schedules = wechatSchedules(setup);
  const [wechatSchedule, setWechatSchedule] = useState(() => {
    // Keep a saved cadence; a first-time choice of automatic organizing starts on a schedule, not manual.
    const saved = setup?.settings.wechat ? setup.wechat_schedule?.schedule_mode || setup.settings.wechat_schedule_mode || "" : "";
    return Object.hasOwn(schedules, saved) ? saved : "interval";
  });
  const [assistants, setAssistants] = useState(() => initialAssistants(setup));
  const [rules, setRules] = useState(() => initialRules(setup));
  const [scheduleMode, setScheduleMode] = useState(setup?.settings.schedule_mode === "google" ? "google" : "local");
  const action = useAction();
  const googleReady = !!setup?.google_linked && setup.settings.google_enabled !== false;
  const go = (next: number, save?: () => Promise<string | void>) => void action.run(async () => {
    const message = save ? await save() : "";
    setNotice(message || "");
    if (save) await refresh();
    setStep(next);
  });
  const [modelDraft, setModelDraft] = useState<ModelDraft>();
  const editRule = (id: string, rule?: RoutingRule) => setRules(current => {
    const { [id]: _removed, ...rest } = current;
    return rule ? { ...current, [id]: rule } : rest;
  });
  const savedSchedule = schedules[setup?.wechat_schedule?.schedule_mode || ""]?.body || {};

  const body = [
    <div key="welcome" className="grid gap-3">
      <p className="text-base font-semibold">把散落的消息理成秩序，让 AI 替你跑完第一步</p>
      <ul className="grid gap-2">{benefits.map(([title, detail]) => <li key={title} className="grid gap-0.5 rounded-node bg-secondary px-4 py-3">
        <span className="text-sm font-semibold">{title}</span><span className="text-xs text-slate">{detail}</span></li>)}</ul>
      <p className="text-xs text-muted-foreground">约 2 分钟完成本机配置，每一步之后都能在设置里修改。</p>
    </div>,
    <div key="messages" className="grid gap-3">
      <div className="grid gap-2 sm:grid-cols-2">
        <Choice name="setup-source" value="manual" current={source} onSelect={setSource} title="先用手动建卡与粘贴"
          detail="不连微信，在「智能导入」粘贴聊天或纪要让 AI 提取待办" />
        <Choice name="setup-source" value="wechat" current={source} onSelect={setSource} title="自动整理微信待办"
          detail="按计划采集微信消息，生成候选卡与日报" />
      </div>
      <Section title="微信采集工具" detail={source === "manual" ? "手动模式不需要采集工具；之后想采集微信消息时，需先安装。" : "自动整理需要本机安装微信采集工具。"}>
        <CollectorInstaller setup={setup} refresh={refresh} />
        {source === "wechat" && <label className="grid gap-1.5 text-xs font-semibold text-slate">采集频率
          <Select aria-label="采集频率" value={wechatSchedule} onChange={event => setWechatSchedule(event.target.value)}>
            {Object.entries(schedules).map(([value, row]) => <option key={value} value={value}>{row.label}</option>)}
          </Select></label>}
      </Section>
    </div>,
    <div key="ai" className="grid gap-3">
      <Section title="常用 AI 助手" detail="检测本机已安装的命令行助手，或直接勾选你常用的助手。">
        <AssistantPicker setup={setup} selected={assistants} onChange={setAssistants} />
        {assistants.length === 1 && <p className="text-xs text-slate">只用一个助手时，派单会统一交给它，并生成结构化派单提示词。</p>}
      </Section>
      <Section title="任务分工" detail="为常见任务指定助手，派单时自动推荐。">
        <RoutingEditor rules={rules} agents={assistants} labels={assistantOptions(setup)} onChange={editRule} />
      </Section>
      <Section title="工作台技能"><SkillInstaller /></Section>
      <details className="grid gap-2">
        <summary className="cursor-pointer text-sm font-semibold">配置内置模型（可稍后在设置中填写）</summary>
        <div className="mt-2"><ModelConnection setup={setup} refresh={refresh} onDraft={setModelDraft} /></div>
      </details>
    </div>,
    <div key="schedule" className="grid gap-3">
      <div className="grid gap-2 sm:grid-cols-2">
        <Choice name="setup-schedule" value="local" current={scheduleMode} onSelect={setScheduleMode} title="本地日程" detail="日程和待办保存在本机" />
        <Choice name="setup-schedule" value="google" current={scheduleMode} onSelect={setScheduleMode} disabled={!googleReady}
          title="Google 日程" detail={googleReady ? "与 Google 日历和 Tasks 同步" : "需先在设置中上传凭据并授权 Google"} />
      </div>
      {!googleReady && <div className="flex flex-wrap items-center gap-2 text-xs text-slate">
        <span>想用 Google 日程？先在设置中完成授权，关闭设置后会回到这一步。</span>
        <Button size="sm" variant="secondary" onClick={() => openSettings("google", 3)}>前往 Google 授权</Button>
      </div>}
    </div>,
    <div key="start" className="grid gap-3">
      <ul className="grid gap-1.5 text-sm">
        {[["消息来源", setup?.settings.wechat ? "微信自动采集" : "手动建卡与粘贴"],
          ["常用助手", assistants.length ? assistants.map(key => assistantOptions(setup)[key] || key).join("、") : "未选择"],
          ["内置模型", setup?.model_label || "未配置"],
          ["日程方式", setup?.settings.schedule_mode === "google" ? "Google 日程" : "本地日程"]].map(([label, value]) =>
          <li key={label} className="flex flex-wrap justify-between gap-2 rounded-input bg-secondary px-3 py-2"><span className="text-slate">{label}</span><span className="font-medium">{value}</span></li>)}
      </ul>
      <p className="text-xs text-muted-foreground">用行动卡记录要推进的事，用日程记录活动和待办。</p>
    </div>,
  ];

  const finish = (next?: "card" | "schedule") => void action.run(async () => {
    await apiPost("/api/setup/complete");
    await refresh();
    startWith(next);
  });

  return <div className="grid gap-4">
    <ol aria-label="配置步骤" className="flex flex-wrap gap-1.5">
      {steps.map((name, index) => <li key={name} aria-current={index === step ? "step" : undefined}
        className={cn("inline-flex items-center gap-1 rounded-pill px-2.5 py-1 text-xs", index === step ? "bg-primary text-primary-foreground" :
          index < step ? "bg-accent text-accent-foreground" : "bg-secondary text-slate")}>
        {index < step && <Check aria-hidden="true" className="size-3" />}{name}
        {index < step && <span className="sr-only">（已完成）</span>}
      </li>)}
    </ol>
    {notice && <Notice>{notice}</Notice>}
    {action.error && <Notice error>{action.error}</Notice>}
    {body[step]}
    <footer className="flex flex-wrap justify-end gap-2 border-t border-[var(--border-hairline)] pt-3">
      {step === 0 && <>
        <Button variant="ghost" disabled={action.busy} onClick={() => finish()}>跳过，直接使用</Button>
        <Button onClick={() => go(1)}>开始配置</Button>
      </>}
      {step > 0 && step < 4 && <Button variant="ghost" disabled={action.busy} onClick={() => { setNotice(""); setStep(step - 1); }}>上一步</Button>}
      {step === 1 && <Button disabled={action.busy || !setup} onClick={() => go(2, async () => {
        const result = await apiPost<{ warning?: string }>("/api/setup/messages", source === "wechat"
          ? { wechat: true, automation: true, ...schedules[wechatSchedule].body }
          : { wechat: false, automation: false, ...savedSchedule }); // keep the saved cadence for when WeChat is turned back on
        return result.warning;
      })}>下一步，连接 AI</Button>}
      {step === 2 && <Button disabled={action.busy || !setup || Object.values(rules).some(rule => !rule.name.trim())}
        onClick={() => go(3, async () => { await apiPost("/api/setup/ai", aiSetupPayload(assistants, rules, modelDraft)); })}>下一步，设置日程</Button>}
      {step === 3 && <Button disabled={action.busy || !setup || (scheduleMode === "google" && !googleReady)}
        onClick={() => go(4, async () => { await apiPost("/api/setup/schedule", { mode: scheduleMode }); })}>下一步</Button>}
      {step === 4 && ([["稍后添加", undefined], ["新建日程", "schedule"], ["新建行动卡", "card"]] as const).map(([label, next]) =>
        <Button key={label} variant={next === "card" ? "primary" : "secondary"} disabled={action.busy} onClick={() => finish(next)}>{label}</Button>)}
    </footer>
  </div>;
}
