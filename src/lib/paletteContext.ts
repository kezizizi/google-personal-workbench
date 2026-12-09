import type { PaletteContext } from "./apiTypes";

/**
 * 命令面板每次提问附带的界面上下文（ADR 0027）。视图与打开的卡片来自地址；日历区间与收件箱选中项
 * 在各自组件里，所以由它们登记到这里，面板发送时读取。组件卸载时清掉，避免带过期上下文。
 */
const live: { calendarRange?: { start: string; end: string }; inboxSelection?: string[] } = {};

export function publishCalendarRange(range?: { start: string; end: string }) { live.calendarRange = range; }
export function publishInboxSelection(ids?: string[]) { live.inboxSelection = ids?.length ? ids : undefined; }

export function readPaletteContext(view: string, cardId?: string): PaletteContext {
  return {
    view, ...(cardId ? { card_id: cardId } : {}),
    ...(view === "calendar" && live.calendarRange ? { calendar_range: live.calendarRange } : {}),
    ...(view === "inbox" && live.inboxSelection ? { inbox_selection: live.inboxSelection } : {}),
  };
}
