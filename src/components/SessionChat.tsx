import { useEffect, useState } from "react";
import { Send, Square, Terminal } from "lucide-react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { apiGet, apiPost, resource } from "@/lib/api";
import { sessionStates, type Agent, type Session } from "@/lib/model";
import { Badge, Button, Checkbox, Select, Textarea } from "./ui/controls";
import { Notice, useAction } from "./shared";
import { AssistantQuota, hasAssistantStatus, useAssistantStatus } from "./AssistantAccounts";

type Turn = { turn: number; prompt: string; reply: string; prompt_author?: string; updates?: string[] };
type CoordinationTask = { number: number; agent: string; task: string; state: string; session_id?: string; instruction?: string };
type Coordination = { state: string; summary?: string; error?: string; plan_summary?: string;
  plan?: CoordinationTask[]; tasks: CoordinationTask[] };
export const coordinationStates: Record<string, string> = { starting: "启动中", coordinating: "编排中", executing: "执行中",
  awaiting_plan: "待确认计划", awaiting_review: "待你验收", blocked: "编排受阻", interrupted: "已中断", pending: "待启动" };

const displayedPrompt = (text: string) =>
  text.split(/\nWork only on the selected Action Graph steps|\n选定步骤及其内部关系|\n这是用户追问。请直接用 Markdown 回答/)[0].trim();

function protocolReply(text: string) {
  const blocks = [...text.matchAll(/```(?:json)?\s*([\s\S]*?)```/gi)].map(match => match[1]);
  const object = text.slice(text.indexOf("{"), text.lastIndexOf("}") + 1);
  for (const candidate of [...blocks, text, object]) {
    try {
      const data: unknown = JSON.parse(candidate);
      if (data && typeof data === "object" && ("summary" in data || "start" in data || "follow_up" in data || "plan" in data)) {
        return data as { summary?: unknown; start?: unknown; plan?: unknown; follow_up?: { number?: number } };
      }
    } catch { /* Plain Markdown and incomplete protocol replies are both possible. */ }
  }
}

function summaryText(summary: unknown): string {
  if (typeof summary === "string") return summary;
  if (Array.isArray(summary)) return summary.map(summaryText).filter(Boolean).map(item => `- ${item}`).join("\n");
  if (summary && typeof summary === "object") {
    return Object.values(summary).map(summaryText).filter(Boolean).join("\n\n");
  }
  return "";
}

function visibleTurn(turn: Turn, session: Session, coordination?: Coordination) {
  const internal = !!session.coordination_id && /^(你是本次编排助手|当前任务与结果：|最新任务结果：|本批已完成：)/.test(turn.prompt.trim());
  const clean = displayedPrompt(turn.prompt);
  let prompt = internal ? "" : clean.startsWith("【任务派单") ? "已发送行动卡任务" : clean;
  let background = "";
  const marker = clean.indexOf("【任务派单");
  if (!internal && !clean.startsWith("【任务派单") && marker > 0) {
    prompt = clean.slice(0, marker).trim();
    background = clean.slice(marker).trim();
  }
  if (!session.coordination_id) return { prompt, reply: turn.reply, background };
  const text = turn.reply.trim();
  const action = protocolReply(text);
  const name = (number: number) => coordination?.tasks.find(task => task.number === number)?.agent || `任务 ${number}`;
  if (Array.isArray(action?.start)) {
    const started = action.start.map(item => typeof item === "number" ? item
      : item && typeof item === "object" && "number" in item ? (item as { number?: unknown }).number : undefined)
      .filter((value): value is number => Number.isInteger(value));
    if (started.length) return { prompt, reply: `安排执行 · ${started.map(name).join("、")}`, background };
  }
  if (Array.isArray(action?.plan)) return { prompt, reply: internal ? "" : "已给出编排计划，等你确认。", background };
  const taskNumber = action?.follow_up?.number;
  if (typeof taskNumber === "number" && Number.isInteger(taskNumber)) return { prompt, reply: `安排补做 · ${name(taskNumber)}`, background };
  const summary = summaryText(action?.summary);
  if (summary) return { prompt, reply: internal && coordination?.summary === summary ? "" : summary, background };
  const opaqueProtocol = action || (text.trimStart().startsWith("{") && /"(?:summary|start|follow_up|plan)"\s*:/.test(text));
  return { prompt, reply: internal ? "" : opaqueProtocol ? "助手返回的结构化回复无法读取，可在终端查看原文。" : turn.reply, background };
}

