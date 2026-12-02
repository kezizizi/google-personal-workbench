import { useState } from "react";
import { Terminal as TerminalIcon } from "lucide-react";

import { apiPost, resource } from "@/lib/api";
import { sessionStates, type Agent, type Project, type Session } from "@/lib/model";
import { Badge, Button, Input } from "./ui/controls";
import { Notice, useAction } from "./shared";

export function SessionBoard({ sessions, projects, agents, live, open, terminal, reload }: {
  sessions: Session[]; projects: Project[]; agents: Agent[]; live: boolean;
  open: (id: string) => void; terminal: (session: Session) => void; reload: () => Promise<void>;
}) {
  const active = sessions.filter(row => row.state === "running").length;
  const feedback = sessions.filter(row => row.state === "waiting_input" || row.state === "idle").length;
  return <section className="paper-panel grid gap-4">
    <header className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="section-title">助手实时看台</h2>
      <Badge tone={live ? "sage" : "amber"}>{live ? `${active} 个运行中 · ${feedback} 个待反馈` : "连接恢复中"}</Badge>
    </header>
    {!sessions.length && <div className="rounded-node bg-secondary p-4 text-sm text-slate">还没有助手会话。打开行动卡即可选择步骤派单。</div>}
    {sessions.slice(0, 8).map(session => <SessionTile key={session.session_id} session={session}
      project={projects.find(p => p.id === session.project_id)} agent={agents.find(item => item.name === session.agent || item.id === session.agent)}
      open={open} terminal={() => terminal(session)} reload={reload} />)}
  </section>;
}

function SessionTile({ session, project, agent, open, terminal, reload }: {
  session: Session; project?: Project; agent?: Agent; open: (id: string) => void; terminal: () => void; reload: () => Promise<void>;
}) {
  const [prompt, setPrompt] = useState("");
  const action = useAction();
  const resumable = !session.orphaned && session.state !== "running" && (
    (session.mode === "pty" && ["idle", "waiting_input"].includes(session.state)) ||
    !!(session.native_session_id && agent?.resume_args?.length));
  return <article className="grid gap-3 rounded-node bg-secondary p-4">
    <div className="flex flex-wrap items-center gap-2">
      <span className="text-[15px] font-semibold">{session.agent}</span>
      <Badge tone={session.state === "running" ? "sage" : session.state === "failed" ? "clay" : "neutral"}>{sessionStates[session.state] || session.state}</Badge>
      <span className="text-xs tabular-nums text-slate">第 {session.turn_index} 轮</span>
    </div>
    {project && <Button className="w-fit justify-start whitespace-normal text-left" variant="ghost" size="sm" onClick={() => open(project.id)}>{project.name}</Button>}
    {(session.error || session.last_summary) && <p className="line-clamp-3 whitespace-pre-wrap break-words text-sm text-slate">{session.error || session.last_summary}</p>}
    {!!session.artifacts?.length && <Badge tone="sage" className="w-fit">{session.artifacts.length} 个产物</Badge>}
    {action.error && <Notice error>{action.error}</Notice>}
    {resumable && <form className="flex gap-2" onSubmit={event => {
      event.preventDefault();
      void action.run(async () => {
        await apiPost(resource("sessions", session.session_id) + "/continue", { prompt: prompt.trim() });
        setPrompt("");
        await reload();
      });
    }}>
      <Input value={prompt} onChange={event => setPrompt(event.target.value)} aria-label="继续反馈" placeholder="在工作台原地发反馈继续…" required />
      <Button type="submit" size="sm" disabled={action.busy || !prompt.trim()}>发送反馈</Button>
    </form>}
    <Button variant="ghost" size="sm" className="justify-self-end" onClick={terminal}><TerminalIcon className="size-4" />展开终端</Button>
  </article>;
}
