import type { ProgressHTMLAttributes } from "react";
import { cn } from "@/lib/utils";

export interface NextProgressProps extends Omit<ProgressHTMLAttributes<HTMLProgressElement>, "value" | "max"> {
  /** 0 到 max；省略表示不确定进度。 */
  value?: number;
  max?: number;
  "aria-label": string;
}

/** 进度条：原生 <progress>（role=progressbar），深松绿填充。 */
export function NextProgress({ value, max = 100, className, ...props }: NextProgressProps) {
  return <progress className={cn("next-progress", className)} value={value} max={max} {...props} />;
}
