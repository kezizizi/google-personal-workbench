import { useSyncExternalStore } from "react";
import type { DispatchEvidence } from "./apiTypes";

type AgentOptions = { model?: string; effort?: string };
type DispatchRequest = { fingerprint: string; key: string };
export type DispatchDraft = {
  recipients: string[];
  recipientsTouched?: boolean;
  /** 当前助手是系统自动预选的（步骤指定或分类偏好），选择上下文变化时可以被新的步骤助手替换。 */
  recipientsAuto?: boolean;
  options: Record<string, AgentOptions>;
  channel: "local_cli" | "orca";
  orcaWorktree?: string;
  orcaFocus?: boolean;
  objective: string;
  goal?: string;
  completionCriteria?: string;
  /** 生成出的目标、完成标准尚未写回卡片（生成期间面板可能已卸载）。 */
  briefPending?: boolean;
  prompt: string;
  generatedPrompt?: string;
  evidence?: DispatchEvidence;
  promptScope: string;
  promptMeta: string;
  manualSkills: string[];
  matchedSkills: string[];
  planPreference: boolean;
  onlinePreference?: boolean;
  lead: string;
  isolate?: boolean;
  notice: string;
  selected: string[];
  dispatchRequest?: DispatchRequest;
};

type Snapshot = DispatchDraft & { controller?: AbortController; error?: string };
const defaults: DispatchDraft = {
  recipients: [], options: {}, channel: "local_cli", objective: "", prompt: "", promptScope: "",
  promptMeta: "", manualSkills: [], matchedSkills: [], planPreference: false,
  lead: "", notice: "", selected: [],
};
const drafts = new Map<string, Snapshot>();
const listeners = new Set<() => void>();
const key = (id: string) => `workbench.dispatchDraft.v1.${id}`;

export function syncBriefFieldsInPrompt(prompt: string, goal: string, completionCriteria: string): string {
  if (!prompt) return prompt;
  return prompt.replace(
    /(一、核心目标\r?\n- 目标：)[\s\S]*?(\r?\n- 完成标准：)[\s\S]*?(\r?\n- 截止时间：)/,
    (_, head, mid, tail) => `${head}${goal}${mid}${completionCriteria}${tail}`,
  );
}

export function getDispatchDraft(id: string): Snapshot {
  const cached = drafts.get(id);
  if (cached) return cached;
  let draft = { ...defaults };
  try {
    const saved = localStorage.getItem(key(id));
    if (saved) {
      draft = { ...defaults, ...JSON.parse(saved) };
      if (draft.channel !== "orca") draft.channel = "local_cli";
      // Old generated drafts included the receipt block, even for Orca.
      const receiptTemplate = /\n{2}【固定格式回执模板】\r?\n\[回执｜[^\n]*\]\r?\n- 本次进展：<一句话结论>\r?\n- 下一步：<更新后的动作，无则填暂无>\r?\n- 卡点：<具体阻塞，无则填暂无>\r?\n- 产出正文：<关键交付说明>/;
      const prompt = draft.prompt.replace(receiptTemplate, "");
      if (prompt !== draft.prompt) {
        draft = { ...draft, prompt, generatedPrompt: draft.generatedPrompt?.replace(receiptTemplate, ""), dispatchRequest: undefined };
      }
    }
  } catch { /* Drafts remain available in memory if storage is unavailable. */ }
  drafts.set(id, draft);
  return draft;
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function useDispatchDraft(id: string) {
  return useSyncExternalStore(subscribe, () => getDispatchDraft(id));
}

export function updateDispatchDraft(id: string, fields: Partial<Snapshot>) {
  const next = { ...getDispatchDraft(id), ...fields };
  drafts.set(id, next);
  const { controller, error, ...persisted } = next;
  try { localStorage.setItem(key(id), JSON.stringify(persisted)); } catch { /* In-memory draft still works. */ }
  listeners.forEach(listener => listener());
}

export function clearDispatchDraft(id: string) {
  drafts.delete(id);
  try { localStorage.removeItem(key(id)); } catch { /* In-memory draft was cleared. */ }
  listeners.forEach(listener => listener());
}

export function cancelDispatchGeneration(id: string) {
  getDispatchDraft(id).controller?.abort();
  updateDispatchDraft(id, { controller: undefined, error: undefined });
}

export async function generateDispatchDraft(id: string, work: (signal: AbortSignal) => Promise<Partial<DispatchDraft>>) {
  if (getDispatchDraft(id).controller) return;
  const controller = new AbortController();
  updateDispatchDraft(id, { controller, error: undefined });
  try {
    const result = await work(controller.signal);
    if (getDispatchDraft(id).controller === controller) {
      updateDispatchDraft(id, { ...result, controller: undefined });
    }
  } catch (error) {
    if (getDispatchDraft(id).controller === controller) {
      updateDispatchDraft(id, { controller: undefined, error: error instanceof Error ? error.message : String(error) });
    }
  }
}

/** 选择上下文：当前选中的行动图步骤集合（顺序无关）；没选中步骤时是空集合。 */
export function selectionContext(selected: readonly string[]): string {
  return JSON.stringify([...selected].sort());
}

/**
 * 行动图步骤指定的助手：有选中步骤时取这些步骤的并集；没选中时取整张卡所有步骤的并集。
 * 只保留当前可用的助手（映射不到的忽略），按首次出现的顺序去重。
 */
export function stepAgentNames(
  nodes: readonly { id: string; agents?: string[] }[],
  selected: readonly string[],
  available: readonly string[],
): string[] {
  const allowed = new Set(available);
  const scoped = selected.length ? nodes.filter((node) => selected.includes(node.id)) : nodes;
  const names = scoped.flatMap((node) => node.agents ?? []).filter((name) => allowed.has(name));
  return [...new Set(names)];
}

/**
 * 步骤助手能否作为派单初始助手。优先级：用户手动改过的草稿 > 步骤助手 > 分类偏好（偏好在没有任何助手时才补，不在这里处理）。
 * 返回要写入的助手；undefined 表示保持现状。
 * - 用户手动改过：同一选择上下文内不覆盖；用户换了选中的步骤（上下文变化）才按新步骤重新预选。
 * - 非手动：当前为空或是系统预选的，才会被步骤助手替换；旧草稿里没有预选标记的非空选择视为用户的选择。
 */
export function stepRecipientsToApply(input: {
  touched: boolean;
  auto: boolean;
  contextChanged: boolean;
  recipients: readonly string[];
  stepAgents: readonly string[];
}): string[] | undefined {
  const { touched, auto, contextChanged, recipients, stepAgents } = input;
  if (!stepAgents.length) return undefined;
  if (touched && !contextChanged) return undefined;
  if (!touched && recipients.length > 0 && !auto && !contextChanged) return undefined;
  if (recipients.length === stepAgents.length && stepAgents.every((name) => recipients.includes(name))) return undefined;
  return [...stepAgents];
}
