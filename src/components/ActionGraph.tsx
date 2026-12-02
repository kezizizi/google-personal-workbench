import { useId, useState, type PointerEvent } from "react";
import { Bot, Check, GitBranch, Pencil, Plus, Trash2, UserRound } from "lucide-react";
import { stepStates, type Agent, type Graph, type Step } from "@/lib/model";
import { cn } from "@/lib/utils";
import { Badge, Button, Input, ScrollArea, Select } from "./ui/controls";
import { Notice } from "./shared";

const nodeWidth = 190, nodeHeight = 80, pitchX = 226, pitchY = 112;
const position = (step: Step) => ({ x: Math.round(step.x * .86), y: Math.round(step.y * .86) });
interface ActionGraphProps {
  graph: Graph; agents: Agent[]; selected: string[]; select: (ids: string[]) => void;
  save: (change: (graph: Graph) => Graph) => void; saving: boolean;
}
export function ActionGraph({ graph, agents, selected, select, save, saving }: ActionGraphProps) {
  const [active, setActive] = useState("");
  const [linkFrom, setLinkFrom] = useState("");
  const [box, setBox] = useState<{ x: number; y: number; toX: number; toY: number }>();
  const arrow = useId();
  const step = graph.nodes.find(node => node.id === active);
  const rm = (id: string) => {
    save(current => ({ ...current, allow_empty_graph: true, nodes: current.nodes.filter(node => node.id !== id),
      edges: current.edges.filter(edge => edge.from !== id && edge.to !== id) }));
    select(selected.filter(value => value !== id));
    setActive("");
  };
  const update = (delta: Partial<Step>) => save(current => ({ ...current,
    nodes: current.nodes.map(node => node.id === active ? { ...node, ...delta } : node) }));
  const add = (owner: Step["owner"]) => {
    const id = crypto.randomUUID();
    save(current => {
      const last = current.nodes.at(-1);
      const nextX = last ? last.x + pitchX / .86 : 28;
      const wrap = nextX > 900;
      const node: Step = { id, text: owner === "agent" ? "新助手步骤" : "新人工步骤", owner, status: "todo",
        blocker: "", agents: [], x: wrap ? 28 : nextX, y: (last?.y || 28) + (wrap ? pitchY / .86 : 0), w: nodeWidth };
      return { ...current, nodes: [...current.nodes, node] };
    });
    setActive(id);
  };
  const chooseNode = (node: Step, multi: boolean) => {
    if (linkFrom && linkFrom !== node.id) {
      save(current => ({ ...current, edges: [...current.edges, { id: crypto.randomUUID(), from: linkFrom, to: node.id, style: "arrow", label: "" }] }));
      setLinkFrom("");
    }
    setActive(node.id);
    select(multi ? selected.includes(node.id) ? selected.filter(id => id !== node.id) : [...selected, node.id] : [node.id]);
  };
  const cursor = (event: PointerEvent<HTMLDivElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    return { x: event.clientX - rect.left, y: event.clientY - rect.top };
  };
  const width = Math.max(0, ...graph.nodes.map(node => position(node).x + nodeWidth + 24));
  const height = Math.max(130, ...graph.nodes.map(node => position(node).y + nodeHeight + 24));
  return <section className="grid gap-4">
    <div className="rounded-panel bg-secondary p-3 sm:p-4">
      <header className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <p className="flex items-center gap-2 text-xs font-medium tabular-nums text-accent-foreground"><GitBranch className="size-4" />
          {graph.nodes.length} 步 · {graph.edges.length} 条关系 · {saving ? "正在保存" : "行动步骤"}</p>
        <div className="flex flex-wrap gap-1">
          <Button size="sm" variant="ghost" onClick={() => add("agent")}><Plus className="size-3" />助手步骤</Button>
          <Button size="sm" variant="ghost" onClick={() => add("human")}><Plus className="size-3" />人负责步</Button>
          <Button size="sm" variant="ghost" onClick={() => select(graph.nodes.filter(node => node.owner === "agent").map(node => node.id))}>选定助手步骤</Button>
          <Button size="sm" variant="ghost" disabled={graph.nodes.length < 2} onClick={() => save(current => ({ ...current,
            nodes: current.nodes.map((node, index) => ({ ...node, x: (24 + (index % 4) * pitchX) / .86, y: (24 + Math.floor(index / 4) * pitchY) / .86 })) }))}>自动排版</Button>
          {selected.length > 0 && <Button size="sm" onClick={() => document.getElementById("dispatch-panel")?.scrollIntoView({ block: "nearest" })}>仅派发选定步骤</Button>}
        </div>
      </header>
      {linkFrom && <Notice>选择另一个步骤建立依赖关系。</Notice>}
      {!graph.nodes.length && <Notice>暂无步骤。添加助手步骤或人负责步开始编排。</Notice>}
      {!!graph.nodes.length && <ScrollArea className="max-h-[60dvh] rounded-node">
        <div className="flow-graph relative min-w-full touch-pan-x" style={{ width, height }}
          onPointerDown={event => {
            if (event.target !== event.currentTarget || event.button !== 0 || event.pointerType === "touch") return;
            const { x, y } = cursor(event);
            event.currentTarget.setPointerCapture(event.pointerId);
            setBox({ x, y, toX: x, toY: y });
          }}
          onPointerMove={event => { if (box) { const { x, y } = cursor(event); setBox({ ...box, toX: x, toY: y }); } }}
          onPointerCancel={() => setBox(undefined)}
          onPointerUp={() => {
            if (!box) return;
            const left = Math.min(box.x, box.toX), right = Math.max(box.x, box.toX);
            const top = Math.min(box.y, box.toY), bottom = Math.max(box.y, box.toY);
            select(graph.nodes.filter(node => {
              const { x, y } = position(node);
              return x < right && x + nodeWidth > left && y < bottom && y + nodeHeight > top;
            }).map(node => node.id));
            setBox(undefined);
          }}>
          <svg className="pointer-events-none absolute inset-0 h-full w-full overflow-visible" aria-hidden="true">
            <defs><marker id={arrow} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="var(--accent-forest)" /></marker></defs>
            {graph.edges.map(edge => {
              const from = graph.nodes.find(node => node.id === edge.from), to = graph.nodes.find(node => node.id === edge.to);
              if (!from || !to) return null;
              const a = position(from), b = position(to);
              const right = b.x >= a.x;
              const x1 = a.x + (right ? nodeWidth : 0), x2 = b.x + (right ? 0 : nodeWidth);
              const y1 = a.y + nodeHeight / 2, y2 = b.y + nodeHeight / 2;
              const middle = (x1 + x2) / 2;
              const marker = `url(#${arrow})`;
              return <path key={edge.id} d={`M ${x1} ${y1} C ${middle} ${y1} ${middle} ${y2} ${x2} ${y2}`}
                fill="none" stroke="var(--accent-forest)" strokeWidth="1.5" opacity={selected.includes(edge.from) ? 1 : .48}
                strokeDasharray={edge.style === "dashed" ? "4 4" : undefined} markerEnd={edge.style === "line" ? undefined : marker}
                markerStart={edge.style === "bi_arrow" ? marker : undefined} />;
            })}
          </svg>
          {graph.nodes.map(node => {
            const { x, y } = position(node);
            return <Button key={node.id} aria-pressed={selected.includes(node.id)} variant="secondary"
              className={cn("absolute flex-col items-start gap-2 rounded-node bg-card p-3 text-left shadow-paper", selected.includes(node.id) && "ring-2 ring-ring",
                node.blocker && "border-l-4 border-destructive")}
              style={{ left: x, top: y, width: nodeWidth, height: nodeHeight }}
              onClick={event => chooseNode(node, event.shiftKey || event.ctrlKey || event.metaKey)}>
              <span className="flex w-full items-center justify-between gap-1">
                <Badge tone={node.status === "todo" ? "neutral" : "sage"}>{node.owner === "human" ? "人" : node.agents?.[0] || "助手"} · {stepStates[node.status]}</Badge>
                {node.blocker ? <Badge tone="clay">卡点</Badge> : node.status === "done" ? <Check className="size-3" /> : node.owner === "human" ? <UserRound className="size-3" /> : <Bot className="size-3" />}
              </span>
              <span className="w-full truncate font-medium">{node.text}</span>
            </Button>;
          })}
          {box && <div className="pointer-events-none absolute border border-ring bg-accent/50" style={{ left: Math.min(box.x, box.toX),
            top: Math.min(box.y, box.toY), width: Math.abs(box.toX - box.x), height: Math.abs(box.toY - box.y) }} />}
        </div>
      </ScrollArea>}
    </div>
    {step && <div className="flex flex-nowrap items-center gap-2 overflow-x-auto rounded-node bg-secondary p-3">
      <span className="flex shrink-0 items-center gap-1 text-xs font-semibold text-accent-foreground"><Pencil className="size-4" />编辑步骤</span>
      <Input className="min-w-36" key={step.id + step.text} aria-label="步骤标题" defaultValue={step.text}
        onKeyDown={event => { if (event.key === "Enter") event.currentTarget.blur(); }}
        onBlur={event => {
          const text = event.currentTarget.value.trim();
          if (!text) event.currentTarget.value = step.text;
          else if (text !== step.text) update({ text });
        }} />
      <Select className="shrink-0" aria-label="步骤负责人" value={step.owner} onChange={event => update({ owner: event.target.value as Step["owner"], agents: [] })}>
        <option value="human">人负责</option><option value="agent">助手负责</option>
      </Select>
      <Select className="shrink-0" aria-label="步骤状态" value={step.status} onChange={event => update({ status: event.target.value as Step["status"] })}>
        {Object.entries(stepStates).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </Select>
      {step.owner === "agent" && <Select className="shrink-0" value={step.agents?.[0] || ""} aria-label="负责助手" onChange={event => update({ agents: event.target.value ? [event.target.value] : [] })}>
        <option value="">选择助手</option>{agents.map(agent => <option key={agent.id} value={agent.name}>{agent.name}</option>)}
      </Select>}
      <Input className="min-w-28" key={step.id + step.blocker} defaultValue={step.blocker} aria-label="阻塞原因" placeholder="无卡点"
        onKeyDown={event => { if (event.key === "Enter") event.currentTarget.blur(); }}
        onBlur={event => { if (event.target.value.trim() !== step.blocker) update({ blocker: event.target.value.trim() }); }} />
      <Button size="sm" variant="ghost" aria-pressed={linkFrom === step.id} onClick={() => setLinkFrom(linkFrom === step.id ? "" : step.id)}>连线</Button>
      <Button size="icon" variant="ghost" aria-label="删除步骤" onClick={() => rm(step.id)}><Trash2 className="size-4" /></Button>
    </div>}
  </section>;
}
