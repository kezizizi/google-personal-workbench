import { useEffect, useRef, useState } from "react";
import { Layers3, Send, Sparkles } from "lucide-react";
import { apiGet, apiPost, resource } from "@/lib/api";
import type { Adapters, Agent, Graph, LocalSkill, Project, Session, Wave } from "@/lib/model";
import { Badge, Button, Checkbox, Input, Select, Switch, Textarea } from "./ui/controls";
import { Tooltip } from "./ui/overlays";
import { useToast } from "./ui/toast";
import { Notice, useAction } from "./shared";
import { DispatchSkillField } from "./DispatchSkillField";
import { AssistantQuota, hasAssistantStatus, useAssistantStatus } from "./AssistantAccounts";
import { cancelDispatchGeneration, clearDispatchDraft, generateDispatchDraft, getDispatchDraft, updateDispatchDraft, useDispatchDraft, type DispatchDraft } from "@/lib/dispatchDrafts";

const availability: Record<string, string> = { available: "可用", not_installed: "未安装", unsupported: "未接入", unavailable: "不可用", unknown: "无法确认" };
type GeneratedDispatch = { prompt: string; matched_skills: string[]; model_used?: string; notice?: string; assignments?: Record<string, string> };
type OrcaOptions = { worktrees: { selector: string; name: string; path: string; branch: string }[]; agents: string[] };
type OrcaLaunch = { outcome: { kind: string; handle: string }; receipt: { detail?: string } };

const orcaPath = (path: string) => {
  const normalized = path.trim().replaceAll("\\", "/").replace(/\/+$/, "");
  return /^(?:[a-z]:|\/\/)/i.test(normalized) ? normalized.toLowerCase() : normalized;
};