const markdownClass = "min-w-0 [overflow-wrap:anywhere] text-sm leading-relaxed [&_p+p]:mt-3 [&_li]:ml-4 [&_ol]:list-decimal [&_ul]:list-disc [&_pre]:overflow-auto [&_table]:block [&_table]:overflow-auto";

export function SessionChat({ session, terminal, reload, agents, openChat, openSession, stepNames, readOnly }: {
  session: Session; terminal: () => void; reload: () => Promise<void>; agents: Agent[];
  openChat: (session: Session) => void; openSession?: (id: string) => void; stepNames: Record<string, string>; readOnly?: boolean;
}) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState("");
  const [failure, setFailure] = useState("");
  const [coordination, setCoordination] = useState<Coordination>();
  const [planEdits, setPlanEdits] = useState<Record<number, string>>({});
  const [handoff, setHandoff] = useState<{ agent: string; summary: string; paths: string[] }>();
  const [selection, setSelection] = useState<{ agent: string; model: string; effort: string }>();
  const [transfer, setTransfer] = useState<{ turn: number; summary: string; history: string; full: boolean }>();
  const [offerNew, setOfferNew] = useState(false);
  const choice = selection || { agent: session.agent, model: session.model || "", effort: session.effort || "" };
  const { statuses, loading: statusLoading } = useAssistantStatus([session.agent, choice.agent]);
  // Only an assistant whose provider capability list has actually arrived can be
  // judged. Claude, Cursor and friends have no such list, and a list still in
  // flight is not evidence that the current choice is unavailable.
  const choiceChecked = hasAssistantStatus(choice.agent) && statuses[choice.agent]?.models_known === true;
  const providerModels = Object.keys(statuses[choice.agent]?.models || {});
  const providerEfforts = statuses[choice.agent]?.models[choice.model] || [];
  const models = choiceChecked ? providerModels : (choice.model ? [choice.model] : []);
  const efforts = choiceChecked ? providerEfforts : (choice.effort ? [choice.effort] : []);
  const invalidChoice = choiceChecked && (
    (!!choice.model && !providerModels.includes(choice.model))
    || (!!choice.effort && !providerEfforts.includes(choice.effort)));
  const action = useAction<"approve" | "replan">();
  const base = resource("sessions", session.session_id);
  const busy = session.state === "running";
  const composing = ["running", "idle", "waiting_input"].includes(session.state);
  const coordinationActive = !!session.coordination_id && (!coordination || ["starting", "coordinating", "executing", "awaiting_plan"].includes(coordination.state));
  const planTasks = coordination?.plan || [];
  const canCompose = !readOnly && !coordinationActive && !session.managed_by_coordination && !session.orphaned && session.state !== "closed";
  const recipients = agents.filter(agent => agent.name !== session.agent && agent.structured_chat);
  const sessionError = /usage limit/i.test(session.error || "") ? "Codex 已达到用量上限，请在额度恢复后重试。" : session.error;
  const canRetry = !readOnly && !!coordination && ["blocked", "interrupted"].includes(coordination.state);
  const retry = (taskNumber?: number) => void action.run(async () => {
    setCoordination(await apiPost<Coordination>(`${base}/coordination/retry`, taskNumber ? { task_number: taskNumber } : {}));
    await reload();
  });
  const prepareTransfer = () => {
    const history = turns.map(turn => {
      const { prompt, reply } = visibleTurn(turn, session, coordination);
      return [prompt && `用户：${prompt}`, reply && `${session.agent}：${reply}`].filter(Boolean).join("\n\n");
    }).filter(Boolean).join("\n\n");
    setTransfer({ turn: session.turn_index, summary: coordination?.summary || session.last_summary || "", history, full: false });
  };
  const send = () => void action.run(async () => {
    const result = await apiPost<{ confirmation_required?: boolean; session?: Session; created?: boolean }>(`${base}/continuation`, {
      ...choice, prompt: draft.trim(),
      ...(transfer ? { confirmed: true, turn_index: transfer.turn, history: transfer.full ? transfer.history : transfer.summary } : {}),
    });
    if (result.confirmation_required) {
      prepareTransfer();
      return;
    }
    if (result.session?.state === "failed") {
      setOfferNew(true);
      await reload();
      throw new Error(result.session.error || "会话未能启动");
    }
    setDraft("");
    setTransfer(undefined);
    setSelection(undefined);
    setOfferNew(false);
    if (result.created && result.session) openChat(result.session);
    await reload();
  });
  const approvePlan = () => void action.run(async () => {
    const instructions: Record<string, string> = {};
    for (const task of planTasks) instructions[String(task.number)] = (planEdits[task.number] ?? task.instruction ?? "").trim();
    setCoordination(await apiPost<Coordination>(`${base}/coordination/approve`, { instructions }));
    setPlanEdits({});
    await reload();
  }, "approve");
  const replan = () => void action.run(async () => {
    setPlanEdits({});
    setCoordination(await apiPost<Coordination>(`${base}/coordination/replan`, {}));
    await reload();
  }, "replan");

  useEffect(() => {
    if (!session.structured_chat) return;
    let mounted = true;
    const load = () => apiGet<{ turns: Turn[] }>(`${base}/conversation`).then(result => {
      if (mounted) {
        setTurns(result.turns);
        setFailure("");
      }
    }).catch(error => { if (mounted) setFailure(error.message); });
    void load();
    const timer = busy ? window.setInterval(load, 1500) : undefined;
    return () => { mounted = false; window.clearInterval(timer); };
  }, [base, busy, session.state, session.structured_chat, session.turn_index]);

  useEffect(() => {
    if (!session.coordination_id) return;
    let mounted = true;
    const load = () => apiGet<Coordination>(`${base}/coordination`).then(result => {
      if (mounted) setCoordination(result);
    }).catch(error => { if (mounted) setFailure(error.message); });
    void load();
    const timer = coordinationActive ? window.setInterval(load, 1500) : undefined;
    return () => { mounted = false; window.clearInterval(timer); };
  }, [base, coordinationActive, session.coordination_id]);

  return <section aria-label={`${session.agent} 的会话`} className="grid min-w-0 gap-3 rounded-node border border-input p-4">
    <header className="flex flex-wrap items-center gap-2">
      <h3 className="mr-auto font-semibold">{session.agent} · {session.coordination_id ? "编排助手" : "执行会话"}</h3>
      <Badge>{coordination ? coordinationStates[coordination.state] || "状态未知" : sessionStates[session.state] || "状态未知"}</Badge>
      {busy && <Button size="sm" variant="ghost" disabled={action.busy} onClick={() => void action.run(async () => {
        await apiPost(`${base}/cancel`);
        await reload();
      })}><Square className="size-4" />停止</Button>}
      {!readOnly && !busy && recipients.length > 0 && (session.last_summary || session.artifacts?.length) &&
        <Button size="sm" variant="ghost" onClick={() => setHandoff(handoff ? undefined :
          { agent: "", summary: coordination?.summary || session.last_summary || "", paths: [] })}>交接</Button>}
      <Button size="sm" variant="ghost" onClick={terminal}><Terminal className="size-4" />终端</Button>
    </header>
    {(failure || action.error || sessionError) && <Notice error>{failure || action.error || sessionError}</Notice>}
    {session.agent === "DeepSeek" && <p className="text-xs text-muted-foreground">DeepSeek Harness · 本机 headless 配置</p>}
    <div className="grid gap-1">
      <p className="text-xs text-muted-foreground">
        {choice.agent} · {statuses[choice.agent]?.accounts.find(account => account.id === statuses[choice.agent]?.active)?.label || "本机配置"}
      </p>
      <AssistantQuota status={statuses[choice.agent]} pending={statusLoading} />
    </div>
    {coordination && <div className="grid gap-2 border-b border-input pb-3 text-sm">
      <p className="text-muted-foreground">编排会话负责为每项任务写执行指令、启动、跟进和汇总。它名下的执行任务会开在另一段会话里。</p>
      {coordination.error && <Notice error>{coordination.error}</Notice>}
      {coordination.state === "awaiting_plan" && !!planTasks.length && <div className="grid gap-2 rounded-node border border-input bg-card p-3">
        <p className="text-xs font-semibold text-muted-foreground">{session.agent} · 编排计划</p>
        {coordination.plan_summary && <p className="whitespace-pre-wrap text-sm">{coordination.plan_summary}</p>}
        <div className="grid gap-2">{planTasks.map(task => <label key={task.number} className="grid gap-1 text-sm">
          <span className="text-xs text-muted-foreground">{task.agent} · 执行指令</span>
          <Textarea rows={2} aria-label={`${task.agent} 执行指令`} value={planEdits[task.number] ?? task.instruction ?? ""}
            onChange={event => setPlanEdits({ ...planEdits, [task.number]: event.target.value })} />
        </label>)}</div>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" disabled={action.busy} onClick={approvePlan}>{action.operation === "approve" ? "启动中…" : "批准并启动"}</Button>
          <Button size="sm" variant="ghost" disabled={action.busy} onClick={replan}>{action.operation === "replan" ? "生成中…" : "重新生成"}</Button>
        </div>
      </div>}
      {canRetry && <Button size="sm" variant="secondary" className="justify-self-start"
        disabled={action.busy} onClick={() => retry()}>恢复编排</Button>}
      <ol className="grid gap-2">{coordination.tasks.map(task => <li key={task.number} className="flex min-w-0 flex-wrap items-center gap-2">
        {task.session_id && openSession ? <Button size="sm" variant="ghost" onClick={() => openSession(task.session_id!)}>{task.agent} · 执行任务</Button> : <strong>{task.agent}</strong>}
        <Badge>{coordinationStates[task.state] || sessionStates[task.state] || "状态未知"}</Badge>
        {canRetry && task.state === "failed" && <Button size="sm" variant="secondary" disabled={action.busy}
          onClick={() => retry(task.number)}>重试 {task.agent}</Button>}
        <details className="w-full"><summary className="cursor-pointer text-xs text-muted-foreground">查看指令与分工</summary>
          {task.instruction && <p className="mt-1 whitespace-pre-wrap break-words"><span className="text-xs text-muted-foreground">执行指令：</span>{task.instruction}</p>}
          <p className="mt-1 whitespace-pre-wrap break-words">{displayedPrompt(task.task)}</p>
        </details>
      </li>)}</ol>
      {coordination.summary && <div className={`rounded-node border border-input bg-card p-3 ${markdownClass}`}>
        <p className="mb-2 text-xs font-semibold text-muted-foreground">{session.agent} · 任务汇总</p>
        <Markdown remarkPlugins={[remarkGfm]}>{coordination.summary}</Markdown>
      </div>}
    </div>}
    {!session.structured_chat ? <p className="text-sm text-muted-foreground">{session.last_summary || "此会话可在终端查看和回复。"}</p>
      : <div role="log" aria-label="对话" className="grid max-h-[60vh] min-w-0 gap-4 overflow-auto py-2">
        {turns.map((turn, index) => {
          const { prompt, reply, background } = visibleTurn(turn, session, coordination);
          const running = busy && index === turns.length - 1;
          const coordinator = turn.prompt_author || (turn.turn === 1 || turn.prompt.startsWith("在原派单范围内补做：") ? session.coordinated_by : undefined);
          const updates = session.coordination_id ? [] : [...turn.updates || [], ...(running && reply ? [reply] : [])];
          if (!prompt && !reply && !updates.length) return null;
          return <div key={turn.turn} className="grid min-w-0 gap-3">
            {prompt && <div className="min-w-0 max-w-[92%] justify-self-end rounded-node border border-input bg-secondary p-3 sm:max-w-[82%]">
              <p className="mb-1 text-xs font-semibold text-muted-foreground">{coordinator ? `${coordinator} · 编排助手` : "你"}</p>
              <p className="whitespace-pre-wrap [overflow-wrap:anywhere] text-sm leading-relaxed">{prompt}</p>
            </div>}
            {background && <details className="min-w-0 max-w-[92%] justify-self-end rounded-node border border-dashed border-input px-3 py-2 sm:max-w-[82%]">
              <summary className="cursor-pointer text-xs text-muted-foreground">派单背景</summary>
              <p className="mt-2 whitespace-pre-wrap [overflow-wrap:anywhere] text-xs leading-relaxed text-slate">{background}</p>
            </details>}
            {!!updates.length && <details className="min-w-0 max-w-[92%] justify-self-start rounded-node border border-dashed border-input px-3 py-2">
              <summary className="cursor-pointer text-xs text-muted-foreground">{session.agent} · 执行过程</summary>
              <div className={`mt-2 grid gap-2 ${markdownClass}`}>
                {updates.map((update, i) => <div key={i}><Markdown remarkPlugins={[remarkGfm]}>{update}</Markdown></div>)}
              </div>
            </details>}
            {reply && !running && <div className={`max-w-[92%] justify-self-start rounded-node border border-input bg-card p-3 ${markdownClass}`}>
              <p className="mb-2 text-xs font-semibold text-muted-foreground">{session.agent} · {session.coordination_id ? "编排回复" : "助手回复"}</p>
              <Markdown remarkPlugins={[remarkGfm]}>{reply}</Markdown>
            </div>}
          </div>;
        })}
        {busy && <p className="text-sm text-muted-foreground">正在处理，回复仍在生成。</p>}
      </div>}
    {!!session.artifacts?.length && <details className="min-w-0 text-sm"><summary className="cursor-pointer">产物 {session.artifacts.length}</summary>
      <ul className="mt-2 grid gap-1">{session.artifacts.map(item => <li className="break-all" key={item.path}>{item.path}</li>)}</ul>
    </details>}
    {handoff && <form className="grid gap-2 border-t border-input pt-3" onSubmit={event => {
      event.preventDefault();
      void action.run(async () => {
        const next = await apiPost<Session>(`${base}/handoff`, handoff);
        setHandoff(undefined);
        openChat(next);
        await reload();
      });
    }}>
      <p className="text-sm text-muted-foreground">范围 · {session.node_ids?.length ? session.node_ids.map(id => stepNames[id] || id).join("、") : "整卡"}</p>
      <Select aria-label="接收助手" value={handoff.agent} onChange={event => setHandoff({ ...handoff, agent: event.target.value })}>
        <option value="">选择接收助手</option>{recipients.map(agent => <option key={agent.id}>{agent.name}</option>)}
      </Select>
      <Textarea aria-label="交接摘要" rows={3} value={handoff.summary} onChange={event => setHandoff({ ...handoff, summary: event.target.value })} />
      {session.artifacts?.map(artifact => <Checkbox key={artifact.path} label={artifact.path} checked={handoff.paths.includes(artifact.path)}
        onChange={checked => setHandoff({ ...handoff, paths: checked ? [...handoff.paths, artifact.path] : handoff.paths.filter(path => path !== artifact.path) })} />)}
      <Button className="justify-self-end" type="submit" disabled={action.busy || !handoff.agent || !(handoff.summary.trim() || handoff.paths.length)}>发送交接</Button>
    </form>}
    {session.structured_chat && canCompose && <form className="grid gap-2" onSubmit={event => {
      event.preventDefault();
      send();
    }}>
      <div className="flex flex-wrap gap-2">
        <Select aria-label="续聊助手" value={choice.agent} disabled={action.busy || !!transfer}
          onChange={event => setSelection({ agent: event.target.value, model: "", effort: "" })}>
          <option value={session.agent}>{session.agent}</option>
          {recipients.map(agent => <option key={agent.id} value={agent.name}>{agent.name}</option>)}
        </Select>
        {models.length > 0 && <Select aria-label="续聊模型" disabled={action.busy || !!transfer}
          value={choice.model} onChange={event => setSelection({ ...choice, model: event.target.value })}>
          <option value="">使用助手当前配置</option>
          {choiceChecked && choice.model && !providerModels.includes(choice.model) &&
            <option value={choice.model} disabled>{choice.model}（不可用）</option>}
          {models.map(model => <option key={model} value={model}>{model}</option>)}
        </Select>}
        {efforts.length > 0 && <Select aria-label="续聊推理强度" disabled={action.busy || !!transfer}
          value={choice.effort} onChange={event => setSelection({ ...choice, effort: event.target.value })}>
          <option value="">默认强度</option>
          {choiceChecked && choice.effort && !providerEfforts.includes(choice.effort) &&
            <option disabled value={choice.effort}>{choice.effort}（不可用）</option>}
          {efforts.map(effort => <option key={effort} value={effort}>{effort}</option>)}
        </Select>}
      </div>
      {composing && <p className="text-xs text-muted-foreground">当前回复结束后可发送，模型和强度在下一条消息生效。</p>}
      {invalidChoice && <p className="text-xs text-muted-foreground">当前账号无法核实所选模型或强度，请重新选择。</p>}
      {transfer && <div role="group" aria-label="确认另开续聊" className="grid gap-2 rounded-node border border-input p-3">
        <p className="text-sm">另开会话将发送下方历史和待发送消息，附件不会随同发送。</p>
        <Select aria-label="续聊历史范围" value={transfer.full ? "full" : "summary"}
          onChange={event => setTransfer({ ...transfer, full: event.target.value === "full" })}>
          <option value="summary">可编辑摘要</option>
          <option value="full">全部可见对话</option>
        </Select>
        <Textarea aria-label="本次发送的历史" rows={5} value={transfer.full ? transfer.history : transfer.summary}
          readOnly={transfer.full} onChange={event => setTransfer({ ...transfer, summary: event.target.value })} />
        <Button type="button" size="sm" variant="secondary" className="justify-self-start" onClick={() => setTransfer(undefined)}>取消另开</Button>
      </div>}
      <Textarea aria-label="继续会话" rows={3} placeholder="发消息给助手" value={draft} onChange={event => setDraft(event.target.value)} />
      <div className="flex flex-wrap justify-end gap-2">
        {!transfer && (offerNew || session.state === "failed") && <Button type="button" variant="secondary"
          disabled={composing || action.busy || invalidChoice || !draft.trim()} onClick={prepareTransfer}>准备另开续聊</Button>}
        <Button type="submit" disabled={composing || action.busy || invalidChoice || !draft.trim()}><Send className="size-4" />{transfer ? "确认并发送" : "发送"}</Button>
      </div>
    </form>}
    {session.managed_by_coordination && !busy && !readOnly && <p className="text-sm text-muted-foreground">编排正在运行，结束后可继续发消息。</p>}
  </section>;
}
