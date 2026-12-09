import { useState } from "react";
import { Layers3 } from "lucide-react";
import { api } from "@/lib/api";
import type { Agent, Project, Session, Wave } from "@/lib/model";
import { Badge, Button, Select, Switch, Textarea } from "./ui/controls";
import { Notice, useAction } from "./shared";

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
  const waveAction = (wave: Wave, step: "advance" | "retry" | "cancel") => action.run(async () => {
    await api.waveAction(wave.wave_id, step);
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
        await api.createWave({ project_id: card.id, steward_agent: steward, auto_continue: automatic,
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
