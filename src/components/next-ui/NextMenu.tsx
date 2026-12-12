import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { MoreHorizontal } from "lucide-react";
import { cn } from "@/lib/utils";
import { NextButton, type NextButtonSize, type NextButtonVariant } from "./NextButton";
import { isPopoverOpen, placePopoverFallback } from "./popover";

export interface NextMenuItem {
  key: string;
  label: ReactNode;
  icon?: ReactNode;
  disabled?: boolean;
  /** 禁用时直接显示在菜单项里的原因，例如「已在最前」。 */
  reason?: string;
  ariaLabel?: string;
  dataFeature?: string;
  onSelect: () => void;
}

export interface NextMenuProps {
  items: NextMenuItem[];
  triggerLabel?: string;
  triggerIcon?: ReactNode;
  triggerVariant?: NextButtonVariant;
  triggerSize?: NextButtonSize;
  className?: string;
}

/**
 * 浮层菜单：原生 popover="auto" + role="menu"。
 * 键盘：触发按钮 ↓/↑ 打开并聚焦首/末项，菜单内 ↑↓ 循环、Home/End、Esc 关闭并归还焦点、Tab 关闭（#127）。
 */
export function NextMenu({
  items,
  triggerLabel = "更多操作",
  triggerIcon,
  triggerVariant = "secondary",
  triggerSize = "icon",
  className,
}: NextMenuProps) {
  const uid = useId();
  const triggerId = `next-menu-trigger-${uid}`;
  const menuId = `next-menu-${uid}`;
  const triggerRef = useRef<HTMLButtonElement>(null);
  const popoverRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const enterModeRef = useRef<"first" | "last" | null>(null);
  const [open, setOpen] = useState(false);

  const getEnabledItems = useCallback(() => {
    const menu = menuRef.current;
    if (!menu) return [];
    return [...menu.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)')];
  }, []);

  const focusEdgeItem = useCallback(
    (edge: "first" | "last") => {
      const list = getEnabledItems();
      if (!list.length) {
        menuRef.current?.focus({ preventScroll: true });
        return;
      }
      const target = edge === "first" ? list[0] : list[list.length - 1];
      target.focus({ preventScroll: true });
    },
    [getEnabledItems],
  );

  useEffect(() => {
    const pop = popoverRef.current;
    if (!pop) return;
    const onToggle = (event: Event) => {
      const nextOpen = (event as ToggleEvent).newState === "open";
      setOpen(nextOpen);
      if (nextOpen) {
        if (triggerRef.current) placePopoverFallback(pop, triggerRef.current, 176);
        if (enterModeRef.current) {
          const mode = enterModeRef.current;
          enterModeRef.current = null;
          focusEdgeItem(mode);
        }
      } else {
        // 只在浮层确实已关闭时才清掉待处理的键盘进入模式（避免误伤紧接着的重新打开）。
        if (!isPopoverOpen(pop)) enterModeRef.current = null;
        if (menuRef.current?.contains(document.activeElement)) {
          triggerRef.current?.focus({ preventScroll: true });
        }
      }
    };
    pop.addEventListener("toggle", onToggle);
    return () => pop.removeEventListener("toggle", onToggle);
  }, [focusEdgeItem]);

  const handleTriggerKeyDown = (event: ReactKeyboardEvent<HTMLButtonElement>) => {
    const isOpen = isPopoverOpen(popoverRef.current);
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const mode = event.key === "ArrowUp" ? "last" : "first";
      if (isOpen) {
        focusEdgeItem(mode);
      } else {
        enterModeRef.current = mode;
        popoverRef.current?.showPopover?.();
      }
    } else if (event.key === "Enter" || event.key === " ") {
      if (!isOpen) enterModeRef.current = "first";
    }
  };

  const handleMenuKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      event.stopPropagation();
      popoverRef.current?.hidePopover?.();
      triggerRef.current?.focus({ preventScroll: true });
      return;
    }
    if (event.key === "Tab") {
      popoverRef.current?.hidePopover?.();
      return;
    }
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const list = getEnabledItems();
    if (!list.length) return;
    const current = list.indexOf(document.activeElement as HTMLButtonElement);
    let nextIndex = 0;
    if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = list.length - 1;
    } else if (event.key === "ArrowDown") {
      nextIndex = current < 0 ? 0 : (current + 1) % list.length;
    } else if (event.key === "ArrowUp") {
      nextIndex = current < 0 ? list.length - 1 : (current - 1 + list.length) % list.length;
    }
    list[nextIndex]?.focus({ preventScroll: true });
  };

  return (
    <>
      <NextButton
        ref={triggerRef}
        id={triggerId}
        variant={triggerVariant}
        size={triggerSize}
        className={className}
        aria-label={triggerLabel}
        title={triggerLabel}
        aria-haspopup="menu"
        aria-expanded={open}
        popoverTarget={menuId}
        onKeyDown={handleTriggerKeyDown}
      >
        {triggerIcon ?? <MoreHorizontal className="size-4" aria-hidden="true" />}
      </NextButton>
      <div id={menuId} ref={popoverRef} popover="auto" className="next-popover next-menu-popover">
        <div
          ref={menuRef}
          role="menu"
          tabIndex={-1}
          aria-labelledby={triggerId}
          className="next-menu-list"
          onKeyDown={handleMenuKeyDown}
        >
          {items.map((item) => (
            <button
              key={item.key}
              type="button"
              role="menuitem"
              disabled={item.disabled}
              aria-label={itemAriaLabel(item)}
              aria-describedby={item.disabled && item.reason ? `${triggerId}-reason-${item.key}` : undefined}
              data-feature={item.dataFeature}
              className={cn("next-menu-item")}
              onClick={() => {
                popoverRef.current?.hidePopover?.();
                item.onSelect();
              }}
            >
              {item.icon}
              <span className="next-menu-item-text">
                <span>{item.label}</span>
                {item.disabled && item.reason && <span id={`${triggerId}-reason-${item.key}`} className="next-menu-reason">{item.reason}</span>}
              </span>
            </button>
          ))}
        </div>
      </div>
    </>
  );
}

/** 无障碍名称必须以可见文字（标题加原因）开头；调用方给的主语（如卡片名）接在后面。 */
function itemAriaLabel(item: { label: ReactNode; ariaLabel?: string; disabled?: boolean; reason?: string }) {
  if (!item.ariaLabel || !(item.disabled && item.reason)) return item.ariaLabel;
  const label = typeof item.label === "string" ? item.label : "";
  const rest = label && item.ariaLabel.startsWith(label) ? item.ariaLabel.slice(label.length).trim() : item.ariaLabel;
  return `${label} ${item.reason}${rest ? ` ${rest}` : ""}`;
}
