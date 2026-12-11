import { forwardRef, type ButtonHTMLAttributes } from "react";
import { cn } from "@/lib/utils";

export type NextButtonVariant = "primary" | "secondary" | "ghost" | "danger-solid" | "danger-outline";
export type NextButtonSize = "sm" | "md" | "icon";

export interface NextButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: NextButtonVariant;
  /** md 为默认 40px；sm 34px；icon 为 34px 方形图标按钮（须带 aria-label）。 */
  size?: NextButtonSize;
}

/** 新版页面唯一的按钮实现：每个任务区最多一个 primary（DESIGN.md §5）。 */
export const NextButton = forwardRef<HTMLButtonElement, NextButtonProps>(function NextButton(
  { variant = "secondary", size = "md", type = "button", className, ...props },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      className={cn(
        "next-btn",
        `next-btn-${variant}`,
        size === "sm" && "next-btn-sm",
        size === "icon" && "next-btn-icon",
        className,
      )}
      {...props}
    />
  );
});