export function Dispatch({ card, graph, selected, agents, beforeDispatch, openTerminal, reload, initialAdapters, modelConfigured, localSkills = [] }: {
  card: Project; graph: Graph; selected: string[]; agents: Agent[]; initialAdapters?: Adapters;
  modelConfigured?: boolean; localSkills?: LocalSkill[];
  beforeDispatch: () => Promise<void>; openTerminal: (session: Session) => void; reload: () => Promise<void>;
}) {
  const draft = useDispatchDraft(card.id);
  const { recipients, options, channel, objective, prompt, promptScope, promptMeta, manualSkills,
    planPreference, onlinePreference, assignments, lead, isolate, controller } = draft;
  const update = (fields: Partial<DispatchDraft>) => updateDispatchDraft(card.id, fields);
  const [adapters, setAdapters] = useState(initialAdapters);
  const [adapterError, setAdapterError] = useState("");
  const [notice, setNotice] = useState("");
  const [orcaOptions, setOrcaOptions] = useState<OrcaOptions>();
  const [orcaError, setOrcaError] = useState("");
  const recipientPicker = useRef<HTMLDetailsElement>(null);
  const toast = useToast();
  const action = useAction<"session" | "send">();
  const busy = action.busy || !!controller;
  const orca = channel === "orca";

  useEffect(() => {
    apiGet<Adapters>("/api/dispatch/adapters").then(setAdapters).catch(error => setAdapterError(error.message));
  }, []);
  useEffect(() => {
    if (!orca) return;
    let current = true;
    setOrcaOptions(undefined);
    setOrcaError("");
    void apiGet<OrcaOptions>("/api/dispatch/orca/options")
      .then(result => { if (current) setOrcaOptions(result); })
      .catch(error => { if (current) setOrcaError(error.message); });
    return () => { current = false; };
  }, [orca]);
  const cardDirectory = card.workspace_dir?.trim() || "";
  const cardWorkspace = orcaOptions?.worktrees.find(row => orcaPath(row.path) === orcaPath(cardDirectory));
  const orcaWorkspace = orcaOptions?.worktrees.find(row => row.selector === draft.orcaWorktree) ?? cardWorkspace;
  const orcaDirectory = orcaWorkspace?.path || cardDirectory;
  const available = (name: string, structured = false) => {
    const agent = adapters?.local_cli?.agents?.[name];
    return (structured ? agent?.structured_chat_state : agent?.state) || "unknown";
  };
  const targets = recipients.flatMap(name => agents.find(item => item.name === name) ?? []);
  const coordinating = channel === "local_cli" && targets.length > 1;
  const plan = planPreference && !coordinating;
  const online = onlinePreference ?? Boolean(modelConfigured);
  const leadAgent = targets.some(agent => agent.name === lead) ? lead : recipients[0];
  const modelTargets = orca ? targets.filter(target => target.name === leadAgent) : targets;
  const { statuses, loading: statusLoading } = useAssistantStatus(
    channel === "direct_chat" ? [] : modelTargets.map(target => target.name), orca ? "orca" : undefined);
  const scope = selected.map(id => graph.nodes.find(node => node.id === id)?.text).filter(Boolean);
  const scopeKey = JSON.stringify([recipients, channel, plan, online, objective, selected, leadAgent, manualSkills, options, isolate,
    orca ? orcaDirectory : card.workspace_dir, card.attachments, card.name, card.goal, card.background, card.status, card.completed, card.blockers,
    graph.nodes.filter(node => !selected.length || selected.includes(node.id)),
    graph.edges.filter(edge => !selected.length || (selected.includes(edge.from) && selected.includes(edge.to)))]);
  const args = () => ({ project_id: card.id, project_name: card.name, category: card.category,
    workspace_dir: (orca ? orcaDirectory : card.workspace_dir) || "", agents: recipients, lead_agent: leadAgent,
    channel, objective: objective.trim(), selected_node_ids: selected, plan_mode: plan });
  const choose = (name: string, choice: { model?: string; effort?: string }) =>
    update({ options: { ...options, [name]: { ...options[name], ...choice } } });
  const canChooseModel = (target: Agent) => orca || (target.structured_chat
    ? target.structured_model_supported === true
    : target.pty_model_supported !== false);
  const modelOptions = (target: Agent) => {
    // An assistant that reports its own capability list is the authority for it.
    // Until that list arrives (or when the provider reports nothing) the choice
    // cannot be judged, so it is neither marked unavailable nor blocked.
    const provider = hasAssistantStatus(target.name) && !(orca && target.name === "DeepSeek");
    const checked = provider && statuses[target.name]?.models_known === true;
    const judged = provider ? checked : true;
    const model = options[target.name]?.model ?? (provider ? "" : target.default_model ?? "");
    const effort = orca && !model ? "" : options[target.name]?.effort ?? (provider || orca ? "" : target.default_effort ?? "");
    const models = provider ? Object.keys(statuses[target.name]?.models || {}) : target.models || [];
    const efforts = orca && (!model || target.name === "Antigravity") ? [] : provider
      ? statuses[target.name]?.models?.[model] || []
      : target.model_efforts?.[model] ?? target.efforts ?? [];
    const badModel = !!model && (!canChooseModel(target) || (judged && !models.includes(model)));
    const badEffort = !!effort && judged && !efforts.includes(effort);
    return { model, effort, efforts, models, badModel, badEffort };
  };
  const launchOptions = (target: Agent) => {
    const { model, effort } = modelOptions(target);
    return {
      ...(model && canChooseModel(target) ? { model } : {}),
      ...(effort ? { effort } : {}),
    };
  };
  const selectSkill = (field: "objective" | "prompt", text: string, name: string) =>
    update({ [field]: text, manualSkills: [...new Set([...manualSkills, name])] });

  function validate() {
    if (!recipients.length || targets.length !== recipients.length) {
      if (recipientPicker.current) {
        recipientPicker.current.open = true;
        recipientPicker.current.querySelector<HTMLElement>('[role="checkbox"]')?.focus();
      }
      setNotice(agents.length ? "请先选择已启用的执行助手。" : "请先在设置的「AI 与分工」中启用助手。");
      return false;
    }
    if (scope.length !== selected.length) {
      setNotice("选中的步骤已变化，请回到行动图重新选择。");
      return false;
    }
    if (orca && (!orcaDirectory || !orcaOptions?.agents.includes(leadAgent))) {
      setNotice("请设置执行目录或选择 Orca 工作区，并选择 Orca 已安装的首发助手。");
      return false;
    }
    return true;
  }

  function generate() {
    if (!validate()) return;
    setNotice("");
    return generateDispatchDraft(card.id, async signal => {
      await beforeDispatch();
      signal.throwIfAborted();
      const result = await apiPost<GeneratedDispatch>("/api/llm/generate-prompt",
        { ...args(), online, selected_skills: manualSkills }, signal);
      return {
        prompt: result.prompt, generatedPrompt: result.prompt, promptScope: scopeKey,
        matchedSkills: result.matched_skills, assignments: result.assignments || {},
        promptMeta: result.model_used || "本地模板", notice: result.notice || "",
      };
    });
  }

  function send(session: boolean) {
    if (!prompt.trim()) return generate();
    if (draft.error) updateDispatchDraft(card.id, { error: undefined });
    setNotice("");
    if (!validate()) return;
    if (session || orca) {
      const invalidOptions = modelTargets.find(target => {
        const { badModel, badEffort } = modelOptions(target);
        return badModel || badEffort;
      });
      if (invalidOptions) {
        setNotice(`${invalidOptions.name} 的模型或推理强度已不可用，请重新选择。`);
        return;
      }
    }
    if (session) {
      if (!card.workspace_dir?.trim()) {
        setNotice("请先为卡片设置工作区目录。");
        return;
      }
      const unavailable = targets.find(target => available(target.name, !!target.structured_chat) !== "available");
      if (unavailable || targets.some(target => !target.structured_chat && (coordinating || !target.pty_command?.length))) {
        setNotice(unavailable ? `${unavailable.name} 当前${availability[available(unavailable.name, !!unavailable.structured_chat)] || "不可用"}，请选择可用的助手。`
          : coordinating ? "请选择支持卡内编排的助手。" : "此助手暂不支持卡内会话，可用「复制任务包」。");
        return;
      }
    }
    return action.run(async () => {
      await beforeDispatch();
      const finalPrompt = prompt;
      if (session) {
        const request = { project_id: card.id, workspace_dir: card.workspace_dir, agent: leadAgent,
          node_ids: selected, prompt: finalPrompt };
        let result: Session;
        if (coordinating) {
          const tasks = targets.map(target => ({ agent: target.name,
            ...launchOptions(target),
            task: assignments[target.name]?.trim() || "按当前选定范围完成你的分工，并汇报产出。" }));
          const coordinated = { ...request, mode: "headless", conversation: true, isolate_worktree: isolate,
            plan_mode: planPreference, assignments: tasks };
          result = await apiPost<Session>("/api/sessions", { ...coordinated, request_id: dispatchRequest(coordinated).key });
        } else {
          const target = targets[0];
          const conversation = Boolean(target.structured_chat);
          result = await apiPost<Session>("/api/sessions", {
            ...request, mode: conversation ? "headless" : "pty", conversation, plan_mode: plan,
            ...launchOptions(target),
          });
        }
        if (result.state !== "failed") {
          clearDispatchDraft(card.id);
          toast("已发给助手");
        }
        openTerminal(result);
        await reload();
        return;
      }
      const payload = { ...args(), prompt: finalPrompt, selected_node_texts: scope,
        selected_skills: [...new Set([...manualSkills, ...draft.matchedSkills])], generated_prompt: draft.generatedPrompt || "" };
      if (orca) {
        const launch = { ...payload, ...launchOptions(modelTargets[0]), orca_worktree: orcaWorkspace?.selector || "",
          orca_focus: draft.orcaFocus ?? false };
        const request = dispatchRequest(launch);
        const result = await apiPost<{ agent: string; orca_launch: OrcaLaunch }>("/api/dispatch/send",
          { ...launch, client_key: request.key });
        const { outcome, receipt } = result.orca_launch;
        const kind = ({ structured: "聊天", terminal: "终端" } as Record<string, string>)[outcome.kind] || outcome.kind;
        clearDispatchDraft(card.id);
        setNotice(`Orca 已启动 ${result.agent} · ${kind} · ${outcome.handle}${receipt.detail ? ` · ${receipt.detail}` : ""}`);
        toast("已发送到 Orca");
        await reload();
        return;
      }
      const request = dispatchRequest(payload);
      if (!request.recorded) {
        const result = await apiPost<{ ok: boolean; error?: string }>("/api/dispatch/send",
          { ...payload, client_key: request.key });
        if (!result.ok) throw new Error(result.error || "派单未完成");
        update({ dispatchRequest: { ...request, recorded: true } });
      }
      try {
        await navigator.clipboard.writeText(finalPrompt);
      } catch {
        setNotice("任务包已保存到派单历史。剪贴板写入失败，可再点一次重试。");
        await reload();
        return;
      }
      clearDispatchDraft(card.id);
      setNotice("任务包已保存到派单历史并复制到剪贴板。");
      toast("任务包已保存并复制");
      await reload();
    }, session ? "session" : "send");
  }

  function dispatchRequest(payload: object): NonNullable<DispatchDraft["dispatchRequest"]> {
    const fingerprint = JSON.stringify(payload);
    const previous = getDispatchDraft(card.id).dispatchRequest;
    if (previous?.fingerprint === fingerprint) return previous;
    const request = { fingerprint, key: crypto.randomUUID().replaceAll("-", "") };
    update({ dispatchRequest: request });
    return request;
  }
  return <section id="dispatch-panel" className="grid scroll-m-3 gap-3 rounded-panel bg-secondary p-4" aria-label="派单工作区">
    <div className="flex flex-wrap items-center gap-2">
      <Badge tone="sage">{selected.length ? `已选 ${selected.length} 步${scope.length === 1 ? ` · ${scope[0]}` : ""}` : "整卡派单"}</Badge>
      <details className="relative" ref={recipientPicker}>
        <summary className="cursor-pointer rounded-input bg-card px-3 py-2 text-sm">
          {recipients.length ? `已选 ${recipients.length} 位助手` : "选择执行助手"}
        </summary>
        <div className="absolute z-10 mt-1 grid min-w-48 gap-2 rounded-node border border-input bg-card p-3 shadow-md">
          {agents.map(item => <Checkbox key={item.id} checked={recipients.includes(item.name)}
            disabled={busy} label={orca ? item.name : `${item.name} · ${availability[available(item.name, !!item.structured_chat)] || "无法确认"}`}
            onChange={checked => update({ recipients: checked ? [...recipients, item.name] : recipients.filter(name => name !== item.name) })} />)}
        </div>
      </details>
      <Select aria-label="派单通道" value={channel} disabled={busy} onChange={event => update({ channel: event.target.value as DispatchDraft["channel"] })}>
        <option value="local_cli">卡内会话</option><option value="direct_chat">复制任务包</option><option value="orca">发送到 Orca</option>
      </Select>
      <Tooltip label={coordinating ? "开启后编排助手先给出每项的执行计划，你确认后再启动执行助手" : "开启后助手先输出执行计划，待你确认后再改代码或文件"}>
        <span className="text-xs text-slate"><Switch checked={planPreference} disabled={action.busy} onCheckedChange={checked => update({ planPreference: checked })} label="先出方案" /></span>
      </Tooltip>
      <Tooltip label="开启后调用已配置的大模型润色派单指令，关闭则使用本地模板">
        <span className="text-xs text-slate"><Switch checked={online} disabled={action.busy} onCheckedChange={checked => update({ onlinePreference: checked })} label="使用内置助手生成" /></span>
      </Tooltip>
    </div>
    {orca && <div className="flex flex-wrap items-center gap-2">
      <Select aria-label="Orca 工作区" value={orcaWorkspace?.selector || ""} disabled={busy || !orcaOptions}
        onChange={event => update({ orcaWorktree: event.target.value })}>
        {(!cardWorkspace || !orcaOptions) && <option value="" disabled={!orcaOptions || !cardDirectory}>
          {!orcaOptions ? "读取 Orca 工作区" : cardDirectory ? `发送时注册 · ${cardDirectory}` : "选择 Orca 工作区"}
        </option>}
        {orcaOptions?.worktrees.map(row => <option key={row.selector} value={row.selector}>
          {row.name} · {row.branch || row.path}
        </option>)}
      </Select>
      <Select aria-label="Orca 首发助手" value={leadAgent || ""} disabled={busy || !orcaOptions}
        onChange={event => {
          const name = event.target.value;
          update({ lead: name, recipients: [...new Set([...recipients, name])] });
        }}>
        <option value="" disabled>选择 Orca 首发助手</option>
        {agents.filter(item => item.name === leadAgent || orcaOptions?.agents.includes(item.name))
          .map(item => <option key={item.id} value={item.name} disabled={!orcaOptions?.agents.includes(item.name)}>
            {item.name}{orcaOptions && !orcaOptions.agents.includes(item.name) ? "（Orca 不可用）" : ""}
          </option>)}
      </Select>
      <Checkbox label="发送后聚焦到 Orca" checked={draft.orcaFocus ?? false} disabled={busy}
        onChange={checked => update({ orcaFocus: checked })} />
    </div>}
    {orca && orcaError && <Notice error>{orcaError}</Notice>}
    {channel !== "direct_chat" && modelTargets.length > 0 && <ul className="grid gap-1.5 text-sm">
      {modelTargets.map(target => {
        const { model, effort, efforts, models, badModel, badEffort } = modelOptions(target);
        return <li key={target.id} className="grid gap-1">
        <div className="flex flex-wrap items-center gap-2">
        <span className="min-w-20 font-medium">{target.name}</span>
        {((canChooseModel(target) && !!models.length) || !!model) &&
          <Select aria-label={`${target.name} 模型`} value={model}
            disabled={busy} onChange={event => choose(target.name, { model: event.target.value, ...(orca ? { effort: "" } : {}) })}>
            <option value="">使用助手默认模型</option>
            {badModel && <option value={model} disabled>{model}（不可用）</option>}
            {canChooseModel(target) && models.map(item => <option key={item} value={item}>{item}</option>)}
          </Select>}
        {(!!efforts.length || !!effort) &&
          <Select aria-label={`${target.name} 推理强度`} value={effort}
            disabled={busy} onChange={event => choose(target.name, { effort: event.target.value })}>
            <option value="">默认强度</option>
            {badEffort && <option value={effort} disabled>{effort}（不可用）</option>}
            {efforts.map(item => <option key={item} value={item}>{item}</option>)}
          </Select>}
        {hasAssistantStatus(target.name) && !statuses[target.name]?.models_known && !model &&
          <span className="text-xs text-muted-foreground">模型选项待核实 · 使用助手当前配置</span>}
        </div>
        {hasAssistantStatus(target.name) && <AssistantQuota status={statuses[target.name]} pending={statusLoading} />}
      </li>;})}
    </ul>}
    {coordinating && <div className="grid gap-3 border-t border-input pt-3">
      <label className="grid gap-1 text-sm">编排助手
        <Select aria-label="编排助手" value={leadAgent} disabled={action.busy} onChange={event => update({ lead: event.target.value })}>
          {targets.map(target => <option key={target.id}>{target.name}</option>)}
        </Select>
      </label>
      <p className="text-xs text-muted-foreground">编排助手为每项任务写执行指令、按序启动并汇总结果，也可以有自己的执行会话；开启「先出方案」时它会先给出计划，你确认后再启动。</p>
      {targets.map(target => <label className="grid gap-1 text-sm" key={target.id}>{target.name} 的任务
        <Input maxLength={8000} disabled={busy} placeholder="留空时按当前范围执行" value={assignments[target.name] || ""}
          onChange={event => update({ assignments: { ...assignments, [target.name]: event.target.value } })} />
      </label>)}
      <Switch checked={isolate} onCheckedChange={checked => update({ isolate: checked })} disabled={action.busy} label="各执行任务使用独立 Git 工作树" />
      <p className="text-xs text-muted-foreground">{isolate ? "每个执行任务在自己的 Git 工作树里，产物需合并后才能看到。" : "普通目录共用同一目录，多个任务可能同时写入。"}</p>
      {targets.some(target => !target.structured_chat) && <Notice>
        {targets.filter(target => !target.structured_chat).map(target => target.name).join("、")} 暂不支持卡内编排。
      </Notice>}
    </div>}
    {adapterError && <Notice error>{adapterError}</Notice>}
    <div className="flex flex-wrap gap-2">
      <DispatchSkillField label="补充交付要求" placeholder="补充本步交付要求" skills={localSkills}
        value={objective} disabled={action.busy} onChange={objective => update({ objective })}
        onSkill={(value, name) => selectSkill("objective", value, name)} />
      <Button variant="ghost" disabled={busy} onClick={() => void generate()}><Sparkles className="size-4" />
        {controller ? "生成中…" : prompt ? "重新生成" : "生成指令"}
      </Button>
      {controller && <Button variant="secondary" onClick={() => cancelDispatchGeneration(card.id)}>取消生成</Button>}
      <Button disabled={busy || (orca && (!orcaDirectory || !orcaOptions?.agents.includes(leadAgent)))} onClick={() => void send(channel === "local_cli")}>
        {channel !== "direct_chat" && <Send className="size-4" />}
        {channel === "local_cli" ? (action.operation === "session" ? "发送中…" : "发给助手")
          : orca ? (action.operation === "send" ? "发送中…" : "发送到 Orca")
          : action.operation === "send" ? "准备中…" : "准备并复制任务包"}
      </Button>
    </div>
    {(prompt || promptScope) && <>
      <DispatchSkillField label="派单提示词" multiline skills={localSkills} value={prompt} disabled={busy}
        onChange={prompt => update({ prompt })} onSkill={(value, name) => selectSkill("prompt", value, name)} />
      <p className="text-xs text-slate">{promptMeta ? `${promptMeta} · ` : ""}
        {channel === "local_cli" ? "确认或修改指令后，点击「发给助手」。"
          : orca ? "确认或修改指令后，点击「发送到 Orca」。" : "确认或修改指令后，点击「准备并复制任务包」。"}
      </p>
    </>}
    {!!manualSkills.length && <div className="flex flex-wrap gap-1" aria-label="已手选 Skills">
      {manualSkills.map(name => <Button key={name} size="sm" variant="secondary" aria-label={`取消关联 ${name}`} disabled={busy}
        onClick={() => update({ manualSkills: manualSkills.filter(skill => skill !== name),
          matchedSkills: draft.matchedSkills.filter(skill => skill !== name) })}>{name} ×</Button>)}
    </div>}
    {prompt && promptScope !== scopeKey && <Notice>派单条件已变更，可重新生成。</Notice>}
    {draft.notice && <Notice>{draft.notice}</Notice>}
    {(action.error || draft.error || notice) && <Notice error={!!(action.error || draft.error)}>{action.error || draft.error || notice}</Notice>}
  </section>;
}

