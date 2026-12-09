import type { Setup } from "./model.ts";

/** Setup helpers shared by the first-run wizard and the settings page. */
export type RoutingRule = { name: string; agents: string[]; model: string; instruction: string };
export type DetectedAgent = { label?: string; command?: string; path?: string };
export type InstallResult = { state?: string; message?: string; target?: string; tool?: string };
type Catalog = Record<string, string>;

/** Map saved assistant names (catalog keys, display names or aliases, any case) to catalog keys, like the backend does. */
export function assistantKeys(names: readonly unknown[] | undefined, catalog: Catalog, aliases: Catalog = {}): string[] {
  const fold = (value: string) => value.trim().toLowerCase();
  const aliasOf = new Map(Object.entries(aliases).map(([name, canonical]) => [fold(name), fold(canonical)]));
  const keys: string[] = [];
  for (const raw of names || []) {
    const text = typeof raw === "string" ? fold(raw) : "";
    if (!text) continue;
    const canonical = aliasOf.get(text) || text;
    const key = Object.keys(catalog).find(item => fold(item) === text)
      || Object.keys(catalog).find(item => fold(catalog[item]) === canonical);
    if (key && !keys.includes(key)) keys.push(key);
  }
  return keys;
}

export function detectedAssistantKeys(installed: readonly DetectedAgent[] | undefined, catalog: Catalog, aliases: Catalog = {}) {
  return assistantKeys((installed || []).map(item => item.label), catalog, aliases);
}

export function routingRules(setup?: Pick<Setup, "roles" | "routing">): Record<string, RoutingRule> {
  const custom = setup?.routing?._roles as Record<string, string> | undefined;
  const hidden = setup?.routing?._disabled_tasks as string[] | undefined;
  return Object.fromEntries(Object.entries({ ...setup?.roles, ...custom }).filter(([id]) => !hidden?.includes(id))
    .map(([id, name]) => {
      const row = setup?.routing?.[id] as (Partial<RoutingRule> & { agent?: string }) | undefined;
      return [id, { name, agents: row?.agents || (row?.agent && row.agent !== "手动选择" ? [row.agent] : []),
        model: row?.model || "", instruction: row?.instruction || "" }];
    }));
}

export function normalizedRules(rules: Record<string, RoutingRule>, catalog: Catalog, aliases: Catalog = {}) {
  return Object.fromEntries(Object.entries(rules).map(([id, rule]) =>
    [id, { ...rule, agents: assistantKeys(rule.agents, catalog, aliases) }])) as Record<string, RoutingRule>;
}

export type ModelDraft = { customApi: string; model: string };
/**
 * Body for POST /api/setup/ai. Model fields are sent only for an unsaved draft, as the legacy wizard did;
 * otherwise they are omitted so the saved model connection stays unchanged.
 */
export function aiSetupPayload(selected: string[], rules: Record<string, RoutingRule>, draft?: ModelDraft) {
  const model = draft && draft.model.trim() ? { provider: "OpenAI 兼容", builtin_provider: "OpenAI 兼容",
    builtin_model: draft.model.trim(), custom_api: draft.customApi.trim().replace(/\/+$/, "") } : {};
  const routing = Object.fromEntries(Object.entries(rules).map(([id, rule]) => {
    const agents = rule.agents.filter(agent => selected.includes(agent));
    return [id, { ...rule, agent: agents[0] || "", agents }];
  }));
  return { selected, roles: Object.fromEntries(Object.entries(rules).map(([id, rule]) => [id, rule.name])),
    routing, preserve_routes: true, ...model };
}

const skillMessages: Record<string, string> = {
  ready: "工作台技能已安装", exists: "已存在同名工作台技能，当前未覆盖", missing: "未找到内置工作台技能", error: "技能安装失败",
};
export function skillInstallOutcome(result: InstallResult) {
  const state = result.state || "error";
  return { tone: state === "ready" ? "success" : state === "exists" ? "attention" : "danger",
    text: result.message && state !== "exists" ? result.message : skillMessages[state] || skillMessages.error,
    target: result.target || "", canOverwrite: state === "exists" } as const;
}

export function collectorInstallOutcome(result: InstallResult) {
  const ready = result.state === "ready";
  return { ready, failed: !ready, text: result.message || (ready ? "微信采集工具已就绪" : "安装未完成，请稍后重试或手动安装采集工具。") };
}

export type WechatPrerequisite = "ready" | "disabled" | "not_installed" | "unknown";
export function wechatPrerequisite(setup?: Pick<Setup, "settings" | "wechat_available">): WechatPrerequisite {
  if (!setup) return "unknown";
  if (!setup.wechat_available) return "not_installed";
  return setup.settings.wechat ? "ready" : "disabled";
}
