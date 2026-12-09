import type { AgentRun } from "./apiTypes";

/** 派单结束或助手提问时的浏览器通知。权限必须由用户操作触发，所以在启动运行时请求。 */
export type RunNotice = { type: "run_notice"; notice: "finished" | "question"; run: AgentRun };

export function requestNoticePermission() {
  try {
    if (typeof Notification !== "undefined" && Notification.permission === "default") void Notification.requestPermission();
  } catch { /* 浏览器不支持或被禁用：只是没有通知 */ }
}

export function noticeText(event: RunNotice): { title: string; body: string } {
  const { run, notice } = event;
  if (notice === "question") return { title: `${run.agent} 向你提问`, body: "回到工作台的派单页回答，助手会继续。" };
  const outcome = run.state === "done" ? "已完成" : run.state === "failed" ? "失败" : "已结束";
  return { title: `${run.agent} 派单${outcome}`, body: run.error || "打开派单页查看时间线与结论。" };
}

export function notifyRun(event: RunNotice) {
  try {
    if (typeof Notification === "undefined" || Notification.permission !== "granted") return;
    const { title, body } = noticeText(event);
    new Notification(title, { body, tag: `${event.run.id}-${event.notice}` });
  } catch { /* 通知失败不影响派单 */ }
}
