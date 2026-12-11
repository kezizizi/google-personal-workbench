import type { PaletteContext } from "./apiTypes";

/**
 * 命令面板每次提问附带的界面上下文（ADR 0027）。视图与打开的卡片来自地址；日历区间与收件箱选中项
 * 在各自组件里，所以由它们登记到这里，面板发送时读取。组件卸载时清掉，避免带过期上下文。
 */
const live: { calendarRange?: { start: string; end: string }; inboxSelection?: string[]; settingsTab?: string } = {};

export function publishCalendarRange(range?: { start: string; end: string }) { live.calendarRange = range; }
export function publishInboxSelection(ids?: string[]) { live.inboxSelection = ids?.length ? ids : undefined; }

export function readPaletteContext(view: string, cardId?: string): PaletteContext {
  return {
    view, ...(cardId ? { card_id: cardId } : {}),
    ...(view === "calendar" && live.calendarRange ? { calendar_range: live.calendarRange } : {}),
    ...(view === "inbox" && live.inboxSelection ? { inbox_selection: live.inboxSelection } : {}),
  };
}

/** 设置页当前标签：设置页的标签切换不写进地址，所以由设置页登记，命令面板按它决定显示哪些快捷指令。 */
export function publishSettingsTab(tab?: string) { live.settingsTab = tab; }
export function readSettingsTab(routeTab?: string): string { return live.settingsTab || routeTab || "messages"; }

export interface PaletteShortcuts { identity: boolean; scope: boolean; dispatch: boolean }

/**
 * 命令面板顶部快捷指令按所在页面显示（FEATURES 疑点 7）。
 * scoped=false 是旧版框架的原有规则（设置页全部标签、所有非卡片页），scoped=true 是新版框架：
 * 「起草身份档案」只在设置的身份档案标签，「设置微信采集范围」只在设置的消息来源标签和收件箱。
 */
export function paletteShortcuts(view: string, cardId: string | undefined, settingsTab: string, scoped: boolean): PaletteShortcuts {
  if (!scoped) return { identity: view === "settings", scope: !cardId, dispatch: !!cardId };
  return {
    identity: view === "settings" && settingsTab === "identity",
    scope: !cardId && (view === "inbox" || (view === "settings" && settingsTab === "messages")),
    dispatch: !!cardId,
  };
}
