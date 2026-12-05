import { useEffect, useRef, useState } from "react";
import { Layers3, Send, Sparkles } from "lucide-react";
import { apiGet, apiPost, resource } from "@/lib/api";
import type { Adapters, Agent, Graph, Project, Session, Wave } from "@/lib/model";
import { Badge, Button, Checkbox, Input, Select, Switch, Textarea } from "./ui/controls";
import { Tooltip } from "./ui/overlays";
import { useToast } from "./ui/toast";
import { Notice, useAction } from "./shared";

const availability: Record<string, string> = { available: "可用", not_installed: "未安装", unsupported: "未接入", unavailable: "不可用", unknown: "无法确认" };
type GeneratedDispatch = { prompt: string; matched_skills: string[]; mode?: string; model_used?: string; assignments?: Record<string, string> };

export function Dispatch({ card, graph, selected, agents, beforeDispatch, openTerminal, reload, initialAdapters, modelConfigured }: {
  card: Project; graph: Graph; selected: string[]; agents: Agent[]; initialAdapters?: Adapters;
  modelConfigured?: boolean;
  beforeDispatch: () => Promise<void>; openTerminal: (session: Session) => void; reload: () => Promise<void>;
}) {
  const [recipients, setRecipients] = useState<string[]>([]);
  const [options, setOptions] = useState<Record<string, { model?: string; effort?: string }>>({});
  const [adapters, setAdapters] = useState(initialAdapters);
  const [adapterError, setAdapterError] = useState("");
  const [channel, setChannel] = useState("local_cli");
  const [objective, setObjective] = useState("");
  const [prompt, setPrompt] = useState("");
  const [promptEdited, setPromptEdited] = useState(false);
  const [promptScope, setPromptScope] = useState("");
  const [promptMeta, setPromptMeta] = useState("");
  const [skills, setSkills] = useState<string[]>([]);
  const [planPreference, setPlan] = useState(false);
  const [onlinePreference, setOnlinePreference] = useState<boolean>();
  const [notice, setNotice] = useState("");
  const [assignments, setAssignments] = useState<Record<string, string>>({});
  const [assignmentScope, setAssignmentScope] = useState("");
  const [lead, setLead] = useState("");
  const [isolate, setIsolate] = useState(true);
  const [dispatchRequest, setDispatchRequest] = useState<{ fingerprint: string; key: string }>();
  const recipientPicker = useRef<HTMLDetailsElement>(null);
  const toast = useToast();
  const action = useAction<"generate" | "session" | "send">();

  useEffect(() => { apiGet<Adapters>("/api/dispatch/adapters").then(setAdapters).catch(error => setAdapterError(error.message)); }, []);
  const available = (name: string, structured = false) => {
    const agent = adapters?.local_cli?.agents?.[name];
    return (structured ? agent?.structured_chat_state : agent?.state) || "unknown";
  };
  const selectableAgents = agents;
  const targets = recipients.flatMap(name => selectableAgents.find(item => item.name === name) ?? []);
  const localReady = targets.every(target => available(target.name, !!target.structured_chat) === "available");
  const coordinating = channel === "local_cli" && targets.length > 1;
  const plan = planPreference && !coordinating;
  const online = onlinePreference ?? Boolean(coordinating && modelConfigured);
  const leadAgent = targets.some(agent => agent.name === lead) ? lead : recipients[0];
  const canSession = channel === "local_cli" && localReady && targets.every(target => target.structured_chat ||
    (!coordinating && target.pty_command?.length));
  const scope = selected.map(id => graph.nodes.find(node => node.id === id)?.text).filter(Boolean);
  const scopeKey = JSON.stringify([recipients, channel, plan, online, objective, selected,
    graph.nodes.filter(node => !selected.length || selected.includes(node.id))
      .map(node => [node.id, node.text, node.owner, node.status, node.blocker, node.agents || []]),
    graph.edges.filter(edge => !selected.length || (selected.includes(edge.from) && selected.includes(edge.to)))]);
  const currentPrompt = promptScope === scopeKey ? prompt : "";
  const currentAssignments = assignmentScope === scopeKey ? assignments : {};
  const valid = !!recipients.length && targets.length === recipients.length && scope.length === selected.length;
  const args = () => ({ project_id: card.id, workspace_dir: card.workspace_dir || undefined, agents: recipients, lead_agent: leadAgent,
    channel, objective: objective.trim(), selected_node_ids: selected, plan_mode: plan });
  const choose = (name: string, choice: { model?: string; effort?: string }) =>
    setOptions(current => ({ ...current, [name]: { ...current[name], ...choice } }));
  const requestDraft = () => apiPost<GeneratedDispatch>("/api/llm/generate-prompt", { ...args(), online });

  function generate() {
    return action.run(async () => {
      await beforeDispatch();
      const result = await requestDraft();
      setPrompt(result.prompt);
      setPromptEdited(false);
      setPromptScope(scopeKey);
      setSkills(result.matched_skills);
      setAssignmentScope(scopeKey);
      setAssignments(result.assignments || {});
      setPromptMeta(result.model_used || (result.mode === "fallback" || !online ? "本地标准模板" : result.mode || ""));
    }, "generate");
  }
  function send(session: boolean) {
    return action.run(async () => {
      setNotice("");
      if (session && (!recipients.length || targets.length !== recipients.length)) {
        if (recipientPicker.current) {
          recipientPicker.current.open = true;
          recipientPicker.current.querySelector<HTMLElement>('[role="checkbox"]')?.focus();
        }
        setNotice(agents.length ? "请先选择执行助手。" : "请先在设置的「AI 与分工」中启用助手。");
        return;
      }
      if (session && scope.length !== selected.length) {
        setNotice("选中的步骤已变化，请回到行动图重新选择。");
        return;
      }
      if (session && !canSession) {
        const unavailable = targets.find(target => available(target.name, !!target.structured_chat) !== "available");
        setNotice(unavailable ? `${unavailable.name} 当前${availability[available(unavailable.name, !!unavailable.structured_chat)] || "不可用"}，请选择可用的助手。`
          : coordinating ? "请选择支持卡内编排的助手。" : "此助手暂不支持卡内会话，可用「复制任务包」。");
        return;
      }
      await beforeDispatch();
      const payload = { ...args(), prompt: currentPrompt.trim() || objective.trim(),
        selected_node_texts: scope, selected_skills: currentPrompt ? skills : [], generated_prompt: currentPrompt };
      if (session && coordinating) {
        const generated = (!currentPrompt || targets.some(target => !currentAssignments[target.name]?.trim()))
          ? await requestDraft() : undefined;
        const tasks = targets.map(target => ({ agent: target.name,
          task: currentAssignments[target.name]?.trim() || generated?.assignments?.[target.name] || "按当前选定范围完成你的分工，并汇报产出。" }));
        const dispatchPrompt = currentPrompt.trim() || generated?.prompt
          || (await apiPost<{ prompt: string }>("/api/llm/generate-prompt", { ...args(), online: false })).prompt
          || objective.trim();
        const request = { project_id: card.id, agent: leadAgent, node_ids: selected,
          prompt: dispatchPrompt, mode: "headless", conversation: true, isolate_worktree: isolate,
          plan_mode: planPreference, assignments: tasks };
        const fingerprint = JSON.stringify(request);
        const key = dispatchRequest?.fingerprint === fingerprint ? dispatchRequest.key : crypto.randomUUID().replaceAll("-", "");
        setDispatchRequest({ fingerprint, key });
        const result = await apiPost<Session>("/api/sessions", { ...request, request_id: key });
        openTerminal(result);
        setDispatchRequest(undefined);
        await reload();
        return;
      }
      if (session) {
        const target = targets[0];
        const conversation = Boolean(target.structured_chat);
        const model = options[target.name]?.model ?? target.default_model ?? "";
        const effort = options[target.name]?.effort ?? target.default_effort ?? "";
        const dispatchPrompt = payload.prompt || (await apiPost<{ prompt: string }>("/api/llm/generate-prompt",
          { ...args(), online: false })).prompt;
        if (!dispatchPrompt?.trim()) throw new Error("未生成派单指令，请补充交付要求后再试。");
        const result = await apiPost<Session>("/api/sessions", {
          project_id: card.id, agent: target.name, node_ids: selected, prompt: dispatchPrompt,
          mode: conversation ? "headless" : "pty", conversation, plan_mode: plan,
          ...(model && (conversation || target.pty_model_supported !== false) ? { model } : {}), ...(effort ? { effort } : {}),
        });
        openTerminal(result);
        if (result.state !== "failed") toast("已发给助手");
        await reload();
        return;
      }
      const fingerprint = JSON.stringify(payload);
      const key = dispatchRequest?.fingerprint === fingerprint ? dispatchRequest.key : crypto.randomUUID();
      setDispatchRequest({ fingerprint, key });
      const result = await apiPost<{ ok?: boolean; error?: string; warning?: string; dispatch_id?: string; output?: string }>("/api/dispatch/send",
        { ...payload, client_key: key });
      if (result.ok === false) throw new Error(result.error || "派单未完成");
      const output = result.output || payload.prompt;
      if (output) {
        setPrompt(output);
        setPromptScope(scopeKey);
      }
      setNotice(result.warning || result.dispatch_id || "任务包已生成，可复制发送");
      setDispatchRequest(undefined);
      await reload();
    }, session ? "session" : "send");
  }
  return <section id="dispatch-panel" className="grid scroll-m-3 gap-3 rounded-panel bg-secondary p-4" aria-label="派单工作区">
    <div className="flex flex-wrap items-center gap-2">
      <Badge tone="sage">{selected.length ? `已选 ${selected.length} 步${scope.length === 1 ? ` · ${scope[0]}` : ""}` : "整卡派单"}</Badge>
      <details className="relative" ref={recipientPicker}>
        <summary className="cursor-pointer rounded-input bg-card px-3 py-2 text-sm">
          {recipients.length ? `已选 ${recipients.length} 位助手` : "选择执行助手"}
        </summary>
        <div className="absolute z-10 mt-1 grid min-w-48 gap-2 rounded-node border border-input bg-card p-3 shadow-md">
          {selectableAgents.map(item => <Checkbox key={item.id} checked={recipients.includes(item.name)}
            disabled={action.busy} label={`${item.name} · ${availability[available(item.name, !!item.structured_chat)] || "无法确认"}`}
            onChange={checked => setRecipients(current => checked ? [...current, item.name] : current.filter(name => name !== item.name))} />)}
        </div>
      </details>
      <Select aria-label="派单通道" value={channel} onChange={event => { setChannel(event.target.value); setPrompt(""); setSkills([]); }}>
        <option value="local_cli">卡内会话</option><option value="direct_chat">复制任务包</option><option value="deeplink">深链任务包</option>
      </Select>
      <Tooltip label={coordinating ? "开启后编排助手先给出每项的执行计划，你确认后再启动执行助手" : "开启后助手先输出执行计划，待你确认后再改代码或文件"}>
        <span className="text-xs text-slate"><Switch checked={planPreference} onCheckedChange={checked => { setPlan(checked); setPrompt(""); }} label="先出方案" /></span>
      </Tooltip>
      <Tooltip label="开启后调用已配置的大模型润色派单指令，关闭则使用本地模板">
        <span className="text-xs text-slate"><Switch checked={online} onCheckedChange={setOnlinePreference} label="使用内置助手生成" /></span>
      </Tooltip>
    </div>
    {targets.length > 0 && !coordinating && <ul className="grid gap-1.5 text-sm">
      {targets.map(target => <li key={target.id} className="flex flex-wrap items-center gap-2">
        <span className="min-w-20 font-medium">{target.name}</span>
        {channel === "local_cli" && target.id !== "deepseek" && !!target.models?.length &&
          <Select aria-label={`${target.name} 模型`} value={options[target.name]?.model ?? target.default_model ?? ""}
            disabled={action.busy} onChange={event => choose(target.name, { model: event.target.value })}>
            <option value="">使用助手默认模型</option>
            {target.models.map(model => <option key={model} value={model}>{model}</option>)}
          </Select>}
        {channel === "local_cli" && !!target.efforts?.length &&
          <Select aria-label={`${target.name} 思考强度`} value={options[target.name]?.effort ?? target.default_effort ?? ""}
            disabled={action.busy} onChange={event => choose(target.name, { effort: event.target.value })}>
            <option value="">默认强度</option>
            {target.efforts.map(effort => <option key={effort} value={effort}>{effort}</option>)}
          </Select>}
      </li>)}
    </ul>}
    {coordinating && <div className="grid gap-3 border-t border-input pt-3">
      <label className="grid gap-1 text-sm">编排助手
        <Select aria-label="编排助手" value={leadAgent} onChange={event => setLead(event.target.value)}>
          {targets.map(target => <option key={target.id}>{target.name}</option>)}
        </Select>
      </label>
      <p className="text-xs text-muted-foreground">编排助手为每项任务写执行指令、按序启动并汇总结果，也可以有自己的执行会话；开启「先出方案」时它会先给出计划，你确认后再启动。</p>
      {targets.map(target => <label className="grid gap-1 text-sm" key={target.id}>{target.name} 的任务
        <Input maxLength={8000} placeholder="留空时自动分工" value={currentAssignments[target.name] || ""} onChange={event => {
          setAssignments({ ...currentAssignments, [target.name]: event.target.value });
          setAssignmentScope(scopeKey);
        }} />
      </label>)}
      <Switch checked={isolate} onCheckedChange={setIsolate} label="各执行任务使用独立 Git 工作树" />
      <p className="text-xs text-muted-foreground">{isolate ? "普通目录默认共享，只读执行。" : "执行助手可在同一目录工作。"}</p>
      {targets.some(target => !target.structured_chat) && <Notice>
        {targets.filter(target => !target.structured_chat).map(target => target.name).join("、")} 暂不支持卡内编排。
      </Notice>}
    </div>}
    {adapterError && <Notice error>{adapterError}</Notice>}
    <div className="flex flex-wrap gap-2">
      <Input className="flex-1 basis-48 bg-card" placeholder="补充本步交付要求" aria-label="补充交付要求" value={objective} onChange={event => setObjective(event.target.value)} />
      <Button variant="ghost" disabled={action.busy || !valid} onClick={() => void generate()}><Sparkles className="size-4" />{action.operation === "generate" ? "生成中…" : "生成指令"}</Button>
      {channel === "local_cli" ? <Button disabled={action.busy}
        onClick={() => void send(true)}><Send className="size-4" />{action.operation === "session" ? "发送中…" : "发给助手"}</Button>
        : <Button variant="secondary" disabled={action.busy || !valid || !(currentPrompt.trim() || (!selected.length && objective.trim()))}
          onClick={() => void send(false)}>{action.operation === "send" ? "准备中…" : "准备任务包"}</Button>}
    </div>
    {currentPrompt && <><Textarea aria-label="派单提示词" rows={8} className="min-h-48 max-h-[65vh] [field-sizing:content]" value={currentPrompt}
      onChange={event => { setPrompt(event.target.value); setPromptEdited(true); }} />
      <div className="flex items-center gap-2 text-xs text-slate">{promptMeta}<Button size="sm" variant="ghost" onClick={() => void action.run(async () => { await navigator.clipboard.writeText(currentPrompt); setNotice("已复制任务包"); })}>复制任务包</Button></div></>}
    {prompt && !currentPrompt && <Notice>派单条件已变化，可重新生成指令。</Notice>}
    {(action.error || notice) && <Notice error={!!action.error}>{action.error || notice}</Notice>}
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
