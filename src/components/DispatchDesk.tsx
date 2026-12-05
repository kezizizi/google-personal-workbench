import { useState } from "react";
import { Archive, ArrowUpRight, ChevronDown, ChevronRight, Folder, MessagesSquare } from "lucide-react";
import { cardStates, closedCardStates, sessionStates, type Agent, type Project, type Session } from "@/lib/model";
import { coordinationStates, SessionChat } from "./SessionChat";
import { Badge, Button } from "./ui/controls";

type Workspace = { id: string; name: string; card?: Project; sessions: Session[]; archived: boolean };

function groupWorkspaces(projects: Project[], deletedCardIds: string[], sessions: Session[]) {
  const workspaces = new Map<string, Workspace>(projects.map(card => [card.id, {
    id: card.id, name: card.name, card, sessions: [], archived: closedCardStates.includes(card.status),
  }]));
  for (const session of sessions) {
    const id = session.project_id;
    if (!id) continue;
    let workspace = workspaces.get(id);
    if (!workspace) {
      workspace = { id, name: session.project_name || id, sessions: [], archived: true };
      workspaces.set(id, workspace);
    } else if (!workspace.card && workspace.name === id && session.project_name) {
      workspace.name = session.project_name;
    }
    workspace.sessions.push(session);
  }
  for (const id of deletedCardIds) {
    if (!workspaces.has(id)) workspaces.set(id, { id, name: id, sessions: [], archived: true });
  }
  return workspaces;
}

export function DispatchDesk({ projects, deletedCardIds, sessions, agents, cardId, sessionId, open, openCard, terminal, reload }: {
  projects: Project[]; deletedCardIds: string[]; sessions: Session[]; agents: Agent[]; cardId: string; sessionId: string;
  open: (cardId: string, sessionId?: string) => void;
  openCard: (cardId: string, dispatch?: boolean) => void; terminal: (session: Session) => void; reload: () => Promise<void>;
}) {
  const [showArchive, setShowArchive] = useState(false);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const workspaces = groupWorkspaces(projects, deletedCardIds, sessions);
  const requested = workspaces.get(cardId);
  const archive = showArchive || !!requested?.archived;
  const visible = [...workspaces.values()].filter(workspace => workspace.archived === archive);
  const workspace = (requested?.archived === archive ? requested : undefined)
    || visible.find(item => item.sessions.length > 0) || visible[0];
  const conversations = workspace?.sessions || [];
  const current = conversations.find(session => session.session_id === sessionId)
    || conversations.find(session => session.coordination_id)
    || conversations.find(session => !session.replaced_by);
  const card = workspace?.card;

  function toggleArchive() {
    setShowArchive(!archive);
    if (archive && requested?.archived) open("");
  }

  function sessionButton(session: Session, id: string, historical = false) {
    const selected = current?.session_id === session.session_id;
    return <Button key={session.session_id} size="sm" aria-pressed={selected} variant={selected ? "secondary" : "ghost"}
      className="h-auto w-full min-w-0 flex-wrap justify-between gap-1 px-2 py-1.5 text-left"
      onClick={() => open(id, session.session_id)}>
      <span>{session.agent} <span className="text-xs text-muted-foreground">
        {historical ? `第 ${session.attempt} 次尝试` : session.coordination_id ? "编排" : "执行"}
      </span></span>
      <Badge>{(session.coordination_state && coordinationStates[session.coordination_state]) || sessionStates[session.state] || "状态未知"}</Badge>
    </Button>;
  }

  return <section className="grid min-w-0 gap-4" aria-label="派单工作台">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="flex items-center gap-2 text-xl font-semibold"><MessagesSquare className="size-5 text-primary" />派单工作台</h1>
      {card && !archive && <Button variant="secondary" size="sm" onClick={() => openCard(card.id, true)}>回行动卡派单<ArrowUpRight className="size-4" /></Button>}
    </header>
    <div className="grid min-w-0 items-start gap-4 lg:grid-cols-[280px_minmax(0,1fr)]">
      <aside className="flex min-w-0 flex-col rounded-node border border-input bg-card lg:min-h-[60vh]" aria-label="工作区列表">
        <h2 className="px-3 pt-3 text-xs font-semibold text-muted-foreground">{archive ? "已归档工作区" : "工作区"}</h2>
        <div className="grid max-h-[36vh] min-w-0 content-start gap-1 overflow-auto p-2 lg:max-h-[67vh]">
          {visible.map(item => {
            const selected = workspace?.id === item.id;
            const isOpen = expanded[item.id] ?? selected;
            return <div key={item.id} className="min-w-0">
              <Button variant={selected ? "secondary" : "ghost"} size="sm" aria-expanded={isOpen}
                className="h-auto w-full justify-start px-2 py-2 text-left"
                onClick={() => {
                  if (!selected || !isOpen) open(item.id);
                  setExpanded(previous => ({ ...previous, [item.id]: !selected || !isOpen }));
                }}>
                {isOpen ? <ChevronDown className="size-4 shrink-0" /> : <ChevronRight className="size-4 shrink-0" />}
                <Folder className="size-4 shrink-0 text-muted-foreground" />
                <span className="min-w-0 flex-1 truncate" title={item.name}>{item.name}</span>
                {archive && <span className="shrink-0 text-xs text-muted-foreground">{item.card ? cardStates[item.card.status] : "卡片已删除"}</span>}
              </Button>
              {isOpen && <div className="ml-4 mt-1 grid gap-1 border-l border-input pl-2" aria-label={`${item.name}的会话`}>
                {item.sessions.filter(session => !session.replaced_by).map(session => {
                  const attempts = item.sessions.filter(attempt => attempt.replaced_by === session.session_id);
                  return <div key={session.session_id} className="min-w-0">
                    {sessionButton(session, item.id)}
                    {!!attempts.length && <details key={current?.session_id}
                      open={attempts.some(attempt => attempt.session_id === current?.session_id) || undefined} className="ml-2">
                      <summary className="cursor-pointer px-1 py-1 text-xs text-muted-foreground">重试记录（{attempts.length}）</summary>
                      <p className="px-1 py-1 text-xs text-muted-foreground">当前为第 {session.attempt} 次尝试，以下是此前的会话。</p>
                      {attempts.map(attempt => sessionButton(attempt, item.id, true))}
                    </details>}
                  </div>;
                })}
                {!item.sessions.length && <p className="px-2 py-2 text-xs text-muted-foreground">暂无助手会话</p>}
              </div>}
            </div>;
          })}
          {!visible.length && <p className="p-2 text-sm text-muted-foreground">{archive ? "暂无已归档工作区" : "暂无工作区"}</p>}
        </div>
        <footer className="mt-auto border-t border-input p-2">
          <Button variant="ghost" size="sm" aria-pressed={archive} onClick={toggleArchive}>
            <Archive className="size-4" />{archive ? "返回工作区" : "已归档工作区"}
          </Button>
        </footer>
      </aside>
      {current && workspace ? <SessionChat key={current.session_id} session={current} terminal={() => terminal(current)} reload={reload}
        agents={agents} openChat={session => open(workspace.id, session.session_id)} openSession={id => open(workspace.id, id)}
        readOnly={archive || !!current.replaced_by}
        stepNames={Object.fromEntries((card?.action_graph?.nodes || []).map(node => [node.id, node.text]))} />
        : <div className="rounded-node border border-input p-6 text-sm text-muted-foreground">
          {archive ? "没有可查看的会话。" : workspace ? "派单后，会话会显示在这里。" : "创建行动卡后即可发起派单。"}
        </div>}
    </div>
  </section>;
}
