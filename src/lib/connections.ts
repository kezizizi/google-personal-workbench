/** 助手连接（ADR 0039）：接口类型与界面文案的纯函数，不含任何令牌明文——接口也从不返回它。 */
export type ConnectionState = "unavailable" | "not_installed" | "current" | "outdated" | "broken";
export type ConnectionAction = "install" | "regenerate" | "remove" | "remove_legacy" | "revoke";
export type TokenInfo = { state: "none" | "active" | "revoked"; created_at: number; last_used_at: number; revoked_at: number };
export type Handshake = { ok: boolean; tool_count: number; error: string };
export type ConnectionRow = {
  id: string; name: string; config_path: string; state: ConnectionState; issues: string[]; legacy: boolean;
  handshake: Handshake | null; token: TokenInfo; available: boolean;
};
export type ConnectionOverview = { enabled: boolean; reason: string; revision: string; agents: ConnectionRow[] };
export type ConnectionResult = { agent: ConnectionRow; action: ConnectionAction; handshake: Handshake | null; changed: boolean; backup: boolean; restricted: boolean };

const stateText: Record<ConnectionState, { label: string; tone: "neutral" | "success" | "attention" | "danger" }> = {
  unavailable: { label: "未检测到助手", tone: "neutral" },
  not_installed: { label: "未安装", tone: "neutral" },
  current: { label: "已是最新", tone: "success" },
  outdated: { label: "需要更新", tone: "attention" },
  broken: { label: "已损坏", tone: "danger" },
};
export const connectionBadge = (state: ConnectionState) => stateText[state] || stateText.broken;

/** 安装按钮的字样：没装过是“安装”，已装但落后或损坏是“更新”，已是最新时不提供。 */
export function installLabel(row: Pick<ConnectionRow, "state">): string | undefined {
  if (row.state === "not_installed") return "安装";
  if (row.state === "outdated" || row.state === "broken") return "更新";
  return undefined;
}

const stamp = (seconds: number) => new Date(seconds * 1000).toLocaleString("zh-CN", { hour12: false });

/** 令牌状态行：只有时间，没有令牌本身。 */
export function tokenSummary(token: TokenInfo): string {
  if (token.state === "none") return "尚未生成长期令牌";
  if (token.state === "revoked") return `令牌已于 ${stamp(token.revoked_at)} 撤销，助手暂时无法回写`;
  return `令牌创建于 ${stamp(token.created_at)} · ${token.last_used_at ? `最近使用 ${stamp(token.last_used_at)}` : "尚未使用"}`;
}

export function handshakeSummary(result: Handshake | null | undefined): string {
  if (!result) return "";
  return result.ok ? `握手成功，助手可以看到 ${result.tool_count} 个工作台工具` : `握手失败：${result.error || "服务器没有响应"}`;
}

/** 确认弹窗里的说明：写明会动哪个文件、保留什么，以及令牌会保存在这个文件里。 */
export function confirmText(action: ConnectionAction, row: Pick<ConnectionRow, "name" | "config_path">): string[] {
  const file = `将修改 ${row.name} 的配置文件：${row.config_path}`;
  const keep = "只增加或替换名为 workbench_manual 的一条（若已有同名条目会被替换），其他内容原样保留；修改前会先备份，备份是整份文件的副本（其中的长期令牌已抹去）。";
  if (action === "remove") return [file, "只删除工作台自己的那一条（workbench_manual），并撤销这个助手的长期令牌；其他内容原样保留，修改前会先备份。"];
  if (action === "remove_legacy") return [file, "只删除旧版遗留的 personal-workbench 条目，其他项目的条目不动；修改前会先备份。"];
  if (action === "regenerate") return [file, "会生成新的长期令牌并替换文件里的旧令牌，旧令牌立刻失效。令牌将保存在这个文件里。"];
  return [file, keep, "令牌将保存在这个文件里：能读到该文件的程序，都可以用它向工作台收件箱提交内容（仍需你确认才会生效）。可随时撤销。"];
}
