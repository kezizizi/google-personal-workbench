/** 按页新旧开关：存储、回落与新版组件注册表。 */
export const PAGE_SWITCH_STORAGE_KEY = "workbench.ui.pageVersions";

export const PAGE_SWITCH_ITEMS = [
  { id: "shell", label: "导航框架", description: "侧栏、顶栏与页面标题区" },
  { id: "board", label: "看板", description: "行动卡与分类筛选" },
  { id: "card", label: "行动卡", description: "卡片详情与步骤图工作区" },
  { id: "dispatch", label: "派单", description: "派单工作台与助手实时看台" },
  { id: "calendar", label: "日历", description: "日程与待办视图" },
  { id: "inbox", label: "收件箱", description: "待处理队列与智能导入" },
  { id: "settings", label: "设置", description: "系统与偏好设置" },
] as const;

export type PageSwitchId = (typeof PAGE_SWITCH_ITEMS)[number]["id"];
export type PageVersion = "legacy" | "next";
export type PageVersions = Record<PageSwitchId, PageVersion>;

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

const nextRegistry = new Map<PageSwitchId, unknown>();
const listeners = new Set<() => void>();

function defaultStorage(): StorageLike | undefined {
  try {
    return typeof localStorage !== "undefined" ? localStorage : undefined;
  } catch {
    return undefined;
  }
}

export function defaultPageVersions(): PageVersions {
  return {
    shell: "next",
    board: "next",
    card: "next",
    dispatch: "next",
    calendar: "next",
    inbox: "next",
    settings: "next",
  };
}

export function readPageVersions(storage: StorageLike | undefined = defaultStorage()): PageVersions {
  const result = defaultPageVersions();
  if (!storage) return result;
  try {
    const raw = storage.getItem(PAGE_SWITCH_STORAGE_KEY);
    if (!raw) return result;
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return result;
    const record = parsed as Record<string, unknown>;
    for (const item of PAGE_SWITCH_ITEMS) {
      const value = record[item.id];
      if (value === "next" || value === "legacy") result[item.id] = value;
    }
    return result;
  } catch {
    return result;
  }
}

export function writePageVersion(
  id: PageSwitchId,
  version: PageVersion,
  storage: StorageLike | undefined = defaultStorage(),
): boolean {
  const next = { ...readPageVersions(storage), [id]: version };
  if (!storage) return false;
  try {
    storage.setItem(PAGE_SWITCH_STORAGE_KEY, JSON.stringify(next));
    for (const listener of listeners) listener();
    return true;
  } catch {
    return false;
  }
}

export function registerNextPage<T>(id: PageSwitchId, component: T): void {
  nextRegistry.set(id, component);
}

export function getNextPage<T = unknown>(id: PageSwitchId): T | undefined {
  return nextRegistry.get(id) as T | undefined;
}

export function clearNextPages(): void {
  nextRegistry.clear();
}

export function hasNextPage(id: PageSwitchId): boolean {
  return nextRegistry.has(id);
}

export function resolvePageVersion(id: PageSwitchId, versions: PageVersions): PageVersion {
  return versions[id] === "next" && hasNextPage(id) ? "next" : "legacy";
}

export function subscribePageVersions(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}
