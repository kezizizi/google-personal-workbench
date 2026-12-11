import type { OrcaOptions } from "@/lib/apiTypes";
import { useEffect, useRef, useState } from "react";
import { Send, Sparkles } from "lucide-react";
import { api } from "@/lib/api";
import type { Adapters, Agent, Graph, LocalSkill, Project } from "@/lib/model";
import { Badge, Button, Checkbox, Input, Select, Switch, Textarea, Tooltip, useToast } from "@/components/ui";
import { requestNoticePermission } from "@/lib/runNotice";
import { Notice, useAction } from "./shared";
import { DispatchSkillField } from "./DispatchSkillField";
import { AssistantQuota, hasAssistantStatus, useAssistantStatus } from "./AssistantAccounts";
import { cancelDispatchGeneration, clearDispatchDraft, generateDispatchDraft, getDispatchDraft, syncBriefFieldsInPrompt, updateDispatchDraft, useDispatchDraft, type DispatchDraft } from "@/lib/dispatchDrafts";
import { pickDefaultAgents } from "@/lib/setup";

const availability: Record<string, string> = { available: "可用", not_installed: "未安装", unsupported: "未接入", unavailable: "不可用", unknown: "无法确认" };

/** 内置执行器（ADR 0022）能运行的助手；其余助手只能经 Orca 派单。 */
const builtinAgents = ["Claude", "Codex", "Antigravity", "DeepSeek"];

const orcaPath = (path: string) => {
  const normalized = path.trim().replaceAll("\\", "/").replace(/\/+$/, "");
  return /^(?:[a-z]:|\/\/)/i.test(normalized) ? normalized.toLowerCase() : normalized;
};

