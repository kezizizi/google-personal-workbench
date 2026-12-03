import { useEffect, useState } from "react";
import { Layers3, Send, Sparkles } from "lucide-react";
import { apiGet, apiPost, resource } from "@/lib/api";
import type { Adapters, Agent, Graph, Project, Session, Wave } from "@/lib/model";
import { Badge, Button, Input, Select, Switch, Textarea } from "./ui/controls";
import { Tooltip } from "./ui/overlays";
import { useToast } from "./ui/toast";
import { Notice, useAction } from "./shared";

const availability: Record<string, string> = { available: "可用", not_installed: "未安装", unsupported: "未接入", unavailable: "不可用", unknown: "无法确认" };

export function Dispatch({ card, graph, selected, agents, beforeDispatch, openTerminal, reload, initialAdapters }: {
  card: Project; graph: Graph; selected: string[]; agents: Agent[]; initialAdapters?: Adapters;
  beforeDispatch: () => Promise<void>; openTerminal: (session: Session) => void; reload: () => Promise<void>;
}) {
  const [agent, setAgent] = useState("");
  const [model, setModel] = useState("");
  const [effort, setEffort] = useState("");
  const [adapters, setAdapters] = useState(initialAdapters);
  const [adapterError, setAdapterError] = useState("");
  const [channel, setChannel] = useState("local_cli");
  const [objective, setObjective] = useState("");
  const [prompt, setPrompt] = useState("");
  const [promptScope, setPromptScope] = useState("");
  const [promptMeta, setPromptMeta] = useState("");
  const [skills, setSkills] = useState<string[]>([]);
  const [plan, setPlan] = useState(false);
  const [online, setOnline] = useState(false);
  const [notice, setNotice] = useState("");
  const [dispatchRequest, setDispatchRequest] = useState<{ fingerprint: string; key: string }>();
  const toast = useToast();
  const action = useAction<"generate" | "session" | "send">();

  useEffect(() => { apiGet<Adapters>("/api/dispatch/adapters").then(setAdapters).catch(error => setAdapterError(error.message)); }, []);
  const available = (name: string) => adapters?.local_cli?.agents?.[name]?.state || "unknown";
  const selectableAgents = agents.filter(item => available(item.name) !== "unsupported");
  const target = selectableAgents.find(item => item.name === agent);
  const modelOptions = target?.models || [];
  const effortOptions = target?.efforts || [];
  const localReady = available(agent) === "available";
  const canSession = channel === "local_cli" && localReady && !!target?.pty_command?.length;
  const scope = selected.map(id => graph.nodes.find(node => node.id === id)?.text).filter(Boolean);
  const scopeKey = JSON.stringify([agent, channel, plan, online, objective, selected,
    graph.nodes.filter(node => !selected.length || selected.includes(node.id))
      .map(node => [node.id, node.text, node.owner, node.status, node.blocker, node.agents || []]),
    graph.edges.filter(edge => !selected.length || (selected.includes(edge.from) && selected.includes(edge.to)))]);
  const currentPrompt = promptScope === scopeKey ? prompt : "";
  const valid = !!agent && scope.length === selected.length;
  const args = () => ({ project_id: card.id, workspace_dir: card.workspace_dir || undefined, agents: [agent], lead_agent: agent,
    channel, objective: objective.trim(), selected_node_ids: selected, plan_mode: plan });

  function generate() {
    return action.run(async () => {
      await beforeDispatch();
      const result = await apiPost<{ prompt: string; matched_skills: string[]; mode?: string; model_used?: string }>("/api/llm/generate-prompt",
        { ...args(), online });
      setPrompt(result.prompt);
      setPromptScope(scopeKey);
      setSkills(result.matched_skills);
      setPromptMeta(result.model_used || (result.mode === "fallback" || !online ? "本地标准模板" : result.mode || ""));
    }, "generate");
  }
  function send(session: boolean) {
    return action.run(async () => {
      setNotice("");
      await beforeDispatch();
      if (session) {
        const result = await apiPost<Session>("/api/sessions", {
          project_id: card.id, agent, node_ids: selected,
          prompt: currentPrompt.trim() || objective.trim(), mode: "pty", plan_mode: plan,
          ...(model ? { model } : {}), ...(effort ? { effort } : {}),
        });
        openTerminal(result);
        setNotice(result.error || "会话已创建并发送任务");
        toast("已发起助手会话");
      } else {
        const payload = { ...args(), prompt: currentPrompt.trim() || objective.trim(),
          selected_node_texts: scope, selected_skills: currentPrompt ? skills : [], generated_prompt: currentPrompt };
        const fingerprint = JSON.stringify(payload);
        const key = dispatchRequest?.fingerprint === fingerprint ? dispatchRequest.key : crypto.randomUUID();
        setDispatchRequest({ fingerprint, key });
        const result = await apiPost<{ ok?: boolean; error?: string; warning?: string; dispatch_id?: string; output?: string }>("/api/dispatch/send",
          { ...payload, client_key: key });
        if (result.ok === false) throw new Error(result.error || "派单未完成");
        const output = result.output || currentPrompt.trim() || objective.trim();
        const detail = result.warning || result.dispatch_id;
        if (channel !== "local_cli" && output) {
          setPrompt(output);
          setPromptScope(scopeKey);
        }
        setNotice(detail || (channel === "local_cli" ? "已提交派单" : "任务包已生成，可复制发送"));
        setDispatchRequest(undefined);
      }
      await reload();
    }, session ? "session" : "send");
  }
  return <section id="dispatch-panel" className="grid scroll-m-3 gap-3 rounded-panel bg-secondary p-4" aria-label="派单工作区">
    <div className="flex flex-wrap items-center gap-2">
      <Badge tone="sage">{selected.length ? `已选 ${selected.length} 步${scope.length === 1 ? ` · ${scope[0]}` : ""}` : "整卡派单"}</Badge>
      <Select aria-label="执行助手" value={agent} onChange={event => {
        const nextName = event.target.value;
        const nextAgent = selectableAgents.find(item => item.name === nextName);
        setAgent(nextName);
        setModel(nextAgent?.default_model || "");
        setEffort(nextAgent?.default_effort || "");
        setPrompt("");
        setSkills([]);
      }}>
        <option value="">选择执行助手</option>
        {selectableAgents.map(item => <option key={item.id} value={item.name}>{item.name} · {availability[available(item.name)] || "无法确认"}</option>)}
      </Select>
      {modelOptions.length > 0 && <Select aria-label="选择模型" value={model} onChange={event => setModel(event.target.value)}>
        <option value="">默认模型</option>
        {modelOptions.map(item => <option key={item} value={item}>{item}</option>)}
      </Select>}
      {effortOptions.length > 0 && <Select aria-label="思考强度" value={effort} onChange={event => setEffort(event.target.value)}>
        <option value="">默认强度</option>
        {effortOptions.map(item => <option key={item} value={item}>强度 · {item}</option>)}
      </Select>}
      <Select aria-label="派单通道" value={channel} onChange={event => { setChannel(event.target.value); setPrompt(""); setSkills([]); }}>
        <option value="local_cli">本机 CLI</option><option value="direct_chat">直接对话任务包</option><option value="deeplink">深链任务包</option>
      </Select>
      <Tooltip label="开启后助手先输出执行计划，待你确认后再改代码或文件">
        <span className="text-xs text-slate"><Switch checked={plan} onCheckedChange={checked => { setPlan(checked); setPrompt(""); }} label="先出方案" /></span>
      </Tooltip>
      <Tooltip label="开启后调用已配置的大模型润色派单指令，关闭则使用本地模板">
        <span className="text-xs text-slate"><Switch checked={online} onCheckedChange={setOnline} label="使用配置模型生成" /></span>
      </Tooltip>
    </div>
    {adapterError && <Notice error>{adapterError}</Notice>}
    <div className="flex flex-wrap gap-2">
      <Input className="flex-1 basis-48 bg-card" placeholder="补充本步交付要求" aria-label="补充交付要求" value={objective} onChange={event => setObjective(event.target.value)} />
      <Button variant="ghost" disabled={action.busy || !valid} onClick={() => void generate()}><Sparkles className="size-4" />{action.operation === "generate" ? "生成中…" : "生成指令"}</Button>
      <Button disabled={action.busy || !valid || !canSession} onClick={() => void send(true)}><Send className="size-4" />{action.operation === "session" ? "发起中…" : "发起会话"}</Button>
      <Button variant="secondary" disabled={action.busy || !valid || (channel === "local_cli" && !localReady) || !(currentPrompt.trim() || (!selected.length && objective.trim()))}
        onClick={() => void send(false)}>{action.operation === "send" ? (channel === "local_cli" ? "派单中…" : "准备中…") : (channel === "local_cli" ? "一次性派单" : "准备任务包")}</Button>
    </div>
    {currentPrompt && <><Textarea aria-label="派单提示词" rows={6} value={currentPrompt} onChange={event => setPrompt(event.target.value)} />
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