const waveStates: Record<string, string> = { running: "运行中", reviewing: "审核中", awaiting_user: "待人工确认", awaiting_retry: "可重试", done: "已完成", cancelled: "已取消", interrupted: "已中断" };

export function WavePanel({ card, agents, waves, sessions, setTerminal, reload, beforeDispatch, selected }: {
  card: Project; agents: Agent[]; waves: Wave[]; sessions: Session[];
  setTerminal: (session: Session) => void; reload: () => Promise<void>;
  beforeDispatch: () => Promise<void>; selected: string[];
}) {
  const [expanded, setExpanded] = useState(false);
  const [steward, setSteward] = useState("");
  const [worker, setWorker] = useState("");
  const [stages, setStages] = useState("");
  const [automatic, setAutomatic] = useState(false);
  const action = useAction();
  const cliAgents = agents.filter(agent => agent.pty_command?.length);
  const waveAction = (wave: Wave, step: string) => action.run(async () => {
    await apiPost(resource("waves", wave.wave_id) + "/" + step);
    await reload();
  });
  return <section className="grid gap-3 rounded-node bg-secondary p-4">
    <header className="flex items-center justify-between gap-2">
      <h3 className="flex items-center gap-2 font-semibold"><Layers3 className="size-4" />阶段编排与审核</h3>
      <Button size="sm" variant="secondary" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>{expanded ? "收起" : "新建阶段编排"}</Button>
    </header>
    {action.error && <Notice error>{action.error}</Notice>}
    {!waves.length && !expanded && <p className="text-sm text-muted-foreground">暂无阶段编排。</p>}
    {expanded && <form className="grid gap-2" onSubmit={event => {
      event.preventDefault();
      void action.run(async () => {
        await beforeDispatch();
        await apiPost("/api/waves", { project_id: card.id, steward_agent: steward, auto_continue: automatic,
          stages: stages.split("\n").map(line => line.trim()).filter(Boolean).map(line => line.split("；").map(title => title.trim()).filter(Boolean)
            .map(title => ({ title, agent: worker, node_ids: selected }))).filter(stage => stage.length) });
        setExpanded(false);
        setStages("");
        await reload();
      });
    }}>
      <div className="flex flex-wrap gap-2">
        <Select aria-label="审核助手" value={steward} onChange={event => setSteward(event.target.value)} required><option value="">选择审核助手</option>{cliAgents.map(agent => <option key={agent.id}>{agent.name}</option>)}</Select>
        <Select aria-label="执行助手" value={worker} onChange={event => setWorker(event.target.value)} required><option value="">选择执行助手</option>{cliAgents.map(agent => <option key={agent.id}>{agent.name}</option>)}</Select>
        <Switch checked={automatic} label="审核通过后自动推进" onCheckedChange={setAutomatic} />
      </div>
      <Textarea aria-label="阶段任务" placeholder="每行一个阶段，同阶段任务用中文分号隔开" rows={3} value={stages} onChange={event => setStages(event.target.value)} required />
      <Button size="sm" type="submit" className="justify-self-start" disabled={action.busy || !steward || !worker || !stages.trim()}>启动阶段</Button>
    </form>}
    {waves.map(wave => <article key={wave.wave_id} className="grid gap-2 rounded-node bg-card p-3">
      <div className="flex flex-wrap gap-2"><Badge tone="sage">{waveStates[wave.state] || wave.state}</Badge><Badge>审核 · {wave.steward_agent}</Badge><Badge>第 {wave.current_stage + 1} 阶段 · 共 {wave.stages.length} 阶段</Badge></div>
      {wave.stages.map((stage, index) => <div key={index} className="grid gap-1 text-sm">
        <p>第 {index + 1} 阶段 · {stage.tasks.map(task => task.title).join("、")}</p>
        {stage.steward_result?.last_summary && <p className="whitespace-pre-wrap text-slate">{stage.steward_result.last_summary}</p>}
        <div className="flex flex-wrap gap-1">{[...stage.worker_session_ids, stage.steward_session_id].map(id => {
          if (!id) return null;
          const session = sessions.find(row => row.session_id === id);
          return session && <Button key={id} size="sm" variant="ghost" onClick={() => setTerminal(session)}>{session.agent} · {id === stage.steward_session_id ? "审核" : "执行"}</Button>;
        })}</div>
      </div>)}
      {wave.error && <Notice error>{wave.error}</Notice>}
      <div className="flex flex-wrap gap-2">
        {wave.state === "awaiting_user" && <Button size="sm" disabled={action.busy} onClick={() => void waveAction(wave, "advance")}>确认推进</Button>}
        {["awaiting_retry", "interrupted"].includes(wave.state) && <Button size="sm" disabled={action.busy} onClick={() => void waveAction(wave, "retry")}>重试当前阶段</Button>}
        {wave.state !== "done" && <Button size="sm" variant="ghost" disabled={action.busy} onClick={() => void waveAction(wave, "cancel")}>{wave.state === "cancelled" ? "重试中断" : "终止编排"}</Button>}
      </div>
    </article>)}
  </section>;
}
