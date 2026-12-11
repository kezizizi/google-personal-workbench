import type { AgentEvent, AgentRun, RunState } from "./apiTypes.ts";
import { closedCardStates, type Project } from "./model.ts";

export const runStateLabels: Record<RunState, string> = {
  queued: "排队中",
  running: "运行中",
  done: "已完成",
  failed: "失败",
  interrupted: "已中断",
};

export type DispatchWorkspace = {
  id: string;
  name: string;
  card?: Project;
  runs: AgentRun[];
  archived: boolean;
};

/** 主导在前、它启动的分工紧随其后，单助手的运行保持原顺序。 */
export function orderRuns(runs: AgentRun[]): AgentRun[] {
  const ids = new Set(runs.map((run) => run.id));
  const children = (parent: string) =>
    runs
      .filter((run) => run.role === "assignment" && run.parent_run_id === parent)
      .sort((a, b) => a.created_at.localeCompare(b.created_at));
  return runs
    .filter((run) => !(run.role === "assignment" && run.parent_run_id && ids.has(run.parent_run_id)))
    .flatMap((run) => [run, ...children(run.id)]);
}

/** 按行动卡聚合运行记录，用于派单工作台左侧工作区列表。 */
export function groupWorkspaces(projects: Project[], runs: AgentRun[]): Map<string, DispatchWorkspace> {
  const workspaces = new Map<string, DispatchWorkspace>(
    projects.map((card) => [
      card.id,
      {
        id: card.id,
        name: card.name,
        card,
        runs: [],
        archived: closedCardStates.includes(card.status),
      },
    ]),
  );
  for (const run of runs) {
    const workspace = workspaces.get(run.card_id) ?? {
      id: run.card_id,
      name: "已删除的行动卡",
      runs: [],
      archived: true,
    };
    workspaces.set(run.card_id, workspace);
    workspace.runs.push(run);
  }
  return workspaces;
}

/** 仅保留已派过单且归属当前视图（活跃或已归档）的工作区。 */
export function filterDispatchedWorkspaces(
  workspaces: Map<string, DispatchWorkspace>,
  archive: boolean,
): DispatchWorkspace[] {
  return [...workspaces.values()].filter(
    (workspace) => workspace.archived === archive && workspace.runs.length > 0,
  );
}

/** 判断时间线中的首条派单提示词是否与子分工顶部的分工指令完全重复。 */
export function isDuplicateAssignmentPrompt(
  run: Pick<AgentRun, "role" | "instruction">,
  event: Pick<AgentEvent, "kind" | "prompt" | "text">,
): boolean {
  if (run.role !== "assignment" || !run.instruction) return false;
  if (event.kind !== "user_message" || !event.prompt) return false;
  return (event.text || "").trim() === run.instruction.trim();
}

export type PendingRunAction = "send" | "interrupt" | "resume" | null;

const pendingActionLabels: Record<Exclude<PendingRunAction, null>, string> = {
  send: "正在发送…",
  interrupt: "正在中断…",
  resume: "正在恢复…",
};

/** 返回追加消息发送按钮的禁用原因；可用时返回空字符串。 */
export function disabledSendReason(
  pendingAction: PendingRunAction | boolean,
  draft: string,
  run: Pick<AgentRun, "state">,
  canResume: boolean,
): string {
  if (pendingAction === true) return "正在发送…";
  if (pendingAction) return pendingActionLabels[pendingAction];
  if (run.state === "queued") return "排队中，开始运行后可发送";
  if (run.state !== "running" && !canResume) return "当前运行已结束且不支持继续";
  if (!draft.trim()) return "输入内容后可发送";
  return "";
}

/** 把事件里的步骤编号换成步骤文字；找不到（步骤已删除）的写「已删除的步骤」，编号留给「详情」。 */
export function stepLabels(card: Pick<Project, "action_graph"> | undefined, ids: string[]): { id: string; label: string }[] {
  const nodes = card?.action_graph?.nodes || [];
  return ids.map((id) => ({ id, label: nodes.find((node) => node.id === id)?.text?.trim() || "已删除的步骤" }));
}
