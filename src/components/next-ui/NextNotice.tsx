import type { HTMLAttributes, ReactNode } from "react";
import { cn } from "@/lib/utils";

export interface NextNoticeProps extends Omit<HTMLAttributes<HTMLDivElement>, "role"> {
  /** info：中性说明；success：已完成；danger：出错（role=alert）；attention：需要你介入（淡紫）。 */
  tone?: "info" | "success" | "danger" | "attention";
  /** 右侧的操作按钮，例如「重试」。 */
  action?: ReactNode;
  children: ReactNode;
}

/** 提示条：一行说明 + 可选操作。出错用 role="alert"，其余 role="status"。 */
export function NextNotice({ tone = "info", action, className, children, ...props }: NextNoticeProps) {
  return (
    <div className={cn("next-notice", `is-${tone}`, className)} role={tone === "danger" ? "alert" : "status"} {...props}>
      <div className="next-notice-text">{children}</div>
      {action}
    </div>
  );
}
