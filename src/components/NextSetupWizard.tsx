import { useEffect, useRef, useState, type ReactNode } from "react";
import { Check, CheckCircle2, Plus, Search, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import type { Setup } from "@/lib/model";
import { aiSetupPayload, collectorInstallOutcome, detectedAssistantKeys, type ModelDraft, type RoutingRule } from "@/lib/setup";
import { useToast } from "@/components/ui";
import { useAction } from "./shared";
import { assistantOptions, initialAssistants, initialRules } from "./SetupControls";
import { benefits, steps, wechatSchedules } from "./SetupWizard";
import { InboxTag, NextField } from "./NextInboxParts";
import { NextButton, NextCheckbox, NextDisabledReason, NextDisclosure, NextNotice, NextSelect } from "./next-ui";

function Choice({ name, value, current, title, detail, onSelect }: {
  name: string; value: string; current: string; title: string; detail: string; onSelect: (value: string) => void;
}) {
  return <label className={`nov-choice${current === value ? " is-selected" : ""}`}>
    <input type="radio" name={name} value={value} checked={current === value} onChange={() => onSelect(value)} />
    <span className="nov-choice-text"><span className="nov-choice-title">{title}</span><span className="nov-hint">{detail}</span></span>
  </label>;
}

function Section({ title, detail, children }: { title: string; detail?: string; children: ReactNode }) {
  return <section className="nov-card">
    <div className="nov-stack nov-tight"><h3 className="nov-card-title">{title}</h3>{detail && <p className="nov-hint">{detail}</p>}</div>
    {children}
  </section>;
}

function NextAssistantPicker({ setup, selected, onChange }: { setup?: Setup; selected: string[]; onChange: (value: string[]) => void }) {
  const options = assistantOptions(setup);
  const [detected, setDetected] = useState<string[]>();
  const detect = useAction();
  const latest = useRef(selected);
  latest.current = selected;
  return <div className="nov-stack">
    <div className="nov-row">
      <NextButton size="sm" disabled={detect.busy} onClick={() => void detect.run(async () => {
        const result = await api.detectAgents();
        const keys = detectedAssistantKeys(result.installed, options, setup?.agent_aliases);
        setDetected(keys);
        const current = latest.current; // 检测期间用户可能又改了勾选
        if (keys.length) onChange([...current, ...keys.filter(key => !current.includes(key))]);
      })}><Search className="size-4" aria-hidden="true" />{detect.busy ? "正在检测…" : "检测本机助手"}</NextButton>
      {detected && <span role="status" className="nov-hint">{detected.length
        ? `检测到 ${detected.length} 个本机助手：${detected.map(key => options[key] || key).join("、")}，已自动勾选`
        : "未检测到本机命令行助手，可直接勾选常用助手"}</span>}
    </div>
    {detect.error && <NextNotice tone="danger">{detect.error}</NextNotice>}
    <div className="nov-row nov-wrap">{Object.entries(options).map(([key, label]) => <span key={key} className="nov-row">
      <NextCheckbox label={label} checked={selected.includes(key)}
        onCheckedChange={checked => onChange(checked ? [...selected, key] : selected.filter(item => item !== key))} />
      {detected?.includes(key) && <InboxTag tone="success">本机已安装</InboxTag>}
    </span>)}</div>
  </div>;
}

function NextRoutingEditor({ rules, agents, labels, onChange }: {
  rules: Record<string, RoutingRule>; agents: string[]; labels: Record<string, string>;
  /** `undefined` 表示删除自定义任务类别。 */
  onChange: (id: string, rule?: RoutingRule) => void;
}) {
  // randomUUID 只在安全上下文里有；局域网 http:// 地址仍要唯一编号。
  const newId = () => `custom_${globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`}`;
  const emptyName = Object.values(rules).some(rule => !rule.name.trim());
  return <div className="nov-stack">
    {Object.entries(rules).map(([id, rule]) => <div key={id} className="nov-sub">
      {id.startsWith("custom_") ? <div className="nov-row">
        <input className="next-field-input" aria-label="任务类别" placeholder="任务名称（必填）" value={rule.name} onChange={event => onChange(id, { ...rule, name: event.target.value })} />
        <NextButton size="icon" variant="ghost" aria-label="删除任务类别" onClick={() => onChange(id)}><Trash2 className="size-4" aria-hidden="true" /></NextButton>
      </div> : <span className="nov-choice-title">{rule.name}</span>}
      {agents.length ? <div className="nov-row nov-wrap">{agents.map(name => <NextCheckbox key={name} label={labels[name] || name}
        checked={rule.agents.includes(name)}
        onCheckedChange={checked => onChange(id, { ...rule, agents: checked ? [...rule.agents, name] : rule.agents.filter(agent => agent !== name) })} />)}</div>
        : <p className="nov-hint">先在上方勾选常用助手</p>}
    </div>)}
    <NextButton className="nov-self-start" size="sm" onClick={() => onChange(newId(), { name: "", agents: [], model: "", instruction: "" })}>
      <Plus className="size-4" aria-hidden="true" />添加任务类别</NextButton>
    {emptyName && <p role="alert" className="nov-error-text">请填写新任务类别的名称，或删除它后再保存。</p>}
  </div>;
}

function NextCollectorInstaller({ setup, refresh }: { setup?: Setup; refresh: () => Promise<void> }) {
  const [outcome, setOutcome] = useState<ReturnType<typeof collectorInstallOutcome>>();
  const action = useAction();
  if (setup?.wechat_available) return <p className="nov-ok"><CheckCircle2 className="size-4" aria-hidden="true" />微信采集工具已就绪</p>;
  return <div className="nov-stack">
    <div className="nov-row">
      <InboxTag tone="attention">未安装微信采集工具</InboxTag>
      <NextButton size="sm" disabled={action.busy || !setup} onClick={() => void action.run(async () => {
        const result = collectorInstallOutcome(await api.installWechatCollector());
        setOutcome(result);
        if (result.ready) await refresh();
      })}>{action.busy ? "正在安装…" : "一键安装采集工具"}</NextButton>
    </div>
    {(action.error || outcome) && <NextNotice tone={action.error || outcome?.failed ? "danger" : "info"}>{action.error || outcome?.text}</NextNotice>}
  </div>;
}

const endpoints = [["硅基流动", "https://api.siliconflow.cn/v1"], ["玻尔", "https://openapi.dp.tech/openapi/v1"],
  ["DeepSeek", "https://api.deepseek.com/v1"], ["OpenRouter", "https://openrouter.ai/api/v1"]] as const;

function NextModelConnection({ setup, refresh, onDraft }: { setup?: Setup; refresh: () => Promise<void>; onDraft?: (draft?: ModelDraft) => void }) {
  const [customApi, setCustomApi] = useState(setup?.settings.custom_api || "");
  const [model, setModel] = useState(setup?.settings.builtin_model || "");
  const [key, setKey] = useState("");
  const [saved, setSaved] = useState(false);
  const action = useAction();
  const toast = useToast();
  useEffect(() => { // setup 可能在挂载后才到；只填用户还没输入的字段
    if (setup?.settings.custom_api) setCustomApi(current => current || setup.settings.custom_api || "");
    if (setup?.settings.builtin_model) setModel(current => current || setup.settings.builtin_model || "");
  }, [setup?.settings.custom_api, setup?.settings.builtin_model]);
  const pending = model.trim() !== (setup?.settings.builtin_model || "") || customApi.trim() !== (setup?.settings.custom_api || "");
  useEffect(() => { onDraft?.(pending ? { customApi, model } : undefined); }, [pending, customApi, model]); // eslint-disable-line react-hooks/exhaustive-deps
  const reason = "setup-model-reason";
  const blocked = !customApi.trim() || !model.trim();
  return <section className="nov-card">
    <div className="nov-row">
      <div className="nov-stack nov-tight"><h3 className="nov-card-title">API 服务</h3><p className="nov-hint">支持 OpenAI 兼容接口</p></div>
      <span className="nov-push"><InboxTag tone={setup?.settings.builtin_model ? "success" : "muted"}>{setup?.settings.builtin_model || "未配置"}</InboxTag></span>
    </div>
    <NextField label="接口地址 Base URL"><input className="next-field-input" aria-label="接口地址 Base URL" value={customApi} placeholder="https://api.siliconflow.cn/v1" onChange={event => setCustomApi(event.target.value)} /></NextField>
    <div className="nov-row nov-wrap">
      <span className="nov-hint">常用接口示例：</span>
      {endpoints.map(([label, url]) => <NextButton key={label} size="sm" onClick={() => setCustomApi(url)}>{label}</NextButton>)}
    </div>
    <NextField label="模型名称"><input className="next-field-input" aria-label="模型名称" value={model} placeholder="例如 deepseek-ai/DeepSeek-V3" onChange={event => setModel(event.target.value)} /></NextField>
    <NextField label="API 密钥"><input className="next-field-input" aria-label="API 密钥" type="password" autoComplete="off" value={key} placeholder="输入接口密钥，留空沿用已保存密钥" onChange={event => setKey(event.target.value)} /></NextField>
    {action.error && <NextNotice tone="danger">{action.error}</NextNotice>}
    {saved && !action.error && <NextNotice tone="success">模型连接已保存</NextNotice>}
    <div className="nov-row">
      <NextButton variant="primary" aria-describedby={blocked ? reason : undefined} disabled={action.busy || blocked} onClick={() => void action.run(async () => {
        setSaved(false);
        await api.saveCredential({ provider: "OpenAI 兼容", key, builtin_model: model.trim(), custom_api: customApi.trim() });
        setKey("");
        setSaved(true);
        toast("模型连接已保存");
        await refresh();
      })}>{action.busy ? "正在测试…" : "测试并保存模型"}</NextButton>
      {blocked && <NextDisabledReason id={reason}>请填写接口地址和模型名称</NextDisabledReason>}
    </div>
  </section>;
}

/** 弹窗打开时焦点放在主按钮：React 的 autoFocus 不写 autofocus 属性，showModal() 会把焦点给第一个控件（关闭按钮），所以直接写原生属性。 */
const markAutofocus = (node: HTMLButtonElement | null) => node?.setAttribute("autofocus", "");

/** 首次设置向导（SHELL-05）：五步流程、接口调用与旧版完全一致，只换样式；第 5 步「新建日程」由外层跳转日历页新建。 */
export function NextSetupWizard({ setup, refresh, startWith }: {
  setup?: Setup; refresh: () => Promise<void>; startWith: (next?: "card" | "schedule") => void;
}) {
  const [step, setStep] = useState(() => Math.min(Math.max(setup?.settings.step || 0, 0), steps.length - 1));
  const [notice, setNotice] = useState("");
  const [source, setSource] = useState(setup?.settings.wechat ? "wechat" : "manual");
  const schedules = wechatSchedules(setup);
  const [wechatSchedule, setWechatSchedule] = useState(() => {
    const saved = setup?.settings.wechat ? setup.wechat_schedule?.schedule_mode || setup.settings.wechat_schedule_mode || "" : "";
    return Object.hasOwn(schedules, saved) ? saved : "interval";
  });
  const [assistants, setAssistants] = useState(() => initialAssistants(setup));
  const [rules, setRules] = useState(() => initialRules(setup));
  const action = useAction();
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
  const badRule = Object.values(rules).some(rule => !rule.name.trim());

  const body = [
    <div key="welcome" className="nov-stack">
      <p className="nov-lead">把散落的消息理成秩序，让 AI 替你跑完第一步</p>
      <ul className="nov-list">{benefits.map(([title, detail]) => <li key={title} className="nov-sub">
        <span className="nov-choice-title">{title}</span><span className="nov-hint">{detail}</span></li>)}</ul>
      <p className="nov-hint">约 2 分钟完成本机配置，每一步之后都能在设置里修改。</p>
    </div>,
    <div key="messages" className="nov-stack">
      <div className="nov-grid-2">
        <Choice name="setup-source" value="manual" current={source} onSelect={setSource} title="先用手动建卡与粘贴"
          detail="不连微信，在「智能导入」粘贴聊天或纪要让 AI 提取待办" />
        <Choice name="setup-source" value="wechat" current={source} onSelect={setSource} title="采集微信消息生成候选"
          detail="按计划采集微信消息，生成候选卡与日报" />
      </div>
      <Section title="微信采集工具" detail={source === "manual" ? "手动模式不需要采集工具；之后想采集微信消息时，需先安装。" : "微信采集需要本机安装微信采集工具。"}>
        <NextCollectorInstaller setup={setup} refresh={refresh} />
        {source === "wechat" && <NextField label="采集频率">
          <NextSelect aria-label="采集频率" value={wechatSchedule} onChange={event => setWechatSchedule(event.target.value)}>
            {Object.entries(schedules).map(([value, row]) => <option key={value} value={value}>{row.label}</option>)}
          </NextSelect></NextField>}
      </Section>
    </div>,
    <div key="ai" className="nov-stack">
      <Section title="常用 AI 助手" detail="检测本机已安装的命令行助手，或直接勾选你常用的助手。">
        <NextAssistantPicker setup={setup} selected={assistants} onChange={setAssistants} />
        {assistants.length === 1 && <p className="nov-hint">只用一个助手时，派单会统一交给它，并生成结构化派单提示词。</p>}
      </Section>
      <Section title="任务分工" detail="为常见任务指定助手，派单时自动推荐。">
        <NextRoutingEditor rules={rules} agents={assistants} labels={assistantOptions(setup)} onChange={editRule} />
      </Section>
      <NextDisclosure title="配置内置模型（可稍后在设置中填写）">
        <NextModelConnection setup={setup} refresh={refresh} onDraft={setModelDraft} />
      </NextDisclosure>
    </div>,
    <p key="schedule" className="nov-lead">日程和待办保存在本机。</p>,
    <div key="start" className="nov-stack">
      <ul className="nov-list">
        {[["消息来源", setup?.settings.wechat ? "微信自动采集" : "手动建卡与粘贴"],
          ["常用助手", assistants.length ? assistants.map(key => assistantOptions(setup)[key] || key).join("、") : "未选择"],
          ["内置模型", setup?.model_label || "未配置"],
          ["日程方式", "本地日程"]].map(([label, value]) =>
          <li key={label} className="nov-summary-row"><span className="nov-hint">{label}</span><span className="nov-choice-title">{value}</span></li>)}
      </ul>
      <p className="nov-hint">用行动卡记录要推进的事，用日程记录活动和待办。</p>
    </div>,
  ];

  const finish = (next?: "card" | "schedule") => void action.run(async () => {
    await api.completeSetup();
    await refresh();
    startWith(next);
  });
  const reason = "setup-next-reason";

  return <div className="nov-stack">
    <ol aria-label="配置步骤" className="nov-steps">
      {steps.map((name, index) => <li key={name} aria-current={index === step ? "step" : undefined}
        className={`nov-step${index === step ? " is-current" : index < step ? " is-done" : ""}`}>
        {index < step && <Check aria-hidden="true" className="size-3" />}{name}
        {index < step && <span className="sr-only">（已完成）</span>}
      </li>)}
    </ol>
    {notice && <NextNotice>{notice}</NextNotice>}
    {action.error && <NextNotice tone="danger">{action.error}</NextNotice>}
    {body[step]}
    <footer className="nov-footer">
      {step === 2 && badRule && <NextDisabledReason id={reason}>请先填写或删除空名称的任务类别</NextDisabledReason>}
      {step === 0 && <>
        <NextButton data-feature="SHELL-05.02" variant="ghost" disabled={action.busy} onClick={() => finish()}>跳过，直接使用</NextButton>
        <NextButton data-feature="SHELL-05.02" variant="primary" ref={markAutofocus} onClick={() => go(1)}>开始配置</NextButton>
      </>}
      {step > 0 && step < 4 && <NextButton variant="ghost" disabled={action.busy} onClick={() => { setNotice(""); setStep(step - 1); }}>上一步</NextButton>}
      {step === 1 && <NextButton data-feature="SHELL-05.03" variant="primary" disabled={action.busy || !setup} onClick={() => go(2, async () => {
        const result = await api.saveMessages(source === "wechat"
          ? { wechat: true, ...schedules[wechatSchedule].body }
          : { wechat: false, ...savedSchedule }); // 保留已存的采集频率，之后再开微信采集时沿用
        return result.warning;
      })}>下一步，连接 AI</NextButton>}
      {step === 2 && <NextButton data-feature="SHELL-05.04" variant="primary" aria-describedby={badRule ? reason : undefined}
        disabled={action.busy || !setup || badRule}
        onClick={() => go(3, async () => { await api.saveAi(aiSetupPayload(assistants, rules, modelDraft)); })}>下一步，设置日程</NextButton>}
      {step === 3 && <NextButton data-feature="SHELL-05.05" variant="primary" disabled={action.busy || !setup}
        onClick={() => go(4, async () => { await api.saveScheduleMode(); })}>下一步</NextButton>}
      {step === 4 && ([["稍后添加", undefined], ["新建日程", "schedule"], ["新建行动卡", "card"]] as const).map(([label, next]) =>
        <NextButton key={label} data-feature="SHELL-05.05" variant={next === "card" ? "primary" : "secondary"} disabled={action.busy} onClick={() => finish(next)}>{label}</NextButton>)}
    </footer>
  </div>;
}
