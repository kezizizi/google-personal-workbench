import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { NextButton, type NextButtonProps } from "./NextButton";
import { isPopoverOpen, placePopoverFallback } from "./popover";

export interface NextPopoverProps {
  /** 触发按钮的内容。 */
  trigger: ReactNode;
  /** 触发按钮的可访问名称（含摘要，例如「分类，已隐藏 2 个」）。 */
  triggerLabel: string;
  triggerVariant?: NextButtonProps["variant"];
  triggerSize?: NextButtonProps["size"];
  /** 透传到触发按钮（data-feature 等）。 */
  triggerProps?: Omit<NextButtonProps, "variant" | "size" | "aria-label" | "children">;
  /** 浮层面板的可访问名称。 */
  panelLabel: string;
  /** 面板内容；传函数可拿到 close() 在选择后收起。 */
  children: ReactNode | ((close: () => void) => ReactNode);
  width?: number;
  className?: string;
}

/**
 * 通用浮层：原生 popover="auto"（点外面、Esc 自动收起并归还焦点）+ 触发按钮。
 * 菜单（命令列表）用 NextMenu；需要放勾选框、说明文字等自由内容时用它。
 */
export function NextPopover({
  trigger,
  triggerLabel,
  triggerVariant = "secondary",
  triggerSize = "sm",
  triggerProps,
  panelLabel,
  children,
  width = 264,
  className,
}: NextPopoverProps) {
  const uid = useId();
  const panelId = `next-popover-${uid}`;
  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const pop = panelRef.current;
    if (!pop) return;
    const onToggle = (event: Event) => {
      const nextOpen = (event as ToggleEvent).newState === "open";
      setOpen(nextOpen);
      if (nextOpen) {
        if (triggerRef.current) placePopoverFallback(pop, triggerRef.current, width);
      } else if (pop.contains(document.activeElement)) {
        triggerRef.current?.focus({ preventScroll: true });
      }
    };
    pop.addEventListener("toggle", onToggle);
    return () => pop.removeEventListener("toggle", onToggle);
  }, [width]);

  const close = () => {
    if (isPopoverOpen(panelRef.current)) panelRef.current?.hidePopover?.();
  };

  return (
    <>
      <NextButton
        ref={triggerRef}
        variant={triggerVariant}
        size={triggerSize}
        aria-label={triggerLabel}
        aria-haspopup="dialog"
        aria-expanded={open}
        popoverTarget={panelId}
        {...triggerProps}
      >
        {trigger}
      </NextButton>
      <div
        id={panelId}
        ref={panelRef}
        popover="auto"
        role="group"
        aria-label={panelLabel}
        className={["next-popover", "next-popover-panel", className].filter(Boolean).join(" ")}
        style={{ width }}
      >
        {typeof children === "function" ? children(close) : children}
      </div>
    </>
  );
}