export function Dispatch({ card, categoryName = "", graph, selected, agents, beforeDispatch, openRun, reload, initialAdapters, modelConfigured, localSkills = [] }: {
  card: Project; categoryName?: string; graph: Graph; selected: string[]; agents: Agent[]; initialAdapters?: Adapters;
  modelConfigured?: boolean; localSkills?: LocalSkill[];
  beforeDispatch: () => Promise<void>; openRun: (runId: string) => void;
  reload: () => Promise<void>;
}) {
  const draft = useDispatchDraft(card.id);
  const { recipients, recipientsTouched, options, channel, objective, prompt, promptScope, promptMeta, manualSkills,
    planPreference, onlinePreference, lead, isolate = false, controller } = draft;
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
    api.dispatchAdapters().then(setAdapters).catch(error => setAdapterError(error.message));
  }, []);
  useEffect(() => {
    if (recipientsTouched || recipients.length > 0 || !agents.length) return;
    let current = true;
    void api.dispatchPreferences()
      .then(result => {
        if (!current) return;
        const latest = getDispatchDraft(card.id);
        if (latest.recipientsTouched || latest.recipients.length > 0) return;
        const matched = pickDefaultAgents(result.preferences, {
          categoryName: categoryName || card.category || "",
          availableAgents: agents.map(item => item.name),
        });
        if (matched.length) updateDispatchDraft(card.id, { recipients: matched });
      })
      .catch(() => undefined);
    return () => { current = false; };
  }, [card.id, card.category, categoryName, agents, recipients.length, recipientsTouched]);
  useEffect(() => {
    if (!orca) return;
    let current = true;
    setOrcaOptions(undefined);
    setOrcaError("");
    void api.orcaOptions()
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
  const multi = !orca && targets.length > 1;  // 多助手派单：必须有主导助手，主导经工作台工具启动其余成员的分工
  const online = onlinePreference ?? Boolean(modelConfigured);
  const leadAgent = targets.some(agent => agent.name === lead) ? lead : recipients[0];
  const modelTargets = orca || multi ? targets.filter(target => target.name === leadAgent) : targets;
  const leadMissing = multi && !targets.some(target => target.name === leadAgent);
  const unsupported = orca ? undefined : targets.find(target => !builtinAgents.includes(target.name));
  const { statuses, loading: statusLoading } = useAssistantStatus(
    modelTargets.map(target => target.name), orca ? "orca" : undefined);
  const scope = selected.map(id => graph.nodes.find(node => node.id === id)?.text).filter(Boolean);
  const scopeKey = JSON.stringify([recipients, channel, planPreference, online, objective, selected, leadAgent, manualSkills, options,
    orca ? orcaDirectory : card.workspace_dir, card.attachments, card.name, card.goal, card.completion_criteria, card.next_schedule?.due_at || card.next_schedule?.start_at, card.background, card.status, card.completed, card.blockers,
    graph.nodes.filter(node => !selected.length || selected.includes(node.id)),
    graph.edges.filter(edge => !selected.length || (selected.includes(edge.from) && selected.includes(edge.to)))]);
  const args = () => ({ project_id: card.id, project_name: card.name, category: card.category,
    workspace_dir: (orca ? orcaDirectory : card.workspace_dir) || "", agents: recipients, lead_agent: leadAgent,
    channel, objective: objective.trim(), selected_node_ids: selected, plan_mode: planPreference });
  const choose = (name: string, choice: { model?: string; effort?: string }) =>
    update({ options: { ...options, [name]: { ...options[name], ...choice } } });
  const canChooseModel = (target: Agent) => orca || target.structured_model_supported === true;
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
      setNotice(agents.length ? "请先选择已启用的执行助手。" : "请先在设置的「助手」中启用助手。");
      return false;
    }
    if (scope.length !== selected.length) {
      setNotice("选中的步骤已变化，请回到行动图重新选择。");
      return false;
    }
    if (leadMissing) {
      setNotice("多助手派单必须指定一位主导助手。");
      return false;
    }
    if (orca && (!orcaDirectory || !orcaOptions?.agents.includes(leadAgent))) {
      setNotice("请设置执行目录或选择 Orca 工作区，并选择 Orca 已安装的首发助手。");
      return false;
    }
    return true;
  }

  const draftGoal = draft.goal ?? card.goal ?? "";
  const draftCriteria = draft.completionCriteria ?? card.completion_criteria ?? "";
  const missingBriefFields = [
    ...(!draftGoal.trim() ? ["目标"] : []),
    ...(!draftCriteria.trim() ? ["完成标准"] : []),
  ];

  function generate() {
    if (!validate()) return;
    setNotice("");
    return generateDispatchDraft(card.id, async signal => {
      await beforeDispatch();
      signal.throwIfAborted();
      const result = await api.generateDispatch({ ...args(), online, selected_skills: manualSkills }, signal);
      signal.throwIfAborted();
      const briefGoal = typeof result.brief?.goal === "string" ? result.brief.goal : (card.goal ?? "");
      const briefCriteria = typeof result.brief?.completion_criteria === "string"
        ? result.brief.completion_criteria : (card.completion_criteria ?? "");
      return {
        prompt: result.prompt, generatedPrompt: result.prompt, goal: briefGoal, completionCriteria: briefCriteria,
        promptScope: scopeKey,
        evidence: { brief: result.brief, validation: result.validation, generated_prompt: result.prompt },
        matchedSkills: result.matched_skills,
        promptMeta: result.model_used || "本地模板", notice: result.notice || "",
      };
    });
  }

  function send() {
    const local = !orca;
    if (missingBriefFields.length) {
      setNotice(`请先填写${missingBriefFields.join("和")}。`);
      return;
    }
    if (!prompt.trim() || !draft.evidence || promptScope !== scopeKey) return generate();
    if (draft.error) updateDispatchDraft(card.id, { error: undefined });
    setNotice("");
    if (!validate()) return;
    const invalidOptions = modelTargets.find(target => {
      const { badModel, badEffort } = modelOptions(target);
      return badModel || badEffort;
    });
    if (invalidOptions) {
      setNotice(`${invalidOptions.name} 的模型或推理强度已不可用，请重新选择。`);
      return;
    }
    if (local) {
      if (!card.workspace_dir?.trim()) {
        setNotice("请先为卡片设置工作区目录。");
        return;
      }
      if (unsupported) {
        setNotice(`${unsupported.name} 暂不支持内置执行器，请改选其他助手，或发送到 Orca。`);
        return;
      }
    }
    return action.run(async () => {
      await beforeDispatch();
      const trimmedGoal = draftGoal.trim();
      const trimmedCriteria = draftCriteria.trim();
      if (trimmedGoal !== (card.goal ?? "").trim() || trimmedCriteria !== (card.completion_criteria ?? "").trim()) {
        await api.saveProject({ action: "update", id: card.id, goal: trimmedGoal, completion_criteria: trimmedCriteria });
      }
      const finalPrompt = syncBriefFieldsInPrompt(prompt, trimmedGoal, trimmedCriteria);
      const evidence = draft.evidence;
      const selected_skills = [...new Set([...manualSkills, ...draft.matchedSkills])];
      if (local) {
        // 发给内置执行器的就是简报渲染好的发出稿；授权说明已在简报里，执行器只在启动时换入令牌。
        // 多助手派单带全部成员与主导：启动的是主导，其余成员由主导按需启动分工。
        requestNoticePermission();
        const { model, effort } = launchOptions(targets.find(target => target.name === leadAgent) ?? targets[0]) as { model?: string; effort?: string };
        const { run } = await api.startRun({ agent: leadAgent, card_id: card.id, workspace_dir: card.workspace_dir || "",
          prompt: finalPrompt, step_ids: selected, plan_mode: planPreference, model, effort, ...(isolate ? { isolate: true } : {}),
          generated_prompt: draft.generatedPrompt || "", recommended_agents: (evidence?.brief?.recommended_agents as string[] | undefined) || [],
          preference_ids: (evidence?.brief?.preference_ids as string[] | undefined) || [],
          ...(multi ? { agents: targets.map(target => target.name), lead_agent: leadAgent } : {}) });
        clearDispatchDraft(card.id);
        toast("已交给内置执行器");
        await reload();
        openRun(run.id);
        return;
      }
      const payload = { ...args(), prompt: finalPrompt, selected_node_texts: scope,
        ...evidence, selected_skills, generated_prompt: draft.generatedPrompt || "" };
      const launch = { ...payload, ...launchOptions(modelTargets[0]), orca_worktree: orcaWorkspace?.selector || "",
        orca_focus: draft.orcaFocus ?? false };
      const request = dispatchRequest(launch);
      const result = await api.sendOrcaDispatch({ ...launch, client_key: request.key });
      const { outcome, receipt } = result.orca_launch;
      const kind = ({ structured: "聊天", terminal: "终端" } as Record<string, string>)[outcome.kind] || outcome.kind;
      clearDispatchDraft(card.id);
      setNotice(`Orca 已启动 ${result.agent} · ${kind} · ${outcome.handle}${receipt.detail ? ` · ${receipt.detail}` : ""}`);
      toast("已发送到 Orca");
      await reload();
    }, local ? "session" : "send");
  }

  function dispatchRequest(payload: object): NonNullable<DispatchDraft["dispatchRequest"]> {
    const fingerprint = JSON.stringify(payload);
    const previous = getDispatchDraft(card.id).dispatchRequest;
    if (previous?.fingerprint === fingerprint) return previous;
    const request = { fingerprint, key: crypto.randomUUID().replaceAll("-", "") };
    update({ dispatchRequest: request });
    return request;
  }
  return <section id="dispatch-panel" className="grid scroll-m-3 gap-3 rounded-lg bg-secondary p-4" aria-label="派单工作区">
    <div className="flex flex-wrap items-center gap-2">
      <Badge tone="success">{selected.length ? `已选 ${selected.length} 步${scope.length === 1 ? ` · ${scope[0]}` : ""}` : "整卡派单"}</Badge>
      <details className="relative" ref={recipientPicker}>
        <summary data-feature="DISPATCH-01.01" className="cursor-pointer rounded-md bg-card px-3 py-2 text-sm">
          {recipients.length ? `已选 ${recipients.length} 位助手` : "选择执行助手"}
        </summary>
        <div className="mt-2 grid min-w-48 gap-2 rounded-md border border-strong bg-card p-3 shadow-card">
          {agents.length ? (
            agents.map(item => <Checkbox key={item.id} checked={recipients.includes(item.name)}
              disabled={busy} label={orca ? item.name : `${item.name} · ${availability[available(item.name, !!item.structured_chat)] || "无法确认"}`}
              onChange={checked => update({
                recipients: checked ? [...recipients, item.name] : recipients.filter(name => name !== item.name),
                recipientsTouched: true,
              })} />)
          ) : (
            <p className="text-xs text-ink-muted">暂无可用执行助手，请先在「设置」中启用。</p>
          )}
        </div>
      </details>
      <Select data-feature="DISPATCH-01.02" aria-label="派单通道" value={channel} disabled={busy} onChange={event => update({ channel: event.target.value as DispatchDraft["channel"] })}>
        <option value="local_cli">内置执行器</option><option value="orca">发送到 Orca</option>
      </Select>
      <Tooltip label={multi ? "开启后主导助手先给出计划，你确认后它才会启动分工" : "开启后助手先输出执行计划，待你确认后再改代码或文件"}>
        <span data-feature="DISPATCH-01.05" className="text-xs text-ink-secondary"><Switch checked={planPreference} disabled={action.busy} onCheckedChange={checked => update({ planPreference: checked })} label="先出方案" /></span>
      </Tooltip>
      {!orca && <Tooltip label="开启后在目录旁建一个隔离的 Git 工作区运行，不与其他派单抢同一目录；产物需自行合并回来">
        <span data-feature="DISPATCH-01.05" className="text-xs text-ink-secondary"><Switch checked={isolate} disabled={action.busy} onCheckedChange={checked => update({ isolate: checked })} label="隔离工作区" /></span>
      </Tooltip>}
      <Tooltip label="开启后调用已配置的大模型润色派单指令，关闭则使用本地模板">
        <span data-feature="DISPATCH-01.05" className="text-xs text-ink-secondary"><Switch checked={online} disabled={action.busy} onCheckedChange={checked => update({ onlinePreference: checked })} label="使用内置助手生成" /></span>
      </Tooltip>
    </div>
    {orca && <div data-feature="DISPATCH-01.02" className="flex flex-wrap items-center gap-2">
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
    {modelTargets.length > 0 && <ul data-feature="DISPATCH-01.03" className="grid gap-1.5 text-sm">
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
    {multi && <div data-feature="DISPATCH-01.04" className="grid gap-2 border-t border-strong pt-3">
      <label className="grid gap-1 text-sm">主导助手
        <Select aria-label="主导助手" value={leadAgent} disabled={busy} onChange={event => update({ lead: event.target.value })}>
          {targets.map(target => <option key={target.id}>{target.name}</option>)}
        </Select>
      </label>
      <p className="text-xs text-muted-foreground">主导助手负责拆分任务、启动其余成员的分工（同时最多 3 个）并核验汇总；分工与主导同属一次派单，
        主导结束或被中断时尚未结束的分工会自动停止。开启「先出方案」时，主导先给出计划，你确认后才会启动分工。</p>
    </div>}
    {unsupported && <Notice>{unsupported.name} 暂不支持内置执行器，请改选其他助手，或发送到 Orca。</Notice>}
    {adapterError && <Notice error>{adapterError}</Notice>}
    <div className="flex flex-wrap gap-2">
      <DispatchSkillField label="补充交付要求" placeholder="补充本步交付要求" skills={localSkills}
        value={objective} disabled={action.busy} onChange={objective => update({ objective })}
        onSkill={(value, name) => selectSkill("objective", value, name)} />
      <Button data-feature="DISPATCH-02.02" variant="ghost" disabled={busy} onClick={() => void generate()}><Sparkles className="size-4" />
        {controller ? "生成中…" : prompt ? "重新生成" : "生成指令"}
      </Button>
      {controller && <Button data-feature="DISPATCH-02.02" variant="secondary" onClick={() => cancelDispatchGeneration(card.id)}>取消生成</Button>}
      <Button data-feature="DISPATCH-03.01" disabled={busy || leadMissing || missingBriefFields.length > 0 || (orca && (!orcaDirectory || !orcaOptions?.agents.includes(leadAgent)))} onClick={() => void send()}>
        <Send className="size-4" />
        {channel === "local_cli" ? (action.operation === "session" ? "发送中…" : "发给助手")
          : (action.operation === "send" ? "发送中…" : "发送到 Orca")}
      </Button>
      {missingBriefFields.length > 0 && <span className="self-center text-xs text-ink-muted">缺{missingBriefFields.join("、")}</span>}
    </div>
    {(prompt || promptScope) && <>
      <div data-feature="DISPATCH-02.03" className="grid gap-2 rounded-md border border-hairline bg-card p-3">
        {missingBriefFields.length > 0 && <p className="text-xs text-ink-muted">请填写目标和完成标准</p>}
        <label className="grid gap-1 text-sm">目标
          <Input value={draftGoal} disabled={busy} placeholder="一句话说明要达成什么"
            onChange={event => {
              const nextGoal = event.target.value;
              update({ goal: nextGoal, prompt: syncBriefFieldsInPrompt(prompt, nextGoal, draftCriteria) });
            }} />
        </label>
        <label className="grid gap-1 text-sm">完成标准
          <Textarea rows={2} value={draftCriteria} disabled={busy} placeholder="可核对的交付或验收条件"
            onChange={event => {
              const nextCriteria = event.target.value;
              update({ completionCriteria: nextCriteria, prompt: syncBriefFieldsInPrompt(prompt, draftGoal, nextCriteria) });
            }} />
        </label>
      </div>
      <div data-feature="DISPATCH-02.03"><DispatchSkillField label="派单提示词" multiline skills={localSkills} value={prompt} disabled={busy}
        onChange={prompt => update({ prompt })} onSkill={(value, name) => selectSkill("prompt", value, name)} /></div>
      <p className="text-xs text-ink-secondary">{promptMeta ? `${promptMeta} · ` : ""}
        {channel === "local_cli" ? "确认或修改指令后，点击「发给助手」。"
          : "确认或修改指令后，点击「发送到 Orca」。"}
      </p>
    </>}
    {!!manualSkills.length && <div data-feature="DISPATCH-02.01" className="flex flex-wrap gap-1" aria-label="已手选 Skills">
      {manualSkills.map(name => <Button key={name} size="sm" variant="secondary" aria-label={`取消关联 ${name}`} disabled={busy}
        onClick={() => update({ manualSkills: manualSkills.filter(skill => skill !== name),
          matchedSkills: draft.matchedSkills.filter(skill => skill !== name) })}>{name} ×</Button>)}
    </div>}
    {prompt && promptScope !== scopeKey && <Notice>派单条件已变更，请重新生成。</Notice>}
    {draft.notice && <Notice>{draft.notice}</Notice>}
    {(action.error || draft.error || notice) && <Notice error={!!(action.error || draft.error)}>{action.error || draft.error || notice}</Notice>}
  </section>;
}
