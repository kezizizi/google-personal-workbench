import type { SelectHTMLAttributes } from "react";
import { cn } from "@/lib/utils";

export interface NextSelectProps extends SelectHTMLAttributes<HTMLSelectElement> {
  variant?: "field" | "pill";
}

/** 新版页面统一下拉菜单组件（DESIGN.md §5.9：appearance: base-select + 原生回退，UX-01）。 */
export function NextSelect({ variant = "field", className, children, ...props }: NextSelectProps) {
  const baseClass = variant === "pill" ? "next-pill-select" : "next-field-select";
  return (
    <select className={cn(baseClass, className)} {...props}>
      {children}
    </select>
  );
}
