import { baseWidth, directedLayers, edgePath, nodeSize, pitchX, pitchY, position } from "@/lib/actionGraphLayout";
import { useEffect, useId, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { Maximize2, Minimize2, Plus, Trash2, UserRound } from "lucide-react";
import { stepStates, type Agent, type Graph, type Step } from "@/lib/model";
import { cn } from "@/lib/utils";
import { matchAssistantIcon, NextStatusBadge } from "./NextBoardStatus";
import { NextSelect } from "./NextSelect";

interface NextActionGraphProps {
  graph: Graph;
  agents: Agent[];
  selected: string[];
  select: (ids: string[]) => void;
  save: (change: (graph: Graph) => Graph) => void;
  saving: boolean;
  dispatch: () => void;
  fullscreen: boolean;
  onToggleFullscreen: () => void;
  tabsSlot?: React.ReactNode;
}

function StepOwnerTag({ owner, agents }: { owner: Step["owner"]; agents?: string[] }) {
  if (owner === "agent" && agents?.length) {
    const matched = agents.map((name) => matchAssistantIcon(name)).find(Boolean);
    if (matched) {
      return (
        <span className="next-step-owner-tag">
          <span className="next-avatar-circle">
            <img src={matched.src} alt={matched.label} className={matched.boosted ? "is-boosted" : undefined} />
          </span>
          <span>{matched.label}</span>
        </span>
      );
    }
    return (
      <span className="next-step-owner-tag">
        <span className="next-avatar-circle">
          <UserRound className="size-3.5" aria-hidden="true" />
        </span>
        <span>{agents[0]}</span>
      </span>
    );
  }
  return (
    <span className="next-step-owner-tag">
      <span className="next-avatar-circle">
        <UserRound className="size-3.5" aria-hidden="true" />
      </span>
      <span>{owner === "agent" ? "助手负责" : "人负责"}</span>
    </span>
  );
}

export function NextActionGraph({
  graph,
  agents,
  selected,
  select,
  save,
  saving,
  dispatch,
  fullscreen,
  onToggleFullscreen,
  tabsSlot,
}: NextActionGraphProps) {
  const [active, setActive] = useState("");
  const [selectedEdge, setSelectedEdge] = useState("");
  const [linkFrom, setLinkFrom] = useState("");
  const [box, setBox] = useState<{ x: number; y: number; toX: number; toY: number }>();
  const [dragNode, setDragNode] = useState<{
    id: string;
    startX: number;
    startY: number;
    origX: number;
    origY: number;
    x: number;
    y: number;
    moved: boolean;
  }>();
  const [dragEdge, setDragEdge] = useState<{
    fromId: string;
    fromX: number;
    fromY: number;
    toX: number;
    toY: number;
    hoverId?: string;
  }>();
  const canvasWrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLDivElement>(null);
  const edgeCleanupRef = useRef<(() => void) | null>(null);
  const arrowId = useId();
  const layoutDisabledId = useId();
  const step = graph.nodes.find((node) => node.id === active);

  useEffect(() => () => { edgeCleanupRef.current?.(); }, []);

  const rm = (id: string) => {
    save((current) => ({
      ...current,
      allow_empty_graph: true,
      nodes: current.nodes.filter((node) => node.id !== id),
      edges: current.edges.filter((edge) => edge.from !== id && edge.to !== id),
    }));
    select(selected.filter((value) => value !== id));
    setActive("");
  };

  const update = (delta: Partial<Step>) =>
    save((current) => ({
      ...current,
      nodes: current.nodes.map((node) => (node.id === active ? { ...node, ...delta } : node)),
    }));

  const add = () => {
    const id = crypto.randomUUID();
    save((current) => {
      const last = current.nodes.at(-1);
      const nextX = last ? last.x + pitchX / 0.86 : 28;
      const wrap = nextX > 900;
      const node: Step = {
        id,
        text: "新步骤",
        owner: "agent",
        status: "todo",
        blocker: "",
        agents: [],
        x: wrap ? 28 : nextX,
        y: (last?.y || 28) + (wrap ? pitchY / 0.86 : 0),
        w: baseWidth,
      };
      return { ...current, nodes: [...current.nodes, node] };
    });
    setActive(id);
    select([id]);
  };

  const createEdge = (fromId: string, toId: string) => {
    if (!fromId || !toId || fromId === toId) return;
    save((current) => {
      if (current.edges.some((e) => e.from === fromId && e.to === toId)) return current;
      return {
        ...current,
        edges: [...current.edges, { id: crypto.randomUUID(), from: fromId, to: toId, style: "arrow", label: "" }],
      };
    });
  };

  const removeEdge = (id: string) => {
    save((current) => ({ ...current, edges: current.edges.filter((edge) => edge.id !== id) }));
    setSelectedEdge("");
  };

  const chooseNode = (node: Step, multi: boolean) => {
    if (linkFrom && linkFrom !== node.id) {
      createEdge(linkFrom, node.id);
      setLinkFrom("");
    }
    setSelectedEdge("");
    setActive(node.id);
    select(
      multi
        ? selected.includes(node.id)
          ? selected.filter((id) => id !== node.id)
          : [...selected, node.id]
        : [node.id],
    );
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

  const displayPos = (node: Step) => (dragNode?.id === node.id ? { x: dragNode.x, y: dragNode.y } : position(node));
  const width = Math.max(620, ...graph.nodes.map((node) => displayPos(node).x + nodeSize(node).w + 28));
  const height = Math.max(220, ...graph.nodes.map((node) => displayPos(node).y + nodeSize(node).h + 36));

  const autoLayout = () => {
    const availW = canvasWrapRef.current?.clientWidth || 760;
    const sizes = new Map(
      Array.from(canvasRef.current?.querySelectorAll<HTMLElement>("[data-step-node]") || []).map((el) => [
        el.dataset.stepNode,
        { w: el.offsetWidth, h: el.offsetHeight },
      ]),
    );
    save((current) => {
      const nodesById = new Map(current.nodes.map((n) => [n.id, n]));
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
            if (!visited.has(nb)) {
              visited.add(nb);
              stack.push(nb);
            }
          }
        }
        components.push(comp);
      }
      const connected = components.filter((c) => c.length > 1 || (outEdges.get(c[0])?.length || 0) > 0);
      const isolated = components.filter((c) => c.length === 1 && (outEdges.get(c[0])?.length || 0) === 0).flat();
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
          x += Math.max(...ids.map((id) => size(id).w)) + gap;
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
        nodes: current.nodes.map((node) => {
          const pos = placed.get(node.id);
          return pos ? { ...node, x: Math.round(pos.x / 0.86), y: Math.round(pos.y / 0.86) } : node;
        }),
      };
    });
  };

  const layoutDisabled = graph.nodes.length < 2;

  return (
    <>
      <div className="next-graph-header-bar">
        {tabsSlot}
        <div className="next-graph-toolbar">
          <button type="button" data-feature="CARD-04.01" className="next-btn next-btn-secondary next-btn-sm" onClick={add}>
            <Plus className="size-3.5" aria-hidden="true" />
            <span>新建步骤</span>
          </button>
          <button
            type="button"
            data-feature="CARD-04.02"
            className="next-btn next-btn-secondary next-btn-sm"
            onClick={() => select(graph.nodes.filter((node) => node.owner === "agent").map((node) => node.id))}
          >
            选定助手步骤
          </button>
          <button
            type="button"
            data-feature="CARD-04.03"
            className="next-btn next-btn-secondary next-btn-sm"
            disabled={layoutDisabled}
            aria-describedby={layoutDisabled ? layoutDisabledId : undefined}
            onClick={autoLayout}
          >
            自动排版
          </button>
          {layoutDisabled && (
            <span id={layoutDisabledId} className="next-disabled-reason">
              至少 2 个步骤才能排版
            </span>
          )}
          {selected.length > 0 && (
            <button type="button" data-feature="CARD-04.04" className="next-btn next-btn-secondary next-btn-sm" onClick={dispatch}>
              仅派发选定步骤 ({selected.length})
            </button>
          )}
          <button
            type="button"
            className="next-btn next-btn-secondary next-btn-sm"
            aria-pressed={fullscreen}
            onClick={onToggleFullscreen}
          >
            {fullscreen ? <Minimize2 className="size-3.5" aria-hidden="true" /> : <Maximize2 className="size-3.5" aria-hidden="true" />}
            <span>{fullscreen ? "退出全屏" : "全屏"}</span>
          </button>
        </div>
      </div>

      <h2 id="next-graph-sec-title" className="sr-only">
        行动图画布
      </h2>

      <div id="next-panel-graph" role="tabpanel" aria-labelledby="next-tab-graph" className="grid gap-2">
        {saving && <span className="next-muted-xs">正在保存行动图…</span>}
        {linkFrom && (
          <p className="next-muted-xs" role="status">
            选择另一个步骤建立依赖关系，或直接从步骤边缘圆点拖到目标步骤。
          </p>
        )}
        {!graph.nodes.length ? (
          <div className="next-graph-canvas-scroll" tabIndex={0} aria-label="行动图画布">
            <div className="next-graph-canvas flex items-center justify-center p-6">
              <p className="next-muted-xs">暂无步骤，点击上方「新建步骤」开始拆解。</p>
            </div>
          </div>
        ) : (
          <>
            <span className="next-graph-mobile-hint">左右滑动查看完整行动图</span>
            <div ref={canvasWrapRef} className="next-graph-canvas-scroll" tabIndex={0} aria-label="行动图画布">
              <div
                ref={canvasRef}
                data-feature="CARD-04.05"
                className="next-graph-canvas"
                style={{ width, height }}
                onPointerDown={(event) => {
                  if (event.target !== event.currentTarget || event.button !== 0 || event.pointerType === "touch") return;
                  event.preventDefault();
                  setSelectedEdge("");
                  const { x, y } = cursor(event);
                  event.currentTarget.setPointerCapture(event.pointerId);
                  setBox({ x, y, toX: x, toY: y });
                }}
                onPointerMove={(event) => {
                  if (box) {
                    const { x, y } = cursor(event);
                    setBox({ ...box, toX: x, toY: y });
                  }
                }}
                onPointerCancel={() => setBox(undefined)}
                onPointerUp={() => {
                  if (!box) return;
                  const left = Math.min(box.x, box.toX);
                  const right = Math.max(box.x, box.toX);
                  const top = Math.min(box.y, box.toY);
                  const bottom = Math.max(box.y, box.toY);
                  select(
                    graph.nodes
                      .filter((node) => {
                        const pos = position(node);
                        const sz = nodeSize(node);
                        return pos.x < right && pos.x + sz.w > left && pos.y < bottom && pos.y + sz.h > top;
                      })
                      .map((node) => node.id),
                  );
                  setBox(undefined);
                }}
              >
                {graph.nodes.map((node) => {
                  const pos = displayPos(node);
                  const sz = nodeSize(node);
                  const isSelected = selected.includes(node.id);
                  const isEdgeHover = dragEdge?.hoverId === node.id;
                  return (
                    <button
                      key={node.id}
                      type="button"
                      data-step-node={node.id}
                      data-feature="CARD-04.05 CARD-04.06"
                      aria-pressed={isSelected}
                      className={cn(
                        "next-step-node",
                        isSelected && "is-selected",
                        node.status === "done" && "is-done",
                        node.blocker && "is-blocked",
                        isEdgeHover && "is-edge-hover",
                      )}
                      style={{ left: pos.x, top: pos.y, width: sz.w, minHeight: sz.h }}
                      onPointerDown={(event) => {
                        if (event.button !== 0 || event.pointerType === "touch") return;
                        event.stopPropagation();
                        event.currentTarget.setPointerCapture(event.pointerId);
                        const startPos = position(node);
                        setDragNode({
                          id: node.id,
                          startX: event.clientX,
                          startY: event.clientY,
                          origX: startPos.x,
                          origY: startPos.y,
                          x: startPos.x,
                          y: startPos.y,
                          moved: false,
                        });
                      }}
                      onPointerMove={(event) => {
                        if (!dragNode || dragNode.id !== node.id) return;
                        const dx = event.clientX - dragNode.startX;
                        const dy = event.clientY - dragNode.startY;
                        const moved = dragNode.moved || Math.hypot(dx, dy) > 4;
                        setDragNode({
                          ...dragNode,
                          x: Math.max(8, dragNode.origX + dx),
                          y: Math.max(8, dragNode.origY + dy),
                          moved,
                        });
                      }}
                      onPointerUp={(event) => {
                        if (!dragNode || dragNode.id !== node.id) return;
                        const current = dragNode;
                        setDragNode(undefined);
                        if (current.moved) {
                          const nx = Math.round(current.x / 0.86);
                          const ny = Math.round(current.y / 0.86);
                          save((g) => ({
                            ...g,
                            nodes: g.nodes.map((item) => (item.id === node.id ? { ...item, x: nx, y: ny, w: sz.w } : item)),
                          }));
                        } else {
                          chooseNode(node, event.shiftKey || event.ctrlKey || event.metaKey);
                        }
                      }}
                      onClick={(event) => {
                        if (event.detail === 0) chooseNode(node, event.shiftKey || event.ctrlKey || event.metaKey);
                      }}
                    >
                      <span className="next-step-node-top">
                        <StepOwnerTag owner={node.owner} agents={node.agents} />
                        <NextStatusBadge value={node.blocker ? "blocked" : node.status} label={node.blocker ? "卡点" : stepStates[node.status]} />
                      </span>
                      <span className="next-step-node-text">{node.text}</span>
                      <span
                        data-port="top"
                        data-feature="CARD-04.07"
                        title="拖到其他步骤完成连线"
                        className="next-step-port next-step-port-top"
                        onPointerDown={(e) => startPortDrag(node.id, pos.x + sz.w / 2, pos.y, e)}
                      />
                      <span
                        data-port="right"
                        data-feature="CARD-04.07"
                        title="拖到其他步骤完成连线"
                        className="next-step-port next-step-port-right"
                        onPointerDown={(e) => startPortDrag(node.id, pos.x + sz.w, pos.y + sz.h / 2, e)}
                      />
                      <span
                        data-port="bottom"
                        data-feature="CARD-04.07"
                        title="拖到其他步骤完成连线"
                        className="next-step-port next-step-port-bottom"
                        onPointerDown={(e) => startPortDrag(node.id, pos.x + sz.w / 2, pos.y + sz.h, e)}
                      />
                      <span
                        data-port="left"
                        data-feature="CARD-04.07"
                        title="拖到其他步骤完成连线"
                        className="next-step-port next-step-port-left"
                        onPointerDown={(e) => startPortDrag(node.id, pos.x, pos.y + sz.h / 2, e)}
                      />
                    </button>
                  );
                })}

                <svg className="pointer-events-none absolute inset-0 z-10 h-full w-full overflow-visible" aria-hidden="true">
                  <defs>
                    <marker id={arrowId} viewBox="0 0 10 10" refX="7" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                      <path d="M 0 0 L 10 5 L 0 10 z" fill="var(--next-bg-anchor)" />
                    </marker>
                  </defs>
                  {graph.edges.map((edge) => {
                    const from = graph.nodes.find((node) => node.id === edge.from);
                    const to = graph.nodes.find((node) => node.id === edge.to);
                    if (!from || !to) return null;
                    const a = displayPos(from);
                    const b = displayPos(to);
                    const sa = nodeSize(from);
                    const sb = nodeSize(to);
                    const d = edgePath(a, sa, b, sb);
                    const isSelectedEdge = selectedEdge === edge.id;
                    const marker = `url(#${arrowId})`;
                    return (
                      <g key={edge.id}>
                        <path
                          d={d}
                          fill="none"
                          stroke="transparent"
                          strokeWidth="14"
                          data-feature="CARD-04.08"
                          className="pointer-events-auto cursor-pointer"
                          onPointerDown={(e) => e.stopPropagation()}
                          onClick={(e) => {
                            e.stopPropagation();
                            setSelectedEdge(edge.id);
                            setActive("");
                          }}
                        />
                        <path
                          d={d}
                          fill="none"
                          stroke={isSelectedEdge ? "var(--next-danger-solid)" : "var(--next-bg-anchor)"}
                          strokeWidth={isSelectedEdge ? "2.5" : "1.75"}
                          opacity={isSelectedEdge || selected.includes(edge.from) || selected.includes(edge.to) ? 1 : 0.65}
                          strokeDasharray={edge.style === "dashed" ? "4 4" : undefined}
                          markerEnd={edge.style === "line" ? undefined : marker}
                          markerStart={edge.style === "bi_arrow" ? marker : undefined}
                        />
                      </g>
                    );
                  })}
                  {dragEdge && (
                    <path
                      d={`M ${dragEdge.fromX} ${dragEdge.fromY} C ${(dragEdge.fromX + dragEdge.toX) / 2} ${dragEdge.fromY} ${(dragEdge.fromX + dragEdge.toX) / 2} ${dragEdge.toY} ${dragEdge.toX} ${dragEdge.toY}`}
                      fill="none"
                      stroke="var(--next-bg-anchor)"
                      strokeWidth="2"
                      strokeDasharray="5 4"
                      markerEnd={`url(#${arrowId})`}
                    />
                  )}
                </svg>

                {box && (
                  <div
                    className="pointer-events-none absolute z-30 border"
                    style={{
                      left: Math.min(box.x, box.toX),
                      top: Math.min(box.y, box.toY),
                      width: Math.abs(box.toX - box.x),
                      height: Math.abs(box.toY - box.y),
                      borderColor: "var(--next-border-focus)",
                      backgroundColor: "color-mix(in srgb, var(--next-border-focus) 14%, transparent)",
                    }}
                  />
                )}
              </div>
            </div>
          </>
        )}

        {(() => {
          const edge = graph.edges.find((e) => e.id === selectedEdge);
          if (!edge) return null;
          const fromText = graph.nodes.find((n) => n.id === edge.from)?.text || "步骤";
          const toText = graph.nodes.find((n) => n.id === edge.to)?.text || "步骤";
          return (
            <div data-feature="CARD-04.08" className="next-graph-edge-bar">
              <span>
                已选连线 · {fromText} → {toText}
              </span>
              <div className="flex items-center gap-2">
                <button type="button" className="next-btn next-btn-ghost next-btn-sm" onClick={() => setSelectedEdge("")}>
                  取消选择
                </button>
                <button type="button" className="next-btn next-btn-danger-outline next-btn-sm" onClick={() => removeEdge(edge.id)}>
                  <Trash2 className="size-3.5" aria-hidden="true" />
                  <span>删除连线</span>
                </button>
              </div>
            </div>
          );
        })()}

        {step && (
          <div data-feature="CARD-04.09" className="next-graph-editor-bar">
            <span className="next-muted-xs font-bold">编辑步骤</span>
            <textarea
              className="next-field-textarea next-zone-textarea w-full basis-full"
              rows={1}
              key={step.id + step.text}
              aria-label="步骤内容"
              defaultValue={step.text}
              onKeyDown={(event) => {
                if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
                  if (event.nativeEvent.isComposing) return;
                  event.currentTarget.blur();
                }
              }}
              onBlur={(event) => {
                const text = event.currentTarget.value.trim();
                if (!text) event.currentTarget.value = step.text;
                else if (text !== step.text) update({ text });
              }}
            />
            <NextSelect
              aria-label="步骤负责人"
              className="w-auto"
              value={step.owner}
              onChange={(event) => update({ owner: event.target.value as Step["owner"], agents: [] })}
            >
              <option value="human">人负责</option>
              <option value="agent">助手负责</option>
            </NextSelect>
            <NextSelect
              aria-label="步骤状态"
              className="w-auto"
              value={step.status}
              onChange={(event) => update({ status: event.target.value as Step["status"] })}
            >
              {Object.entries(stepStates).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </NextSelect>
            {step.owner === "agent" && (
              <NextSelect
                aria-label="负责助手"
                className="w-auto"
                value={step.agents?.[0] || ""}
                onChange={(event) => update({ agents: event.target.value ? [event.target.value] : [] })}
              >
                <option value="">选择助手</option>
                {step.agents?.[0] && !agents.some((agent) => agent.name === step.agents?.[0]) && (
                  <option disabled value={step.agents[0]}>
                    {step.agents[0]} · 原指派
                  </option>
                )}
                {agents.map((agent) => (
                  <option key={agent.id} value={agent.name}>
                    {agent.name}
                  </option>
                ))}
              </NextSelect>
            )}
            <input
              type="text"
              className="next-field-input w-auto min-w-36 flex-1"
              key={step.id + step.blocker}
              defaultValue={step.blocker}
              aria-label="阻塞原因"
              placeholder="无卡点"
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  if (event.nativeEvent.isComposing || event.keyCode === 229) return;
                  event.currentTarget.blur();
                }
              }}
              onBlur={(event) => {
                if (event.target.value.trim() !== step.blocker) update({ blocker: event.target.value.trim() });
              }}
            />
            <button
              type="button"
              data-feature="CARD-04.07"
              className="next-btn next-btn-secondary next-btn-sm"
              aria-pressed={linkFrom === step.id}
              onClick={() => setLinkFrom(linkFrom === step.id ? "" : step.id)}
            >
              {linkFrom === step.id ? "取消连线" : "连线"}
            </button>
            <button
              type="button"
              className="next-btn next-btn-danger-outline next-btn-sm"
              aria-label="删除步骤"
              onClick={() => rm(step.id)}
            >
              <Trash2 className="size-3.5" aria-hidden="true" />
              <span>删除步骤</span>
            </button>
          </div>
        )}
      </div>
    </>
  );
}
