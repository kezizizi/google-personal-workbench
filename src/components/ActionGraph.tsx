import { useEffect, useId, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { Bot, Check, GitBranch, Pencil, Plus, Trash2, UserRound } from "lucide-react";
import { stepStates, type Agent, type Graph, type Step } from "@/lib/model";
import { cn } from "@/lib/utils";
import { Badge, Button, Input, ScrollArea, Select, Textarea } from "./ui/controls";
import { Notice } from "./shared";

const baseWidth = 200, maxNodeWidth = 320, pitchX = 240, pitchY = 124;
const position = (step: Step) => ({ x: Math.round(step.x * .86), y: Math.round(step.y * .86) });
const nodeSize = (step: Step) => {
  const len = (step.text || "").length;
  const w = Math.min(maxNodeWidth, Math.max(baseWidth, 128 + len * 5));
  const charsPerLine = Math.max(12, Math.floor((w - 28) / 13));
  const textLines = Math.min(4, Math.max(1, Math.ceil(len / charsPerLine)));
  const h = Math.max(82, 48 + textLines * 20);
  return { w, h };
};

function directedLayers(nodes: string[], outgoing: Map<string, string[]>, incoming: Map<string, string[]>) {
  // Collapse cycles before assigning columns. Edges between those groups form a DAG.
  const finished: string[] = [];
  const seen = new Set<string>();
  for (const root of nodes) {
    const stack: [string, boolean][] = [[root, false]];
    while (stack.length) {
      const [id, expanded] = stack.pop()!;
      if (expanded) { finished.push(id); continue; }
      if (seen.has(id)) continue;
      seen.add(id);
      stack.push([id, true]);
      for (const next of outgoing.get(id) || []) stack.push([next, false]);
    }
  }
  const groups: string[][] = [];
  const groupOf = new Map<string, number>();
  for (const root of finished.reverse()) {
    if (groupOf.has(root)) continue;
    const group = groups.length;
    const members = [root];
    groupOf.set(root, group);
    for (const id of members) {
      for (const previous of incoming.get(id) || []) {
        if (groupOf.has(previous)) continue;
        groupOf.set(previous, group);
        members.push(previous);
      }
    }
    groups.push(members);
  }
  const layers = groups.map(() => 0);
  for (const [group, members] of groups.entries()) {
    for (const id of members) {
      for (const next of outgoing.get(id) || []) {
        const target = groupOf.get(next)!;
        if (target !== group) layers[target] = Math.max(layers[target], layers[group] + 1);
      }
    }
  }
  return new Map(nodes.map(id => [id, layers[groupOf.get(id)!]]));
}

function edgePath(a: { x: number; y: number }, sa: { w: number; h: number }, b: { x: number; y: number }, sb: { w: number; h: number }) {
  const cx1 = a.x + sa.w / 2, cy1 = a.y + sa.h / 2;
  const cx2 = b.x + sb.w / 2, cy2 = b.y + sb.h / 2;
  const dx = cx2 - cx1, dy = cy2 - cy1;
  if (Math.abs(dx) >= Math.abs(dy) * 0.65) {
    const right = dx >= 0;
    const x1 = a.x + (right ? sa.w + 2 : -2);
    const x2 = b.x + (right ? -2 : sb.w + 2);
    const mid = (x1 + x2) / 2;
    return `M ${x1} ${cy1} C ${mid} ${cy1} ${mid} ${cy2} ${x2} ${cy2}`;
  }
  const down = dy >= 0;
  const y1 = a.y + (down ? sa.h + 2 : -2);
  const y2 = b.y + (down ? -2 : sb.h + 2);
  const mid = (y1 + y2) / 2;
  return `M ${cx1} ${y1} C ${cx1} ${mid} ${cx2} ${mid} ${cx2} ${y2}`;
}

interface ActionGraphProps {
  graph: Graph; agents: Agent[]; selected: string[]; select: (ids: string[]) => void;
  save: (change: (graph: Graph) => Graph) => void; saving: boolean;
  dispatch: () => void;
}
export function ActionGraph({ graph, agents, selected, select, save, saving, dispatch }: ActionGraphProps) {
  const [active, setActive] = useState("");
  const [selectedEdge, setSelectedEdge] = useState("");
  const [linkFrom, setLinkFrom] = useState("");
  const [box, setBox] = useState<{ x: number; y: number; toX: number; toY: number }>();
  const [dragNode, setDragNode] = useState<{ id: string; startX: number; startY: number; origX: number; origY: number; x: number; y: number; moved: boolean }>();
  const [dragEdge, setDragEdge] = useState<{ fromId: string; fromX: number; fromY: number; toX: number; toY: number; hoverId?: string }>();
  const canvasWrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLDivElement>(null);
  const edgeCleanupRef = useRef<(() => void) | null>(null);
  const arrow = useId();
  const step = graph.nodes.find(node => node.id === active);

  useEffect(() => () => { edgeCleanupRef.current?.(); }, []);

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
        blocker: "", agents: [], x: wrap ? 28 : nextX, y: (last?.y || 28) + (wrap ? pitchY / .86 : 0), w: baseWidth };
      return { ...current, nodes: [...current.nodes, node] };
    });
    setActive(id);
  };
  const createEdge = (fromId: string, toId: string) => {
    if (!fromId || !toId || fromId === toId) return;
    save(current => {
      if (current.edges.some(e => e.from === fromId && e.to === toId)) return current;
      return { ...current, edges: [...current.edges, { id: crypto.randomUUID(), from: fromId, to: toId, style: "arrow", label: "" }] };
    });
  };
  const removeEdge = (id: string) => {
    save(current => ({ ...current, edges: current.edges.filter(edge => edge.id !== id) }));
    setSelectedEdge("");
  };
  const chooseNode = (node: Step, multi: boolean) => {
    if (linkFrom && linkFrom !== node.id) {
      createEdge(linkFrom, node.id);
      setLinkFrom("");
    }
    setSelectedEdge("");
    setActive(node.id);
    select(multi ? selected.includes(node.id) ? selected.filter(id => id !== node.id) : [...selected, node.id] : [node.id]);
  };
  const cursor = (event: ReactPointerEvent<HTMLDivElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    return { x: event.clientX - rect.left, y: event.clientY - rect.top };
  };
  const startPortDrag = (fromId: string, fromX: number, fromY: number, event: ReactPointerEvent<HTMLElement>) => {
    if (event.button !== 0 || event.pointerType === "touch") return;
    event.stopPropagation();
    event.preventDefault();
    const toCanvasCoords = (clientX: number, clientY: number) => {
      const rect = canvasRef.current?.getBoundingClientRect();
      return rect ? { x: clientX - rect.left, y: clientY - rect.top } : { x: fromX, y: fromY };
    };
    const hitNodeId = (clientX: number, clientY: number) => {
      for (const el of document.elementsFromPoint(clientX, clientY)) {
        if (el instanceof HTMLElement && el.dataset.stepNode && el.dataset.stepNode !== fromId) {
          return el.dataset.stepNode;
        }
      }
      return undefined;
    };
    const initial = toCanvasCoords(event.clientX, event.clientY);
    setDragEdge({ fromId, fromX, fromY, toX: initial.x, toY: initial.y });

    const cleanup = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onCancel);
      edgeCleanupRef.current = null;
    };
    const onMove = (moveEvent: PointerEvent) => {
      const pt = toCanvasCoords(moveEvent.clientX, moveEvent.clientY);
      const hoverId = hitNodeId(moveEvent.clientX, moveEvent.clientY);
      setDragEdge({ fromId, fromX, fromY, toX: pt.x, toY: pt.y, hoverId });
    };
    const onUp = (upEvent: PointerEvent) => {
      cleanup();
      const targetId = hitNodeId(upEvent.clientX, upEvent.clientY);
      setDragEdge(undefined);
      if (targetId) createEdge(fromId, targetId);
    };
    const onCancel = () => {
      cleanup();
      setDragEdge(undefined);
    };
    edgeCleanupRef.current?.();
    edgeCleanupRef.current = cleanup;
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onCancel);
  };

  const displayPos = (step: Step) => dragNode?.id === step.id ? { x: dragNode.x, y: dragNode.y } : position(step);
  const width = Math.max(0, ...graph.nodes.map(node => displayPos(node).x + nodeSize(node).w + 28));
  const height = Math.max(340, ...graph.nodes.map(node => displayPos(node).y + nodeSize(node).h + 40));

  const autoLayout = () => {
    const availW = canvasWrapRef.current?.clientWidth || 760;
    const sizes = new Map(Array.from(canvasRef.current?.querySelectorAll<HTMLElement>("[data-step-node]") || [])
      .map(element => [element.dataset.stepNode, { w: element.offsetWidth, h: element.offsetHeight }]));
    save(current => {
      const nodesById = new Map(current.nodes.map(n => [n.id, n]));
      const size = (id: string) => sizes.get(id) || nodeSize(nodesById.get(id)!);
      const gap = 32;
      const undirected = new Map<string, string[]>();
      const outEdges = new Map<string, string[]>();
      const incoming = new Map<string, string[]>();
      for (const n of current.nodes) {
        undirected.set(n.id, []);
        outEdges.set(n.id, []);
        incoming.set(n.id, []);
      }
      for (const e of current.edges) {
        if (!nodesById.has(e.from) || !nodesById.has(e.to)) continue;
        undirected.get(e.from)!.push(e.to);
        undirected.get(e.to)!.push(e.from);
        if (e.style === "line" || e.style === "bi_arrow") continue;
        outEdges.get(e.from)!.push(e.to);
        incoming.get(e.to)!.push(e.from);
      }
      const visited = new Set<string>();
      const components: string[][] = [];
      for (const n of current.nodes) {
        if (visited.has(n.id)) continue;
        const comp: string[] = [];
        const stack = [n.id];
        visited.add(n.id);
        while (stack.length) {
          const cur = stack.pop()!;
          comp.push(cur);
          for (const nb of undirected.get(cur) || []) {
            if (!visited.has(nb)) { visited.add(nb); stack.push(nb); }
          }
        }
        components.push(comp);
      }
      const connected = components.filter(c => c.length > 1 || (outEdges.get(c[0])?.length || 0) > 0);
      const isolated = components.filter(c => c.length === 1 && (outEdges.get(c[0])?.length || 0) === 0).flat();
      const placed = new Map<string, { x: number; y: number }>();
      let curY = 24;

      for (const comp of connected) {
        const layer = directedLayers(comp, outEdges, incoming);
        const byLayer = new Map<number, string[]>();
        for (const id of comp) {
          const l = layer.get(id) || 0;
          const bucket = byLayer.get(l) || [];
          bucket.push(id);
          byLayer.set(l, bucket);
        }
        let maxY = curY;
        let x = 24;
        for (const [, ids] of [...byLayer].sort(([a], [b]) => a - b)) {
          let y = curY;
          for (const id of ids) {
            placed.set(id, { x, y });
            y += size(id).h + gap;
          }
          maxY = Math.max(maxY, y);
          x += Math.max(...ids.map(id => size(id).w)) + gap;
        }
        curY = maxY + gap;
      }

      if (isolated.length) {
        let x = 24;
        let rowHeight = 0;
        for (const id of isolated) {
          const { w, h } = size(id);
          if (x > 24 && x + w + 24 > availW) {
            x = 24;
            curY += rowHeight + gap;
            rowHeight = 0;
          }
          placed.set(id, { x, y: curY });
          x += w + gap;
          rowHeight = Math.max(rowHeight, h);
        }
      }

      return {
        ...current,
        nodes: current.nodes.map(node => {
          const pos = placed.get(node.id);
          return pos ? { ...node, x: Math.round(pos.x / .86), y: Math.round(pos.y / .86) } : node;
        }),
      };
    });
  };

  return <section className="grid gap-4">
    <div className="rounded-panel bg-secondary p-3 sm:p-4">
      <header className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <p className="flex items-center gap-2 text-xs font-medium tabular-nums text-accent-foreground"><GitBranch className="size-4" />
          {graph.nodes.length} 步 · {graph.edges.length} 条关系 · {saving ? "正在保存" : "行动步骤"}</p>
        <div className="flex flex-wrap gap-1">
          <Button size="sm" variant="ghost" onClick={() => add("agent")}><Plus className="size-3" />助手步骤</Button>
          <Button size="sm" variant="ghost" onClick={() => add("human")}><Plus className="size-3" />人负责步</Button>
          <Button size="sm" variant="ghost" onClick={() => select(graph.nodes.filter(node => node.owner === "agent").map(node => node.id))}>选定助手步骤</Button>
          <Button size="sm" variant="ghost" disabled={graph.nodes.length < 2} onClick={autoLayout}>自动排版</Button>
          {selected.length > 0 && <Button size="sm" onClick={dispatch}>仅派发选定步骤</Button>}
        </div>
      </header>
      {linkFrom && <Notice>选择另一个步骤建立依赖关系，或直接从步骤边缘圆点拖到目标步骤。</Notice>}
      {!graph.nodes.length && <Notice>暂无步骤。添加助手步骤或人负责步开始编排。</Notice>}
      {!!graph.nodes.length && <div ref={canvasWrapRef}><ScrollArea className="max-h-[75dvh] rounded-node">
        <div ref={canvasRef} className="flow-graph relative min-h-[340px] min-w-full select-none touch-pan-x" style={{ width, height }}
          onPointerDown={event => {
            if (event.target !== event.currentTarget || event.button !== 0 || event.pointerType === "touch") return;
            event.preventDefault();
            setSelectedEdge("");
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
              const { w, h } = nodeSize(node);
              return x < right && x + w > left && y < bottom && y + h > top;
            }).map(node => node.id));
            setBox(undefined);
          }}>
          {graph.nodes.map(node => {
            const { x, y } = displayPos(node);
            const { w, h } = nodeSize(node);
            const isEdgeHover = dragEdge?.hoverId === node.id;
            return <button key={node.id} type="button" data-step-node={node.id} aria-pressed={selected.includes(node.id)}
              className={cn("group absolute flex cursor-grab select-none flex-col items-start gap-1.5 rounded-node border border-[var(--border-hairline)] bg-card p-3 text-left shadow-paper transition-all hover:shadow-paper-hover active:cursor-grabbing",
                node.status === "done" && "opacity-50 hover:opacity-80",
                selected.includes(node.id) && "ring-2 ring-ring",
                isEdgeHover && "ring-2 ring-primary bg-accent/30",
                node.blocker && "border-l-4 border-destructive")}
              style={{ left: x, top: y, width: w, minHeight: h }}
              onPointerDown={event => {
                if (event.button !== 0 || event.pointerType === "touch") return;
                event.stopPropagation();
                event.currentTarget.setPointerCapture(event.pointerId);
                const pos = position(node);
                setDragNode({ id: node.id, startX: event.clientX, startY: event.clientY, origX: pos.x, origY: pos.y, x: pos.x, y: pos.y, moved: false });
              }}
              onPointerMove={event => {
                if (!dragNode || dragNode.id !== node.id) return;
                const dx = event.clientX - dragNode.startX;
                const dy = event.clientY - dragNode.startY;
                const moved = dragNode.moved || Math.hypot(dx, dy) > 4;
                setDragNode({ ...dragNode, x: Math.max(8, dragNode.origX + dx), y: Math.max(8, dragNode.origY + dy), moved });
              }}
              onPointerUp={event => {
                if (!dragNode || dragNode.id !== node.id) return;
                const current = dragNode;
                setDragNode(undefined);
                if (current.moved) {
                  const nx = Math.round(current.x / .86);
                  const ny = Math.round(current.y / .86);
                  save(g => ({ ...g, nodes: g.nodes.map(item => item.id === node.id ? { ...item, x: nx, y: ny, w } : item) }));
                } else {
                  chooseNode(node, event.shiftKey || event.ctrlKey || event.metaKey);
                }
              }}
              onClick={event => {
                if (event.detail === 0) chooseNode(node, event.shiftKey || event.ctrlKey || event.metaKey);
              }}>
              <span className="flex w-full items-center justify-between gap-1">
                <Badge tone={node.status === "todo" ? "neutral" : "sage"}>{node.owner === "human" ? "人" : node.agents?.[0] || "助手"} · {stepStates[node.status]}</Badge>
                {node.blocker ? <Badge tone="clay">卡点</Badge> : node.status === "done" ? <Check className="size-3" /> : node.owner === "human" ? <UserRound className="size-3" /> : <Bot className="size-3" />}
              </span>
              <span className="line-clamp-4 w-full whitespace-normal break-words text-xs font-medium leading-relaxed">{node.text}</span>
              <span data-port="top" title="拖到其他步骤完成连线"
                onPointerDown={e => startPortDrag(node.id, x + w / 2, y, e)}
                className="absolute -top-1.5 left-1/2 z-20 size-3 -translate-x-1/2 cursor-crosshair rounded-pill border border-primary bg-card opacity-0 shadow-paper transition-all group-hover:opacity-100 hover:scale-125 hover:bg-primary" />
              <span data-port="right" title="拖到其他步骤完成连线"
                onPointerDown={e => startPortDrag(node.id, x + w, y + h / 2, e)}
                className="absolute -right-1.5 top-1/2 z-20 size-3 -translate-y-1/2 cursor-crosshair rounded-pill border border-primary bg-card opacity-0 shadow-paper transition-all group-hover:opacity-100 hover:scale-125 hover:bg-primary" />
              <span data-port="bottom" title="拖到其他步骤完成连线"
                onPointerDown={e => startPortDrag(node.id, x + w / 2, y + h, e)}
                className="absolute -bottom-1.5 left-1/2 z-20 size-3 -translate-x-1/2 cursor-crosshair rounded-pill border border-primary bg-card opacity-0 shadow-paper transition-all group-hover:opacity-100 hover:scale-125 hover:bg-primary" />
              <span data-port="left" title="拖到其他步骤完成连线"
                onPointerDown={e => startPortDrag(node.id, x, y + h / 2, e)}
                className="absolute -left-1.5 top-1/2 z-20 size-3 -translate-y-1/2 cursor-crosshair rounded-pill border border-primary bg-card opacity-0 shadow-paper transition-all group-hover:opacity-100 hover:scale-125 hover:bg-primary" />
            </button>;
          })}
          <svg className="pointer-events-none absolute inset-0 z-10 h-full w-full overflow-visible" aria-hidden="true">
            <defs><marker id={arrow} viewBox="0 0 10 10" refX="7" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="var(--accent-forest)" /></marker></defs>
            {graph.edges.map(edge => {
              const from = graph.nodes.find(node => node.id === edge.from), to = graph.nodes.find(node => node.id === edge.to);
              if (!from || !to) return null;
              const a = displayPos(from), b = displayPos(to);
              const sa = nodeSize(from), sb = nodeSize(to);
              const d = edgePath(a, sa, b, sb);
              const isSelected = selectedEdge === edge.id;
              const marker = `url(#${arrow})`;
              return <g key={edge.id}>
                <path d={d} fill="none" stroke="transparent" strokeWidth="14" className="pointer-events-auto cursor-pointer"
                  onPointerDown={e => e.stopPropagation()}
                  onClick={e => { e.stopPropagation(); setSelectedEdge(edge.id); setActive(""); }} />
                <path d={d}
                  fill="none"
                  stroke={isSelected ? "var(--accent-clay)" : "var(--accent-forest)"}
                  strokeWidth={isSelected ? "2.5" : "1.75"}
                  opacity={isSelected || selected.includes(edge.from) || selected.includes(edge.to) ? 1 : .68}
                  strokeDasharray={edge.style === "dashed" ? "4 4" : undefined}
                  markerEnd={edge.style === "line" ? undefined : marker}
                  markerStart={edge.style === "bi_arrow" ? marker : undefined} />
              </g>;
            })}
            {dragEdge && <path d={`M ${dragEdge.fromX} ${dragEdge.fromY} C ${(dragEdge.fromX + dragEdge.toX) / 2} ${dragEdge.fromY} ${(dragEdge.fromX + dragEdge.toX) / 2} ${dragEdge.toY} ${dragEdge.toX} ${dragEdge.toY}`}
              fill="none" stroke="var(--accent-forest)" strokeWidth="2" strokeDasharray="5 4" markerEnd={`url(#${arrow})`} />}
          </svg>
          {box && <div className="pointer-events-none absolute z-30 border border-ring bg-accent/50" style={{ left: Math.min(box.x, box.toX),
            top: Math.min(box.y, box.toY), width: Math.abs(box.toX - box.x), height: Math.abs(box.toY - box.y) }} />}
        </div>
      </ScrollArea></div>}
    </div>
    {(() => {
      const edge = graph.edges.find(e => e.id === selectedEdge);
      if (!edge) return null;
      const fromText = graph.nodes.find(n => n.id === edge.from)?.text || "步骤";
      const toText = graph.nodes.find(n => n.id === edge.to)?.text || "步骤";
      return <div className="flex flex-wrap items-center justify-between gap-2 rounded-node bg-secondary p-3 text-xs">
        <span className="font-medium text-foreground">已选连线 · {fromText} → {toText}</span>
        <div className="flex items-center gap-1.5">
          <Button size="sm" variant="ghost" onClick={() => setSelectedEdge("")}>取消选择</Button>
          <Button size="sm" variant="secondary" onClick={() => removeEdge(edge.id)}><Trash2 className="size-3.5 text-clay" />删除连线</Button>
        </div>
      </div>;
    })()}
    {step && <div className="flex flex-wrap items-center gap-2 rounded-node bg-secondary p-3">
      <span className="flex shrink-0 items-center gap-1 text-xs font-semibold text-accent-foreground"><Pencil className="size-4" />编辑步骤</span>
      <Textarea className="w-full basis-full [field-sizing:content]" rows={3} style={{ minHeight: "6rem" }}
        key={step.id + step.text} aria-label="步骤内容" defaultValue={step.text}
        onKeyDown={event => { if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) event.currentTarget.blur(); }}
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
        <option value="">选择助手</option>
        {step.agents?.[0] && !agents.some(agent => agent.name === step.agents?.[0]) && <option disabled value={step.agents[0]}>{step.agents[0]} · 原指派</option>}
        {agents.map(agent => <option key={agent.id} value={agent.name}>{agent.name}</option>)}
      </Select>}
      <Input className="min-w-28" key={step.id + step.blocker} defaultValue={step.blocker} aria-label="阻塞原因" placeholder="无卡点"
        onKeyDown={event => { if (event.key === "Enter") event.currentTarget.blur(); }}
        onBlur={event => { if (event.target.value.trim() !== step.blocker) update({ blocker: event.target.value.trim() }); }} />
      <Button size="sm" variant="ghost" aria-pressed={linkFrom === step.id} onClick={() => setLinkFrom(linkFrom === step.id ? "" : step.id)}>连线</Button>
      <Button size="icon" variant="ghost" aria-label="删除步骤" onClick={() => rm(step.id)}><Trash2 className="size-4" /></Button>
    </div>}
  </section>;
}
