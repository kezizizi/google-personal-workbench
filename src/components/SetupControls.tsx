import { useEffect, useRef, useState } from "react";
import { CheckCircle2, Plus, Search, Trash2, Wrench } from "lucide-react";
import { apiPost } from "@/lib/api";
import type { Setup } from "@/lib/model";
import { assistantKeys, collectorInstallOutcome, detectedAssistantKeys, normalizedRules, routingRules, skillInstallOutcome,
  type DetectedAgent, type InstallResult, type ModelDraft, type RoutingRule } from "@/lib/setup";
import { Badge, Button, Checkbox, Input, Textarea } from "./ui/controls";
import { useToast } from "./ui/toast";
import { Field, Notice, useAction } from "./shared";

/** Selectable assistant keys with display names; saved keys outside the catalog stay visible so saving never drops them. */
export function assistantOptions(setup?: Setup): Record<string, string> {
  const catalog = setup?.assistants_catalog || {};
  const options = { ...catalog };
  for (const tool of setup?.settings.tools || []) {
    if (!assistantKeys([tool], catalog, setup?.agent_aliases).length && setup?.catalog?.[tool] !== undefined) options[tool] = tool;
  }
  return options;
}
export function initialAssistants(setup?: Setup): string[] {
  const options = assistantOptions(setup);
  return assistantKeys(setup?.settings.tools, options, setup?.agent_aliases);
}

export function initialRules(setup?: Setup) {
  return normalizedRules(routingRules(setup), assistantOptions(setup), setup?.agent_aliases);
}

export function AssistantPicker({ setup, selected, onChange }: { setup?: Setup; selected: string[]; onChange: (value: string[]) => void }) {
  const options = assistantOptions(setup);
  const [detected, setDetected] = useState<string[]>();
  const detect = useAction();
  const latest = useRef(selected);
  latest.current = selected;
  return <div className="grid gap-2.5">
    <div className="flex flex-wrap items-center gap-2">
      <Button size="sm" variant="secondary" disabled={detect.busy} onClick={() => void detect.run(async () => {
        const result = await apiPost<{ installed?: DetectedAgent[] }>("/api/setup/detect-agents");
        const keys = detectedAssistantKeys(result.installed, options, setup?.agent_aliases);
        setDetected(keys);
        const current = latest.current; // the user may have changed boxes while detection ran
        if (keys.length) onChange([...current, ...keys.filter(key => !current.includes(key))]);
      })}><Search className="size-3.5" />{detect.busy ? "正在检测…" : "检测本机助手"}</Button>
      {detected && <span role="status" className="text-xs text-slate">{detected.length
        ? `检测到 ${detected.length} 个本机助手：${detected.map(key => options[key] || key).join("、")}，已自动勾选`
        : "未检测到本机命令行助手，可直接勾选常用助手"}</span>}
    </div>
    {detect.error && <Notice error>{detect.error}</Notice>}
    <div className="flex flex-wrap gap-x-4 gap-y-2">{Object.entries(options).map(([key, label]) => <span key={key} className="inline-flex items-center gap-1.5">
      <Checkbox label={label} checked={selected.includes(key)}
        onChange={checked => onChange(checked ? [...selected, key] : selected.filter(item => item !== key))} />
      {detected?.includes(key) && <Badge tone="sage" className="px-2 py-0.5">本机已安装</Badge>}
    </span>)}</div>
  </div>;
}

