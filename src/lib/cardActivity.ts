import type { ActivityEntry } from "./apiTypes.ts";
import { cardStates } from "./model.ts";

const fieldNames: Record<string, string> = {
  name: "标题", category: "分类", status: "状态", background: "背景", goal: "目标", completion_criteria: "完成标准",
  progress: "进展", due_at: "截止日期", next_actions: "下一步", blockers: "卡点",
};
const sourceNames: Record<string, string> = {
  inbox: "收件箱", "projects/upsert": "行动卡页面", assistant: "内置助手", api: "接口", ui: "界面", mcp: "助手回写", tools: "助手工具", "category-delete": "删除分类",
  palette: "命令面板", fixture: "示例数据", system: "工作台", wechat: "微信采集", capture: "微信采集", dispatch: "派单", calendar: "日历",
};
const FALLBACK = "系统记录";
const stepFieldNames: Record<string, string> = { text: "内容", status: "状态", blocker: "卡点", owner: "负责人" };

export type ActivityView = { who: string; what: string; reason?: string; source: string };

const text = (value: unknown) => (typeof value === "string" ? value : "");
const changed = (entry: ActivityEntry, names: Record<string, string>) =>
  Object.keys(entry.changes || {}).map(key => names[key]).filter(Boolean).join("、");

function who(entry: ActivityEntry) {
  const { kind, name } = entry.actor;
  if (kind === "assistant") return name === "内置助手" ? "内置助手" : `派单助手 ${name || "未标识"}`;
  if (kind === "candidate") return "确认的候选卡";
  if (kind === "system") return "工作台";
  return "你";
}

function what(entry: ActivityEntry): Pick<ActivityView, "what" | "reason"> {
  const { entity, action } = entry;
  if (entity === "card") {
    if (action === "created") return { what: "创建了行动卡" };
    if (action === "deleted") return { what: "删除了行动卡" };
    if (action === "category_deleted") {
      const gone = entry.entries_deleted;
      const name = text(entry.category_name) ? `「${text(entry.category_name)}」` : "";
      const removed = typeof gone === "number" && gone ? `${entry.moved === false ? "" : "；"}移除了 ${gone} 条关联日程` : "";
      return { what: entry.moved === false ? `分类${name}已删除，${removed}` : `分类${name}已删除，转入未分类${removed}` };
    }
    if (entry.verification_id) return { what: `核验通过并应用：${entry.summary || changed(entry, fieldNames) || "助手的回写"}` };
    const fields = changed(entry, fieldNames);
    const status = entry.changes.status;
    return { what: `更新了${fields || "行动卡"}${status ? `（状态：${cardStates[text(status.before)] || text(status.before)} → ${cardStates[text(status.after)] || text(status.after)}）` : ""}` };
  }
  if (entity === "verification") {
    if (action === "proposed") return { what: `提交待核验：${entry.summary || "进展"}` };
    if (action === "returned") return { what: `退回待核验：${entry.summary || "进展"}`, reason: entry.reason ? `原因：${entry.reason}` : "未写原因" };
  }
  if (entity === "dispatch") {
    if (action === "asked") return { what: `助手提问：${text(entry.question) || "（无内容）"}` };
    if (action === "assignment_started") {
      return { what: `主导助手启动了分工：${text(entry.agent) || "助手"}｜${text(entry.instruction) || "（无指令）"}` };
    }
    if (action === "assignment_ended") {
      const done = entry.state === "done" ? "完成" : entry.state === "failed" ? "失败" : "被中断";
      return { what: `分工${done}：${text(entry.agent) || "助手"}${text(entry.summary) ? `｜${text(entry.summary)}` : ""}` };
    }
    if (action === "ended") {
      const who = entry.actor.kind === "user" ? "你" : "助手";
      return { what: `${who}结束了派单${text(entry.summary) ? `：${text(entry.summary)}` : ""}` };
    }
  }
  if (entity === "step") {
    const after = entry.changes.text?.after ?? entry.changes.text?.before;
    const label = text(after) ? `「${text(after)}」` : "";
    if (action === "created") return { what: `新增步骤${label}` };
    if (action === "deleted") return { what: `删除步骤${label}` };
    return { what: `更新步骤${label}：${changed(entry, stepFieldNames) || "布局"}` };
  }
  if (entity === "relation") return { what: "调整了步骤关系" };
  if (entity === "calendar_entry") {
    const title = text(entry.changes.title?.after ?? entry.changes.title?.before);
    return { what: `${action === "created" ? "创建" : action === "deleted" ? "删除" : "修改"}了关联日程${title ? `「${title}」` : ""}` };
  }
  if (entity === "candidate") {
    const verb = ({ confirmed: "确认了候选卡", ignored: "忽略了候选卡", restored: "恢复了候选卡" } as Record<string, string>)[action];
    return { what: verb || "处理了候选卡" };
  }
  if (entity === "proposal") {
    const verb = ({ proposed: "提交了提案", applied: "采纳了提案", dismissed: "忽略了提案" } as Record<string, string>)[action];
    if (verb) return { what: `${verb}${entry.summary ? `：${entry.summary}` : ""}` };
  }
  if (entity === "dispatch" && action === "dispatched") return { what: "发起了派单" };
  if (entity === "category") {
    const verb = ({ created: "新建了分类", updated: "修改了分类", deleted: "删除了分类" } as Record<string, string>)[action];
    if (verb) return { what: verb };
  }
  return { what: FALLBACK };
}

/** 来源代号一律给中文短语；没登记的英文代号退回「系统记录」，不把内部词露给用户。 */
function sourceName(via: string) {
  if (!via) return "界面";
  return sourceNames[via] || (/^[ -~]+$/.test(via) ? FALLBACK : via);
}

function source(entry: ActivityEntry) {
  const { kind, name, dispatch_id, source: via } = entry.actor;
  const parts: string[] = [];
  if (kind === "candidate" || entry.candidate_id) {
    parts.push(`候选卡「${name || entry.candidate_id}」${entry.candidate_source ? `（${sourceName(entry.candidate_source)}）` : ""}`);
  }
  if (kind === "assistant") {
    if (dispatch_id) parts.push(`派单 ${dispatch_id}`);
    if (entry.session_id) parts.push(`来源会话 ${entry.session_id}`);
    if (entry.confirmed_by === "user") parts.push("经你在收件箱确认");
    else if (!parts.length) parts.push(sourceName(via));
  } else if (!parts.length) {
    parts.push(sourceName(via));
  }
  if (entry.entity === "verification" && entry.action === "returned") {
    if (entry.agent) parts.push(`退回给 ${entry.agent}`);
    if (entry.session_id) parts.push(`来源会话 ${entry.session_id}`);
  }
  return parts.join(" · ");
}

export function describeActivity(entry: ActivityEntry): ActivityView {
  return { who: who(entry), ...what(entry), source: source(entry) };
}
