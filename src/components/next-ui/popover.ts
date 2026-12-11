/** 不支持 CSS anchor positioning（position-area）时，用 JS 把浮层放到触发元素下方。 */
export function placePopoverFallback(pop: HTMLElement, trigger: HTMLElement, width: number) {
  if (typeof CSS !== "undefined" && CSS.supports("position-area: block-end")) return;
  const rect = trigger.getBoundingClientRect();
  const left = Math.max(8, Math.min(rect.right - width, window.innerWidth - width - 8));
  const top = Math.min(rect.bottom + 6, window.innerHeight - 120);
  pop.style.left = `${left}px`;
  pop.style.top = `${top}px`;
}

/** 以实时 DOM 状态读取 :popover-open（toggle 事件在 hidePopover/Esc 后是异步的，React state 会滞后）。 */
export function isPopoverOpen(pop: HTMLElement | null | undefined): boolean {
  try {
    return Boolean(pop?.matches(":popover-open"));
  } catch {
    return false;
  }
}
