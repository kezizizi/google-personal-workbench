import type { Step } from "./model";

export const baseWidth = 200;
const maxNodeWidth = 320;
export const pitchX = 240, pitchY = 124;
export const position = (step: Step) => ({ x: Math.round(step.x * .86), y: Math.round(step.y * .86) });
export const nodeSize = (step: Step) => {
  const len = (step.text || "").length;
  const w = Math.min(maxNodeWidth, Math.max(baseWidth, 128 + len * 5));
  const charsPerLine = Math.max(12, Math.floor((w - 28) / 13));
  const textLines = Math.min(4, Math.max(1, Math.ceil(len / charsPerLine)));
  const h = Math.max(82, 48 + textLines * 20);
  return { w, h };
};

export function directedLayers(nodes: string[], outgoing: Map<string, string[]>, incoming: Map<string, string[]>) {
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

export function edgePath(a: { x: number; y: number }, sa: { w: number; h: number }, b: { x: number; y: number }, sb: { w: number; h: number }) {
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
