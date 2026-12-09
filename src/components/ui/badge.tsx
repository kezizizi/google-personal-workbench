import type { ReactNode } from "react";
import { cva } from "class-variance-authority";
import { cn } from "@/lib/utils";

/** 徽章：状态与标签。软底配深色字，不用同色系浅字。 */
const badgeVariants = cva("inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium tabular-nums", {
  variants: {
    tone: {
      neutral: "bg-fill text-ink-secondary",
      info: "bg-accent text-accent-foreground",
      success: "bg-success-soft text-success",
      attention: "bg-attention-soft text-attention",
      danger: "bg-danger-soft text-danger",
    },
  },
  defaultVariants: { tone: "neutral" },
});

export type BadgeTone = "neutral" | "info" | "success" | "attention" | "danger";

export function Badge({ children, tone, className }: { children: ReactNode; tone?: BadgeTone; className?: string }) {
  return <span className={cn(badgeVariants({ tone }), className)}>{children}</span>;
}