export function RoutingEditor({ rules, agents, labels, onChange, instructions = false }: {
  rules: Record<string, RoutingRule>; agents: string[]; labels: Record<string, string>;
  /** `undefined` removes a custom task category. */
  onChange: (id: string, rule?: RoutingRule) => void; instructions?: boolean;
}) {
  // randomUUID exists only in secure contexts; a LAN http:// address still needs unique ids.
  const newId = () => `custom_${globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`}`;
  return <div className="grid gap-3">
    {Object.entries(rules).map(([id, rule]) => <div key={id} className="grid gap-2 border-t border-input pt-3 first:border-t-0 first:pt-0">
      {id.startsWith("custom_") ? <div className="flex items-center gap-1.5">
        <Input aria-label="任务类别" placeholder="任务名称（必填）" value={rule.name} onChange={event => onChange(id, { ...rule, name: event.target.value })} />
        <Button size="icon" variant="ghost" aria-label="删除任务类别" onClick={() => onChange(id)}><Trash2 className="size-3.5" /></Button>
      </div> : <span className="text-sm font-medium">{rule.name}</span>}
      {agents.length ? <div className="flex flex-wrap gap-x-4 gap-y-2">{agents.map(name => <Checkbox key={name} label={labels[name] || name}
        checked={rule.agents.includes(name)}
        onChange={checked => onChange(id, { ...rule, agents: checked ? [...rule.agents, name] : rule.agents.filter(agent => agent !== name) })} />)}</div>
        : <p className="text-xs text-muted-foreground">先在上方勾选常用助手</p>}
      {instructions && <Textarea aria-label={`${rule.name || "自定义任务"}的分工说明`} rows={2} placeholder="填写这一类工作如何分工" value={rule.instruction}
        onChange={event => onChange(id, { ...rule, instruction: event.target.value })} />}
    </div>)}
    <Button className="justify-self-start" size="sm" variant="secondary"
      onClick={() => onChange(newId(), { name: "", agents: [], model: "", instruction: "" })}><Plus className="size-4" />添加任务类别</Button>
    {Object.values(rules).some(rule => !rule.name.trim()) && <p className="text-xs text-clay">请填写新任务类别的名称，或删除它后再保存。</p>}
  </div>;
}

export function SkillInstaller() {
  const [result, setResult] = useState<ReturnType<typeof skillInstallOutcome>>();
  const action = useAction();
  const install = (overwrite: boolean) => void action.run(async () => {
    setResult(skillInstallOutcome(await apiPost<InstallResult>("/api/setup/install-skill", overwrite ? { overwrite: true } : {})));
  });
  return <div className="grid gap-2">
    <div className="flex flex-wrap items-center gap-2">
      <Button size="sm" variant="secondary" className="h-auto whitespace-normal py-1.5 text-left" disabled={action.busy} onClick={() => install(false)}>
        <Wrench className="size-3.5" />{action.busy ? "正在安装…" : "一键安装工作台技能到本机助手"}
      </Button>
    </div>
    <p className="text-xs leading-relaxed text-muted-foreground">安装 workbench-ops 技能到本机助手的技能目录（依次使用已存在的 ~/.agents、~/.claude 或 ~/.codex 技能目录），本地助手即可直接操作卡片与日程。</p>
    {action.error && <Notice error>{action.error}</Notice>}
    {result && <div role="status" className="grid gap-1.5 rounded-node bg-secondary p-3 text-sm">
      <p className="flex flex-wrap items-center gap-2"><Badge tone={result.tone}>{result.tone === "sage" ? "已完成" : result.canOverwrite ? "待确认" : "未完成"}</Badge>{result.text}</p>
      {result.target && <p className="break-all text-xs text-muted-foreground">目标目录 · {result.target}</p>}
      {result.canOverwrite && <Button size="sm" className="justify-self-start" disabled={action.busy} onClick={() => install(true)}>覆盖升级技能</Button>}
    </div>}
  </div>;
}

export function CollectorInstaller({ setup, refresh }: { setup?: Setup; refresh: () => Promise<void> }) {
  const [outcome, setOutcome] = useState<ReturnType<typeof collectorInstallOutcome>>();
  const action = useAction();
  if (setup?.wechat_available) return <p className="flex items-center gap-1.5 text-sm text-slate"><CheckCircle2 className="size-4 text-primary" />微信采集工具已就绪</p>;
  return <div className="grid gap-2">
    <div className="flex flex-wrap items-center gap-2">
      <Badge tone="amber">未安装微信采集工具</Badge>
      <Button size="sm" variant="secondary" disabled={action.busy || !setup} onClick={() => void action.run(async () => {
        const result = collectorInstallOutcome(await apiPost<InstallResult>("/api/setup/install-wechat-collector"));
        setOutcome(result);
        if (result.ready) await refresh();
      })}>{action.busy ? "正在安装…" : "一键安装采集工具"}</Button>
    </div>
    {(action.error || outcome) && <Notice error={!!action.error || !!outcome?.failed}>{action.error || outcome?.text}</Notice>}
  </div>;
}

const endpoints = [["硅基流动", "https://api.siliconflow.cn/v1"], ["玻尔", "https://openapi.dp.tech/openapi/v1"],
  ["DeepSeek", "https://api.deepseek.com/v1"], ["OpenRouter", "https://openrouter.ai/api/v1"]] as const;

export function ModelConnection({ setup, refresh, onDraft }: {
  setup?: Setup; refresh: () => Promise<void>;
  /** Reports typed fields that differ from the saved connection, or `undefined` when nothing is pending. */
  onDraft?: (draft?: ModelDraft) => void;
}) {
  const [customApi, setCustomApi] = useState(setup?.settings.custom_api || "");
  const [model, setModel] = useState(setup?.settings.builtin_model || "");
  const [key, setKey] = useState("");
  const [saved, setSaved] = useState(false);
  const action = useAction();
  const toast = useToast();
  useEffect(() => { // setup may arrive after mount; fill only fields the user has not typed into
    if (setup?.settings.custom_api) setCustomApi(current => current || setup.settings.custom_api || "");
    if (setup?.settings.builtin_model) setModel(current => current || setup.settings.builtin_model || "");
  }, [setup?.settings.custom_api, setup?.settings.builtin_model]);
  const pending = model.trim() !== (setup?.settings.builtin_model || "") || customApi.trim() !== (setup?.settings.custom_api || "");
  useEffect(() => { onDraft?.(pending ? { customApi, model } : undefined); }, [pending, customApi, model]);
  return <section className="grid gap-3 rounded-node border border-[var(--border-hairline)] bg-secondary/70 p-4">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="grid gap-0.5">
        <h3 className="text-sm font-semibold text-foreground">内置工作台模型</h3>
        <p className="text-xs text-muted-foreground">驱动内置 AI 助手、每日简报与智能整理，支持任意 OpenAI 兼容接口</p>
      </div>
      <Badge tone={setup?.model_label ? "sage" : "neutral"}>{setup?.model_label || "未配置"}</Badge>
    </div>
    <Field label="接口地址 Base URL"><Input value={customApi} placeholder="https://api.siliconflow.cn/v1" onChange={event => setCustomApi(event.target.value)} /></Field>
    <div className="flex flex-wrap items-center gap-1.5">
      <span className="text-xs text-muted-foreground">常用接口示例：</span>
      {endpoints.map(([label, url]) => <Button key={label} size="sm" variant="secondary" onClick={() => setCustomApi(url)}>{label}</Button>)}
    </div>
    <Field label="模型名称"><Input value={model} placeholder="例如 deepseek-ai/DeepSeek-V3" onChange={event => setModel(event.target.value)} /></Field>
    <Field label="API 密钥"><Input type="password" autoComplete="off" value={key} placeholder="输入接口密钥，留空沿用已保存密钥" onChange={event => setKey(event.target.value)} /></Field>
    {action.error && <Notice error>{action.error}</Notice>}
    {saved && !action.error && <Notice>模型连接已保存</Notice>}
    <Button className="justify-self-start" disabled={action.busy || !customApi.trim() || !model.trim()} onClick={() => void action.run(async () => {
      setSaved(false);
      await apiPost("/api/setup/credential", { provider: "OpenAI 兼容", key, builtin_model: model.trim(), custom_api: customApi.trim() });
      setKey("");
      setSaved(true);
      toast("模型连接已保存");
      await refresh();
    })}>{action.busy ? "正在测试…" : "测试并保存模型"}</Button>
  </section>;
}
