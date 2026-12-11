import type { HTMLAttributes, ReactNode } from "react";
import { cn } from "@/lib/utils";

export interface NextEmptyProps extends Omit<HTMLAttributes<HTMLElement>, "title"> {
  /** inline：一行小号说明；plain：正文字号的一行说明；card：带可选操作的横条；panel：标题 + 说明 + 操作。 */
  variant?: "inline" | "plain" | "card" | "panel";
  title?: ReactNode;
  /** panel 变体的说明文字。 */
  description?: ReactNode;
  action?: ReactNode;
  children?: ReactNode;
}

/** 空状态：说明现在为什么是空的，并在可能时给出下一步。 */
export function NextEmpty({ variant = "inline", title, description, action, className, children, ...props }: NextEmptyProps) {
  if (variant === "panel") {
    return (
      <section className={cn("next-empty-panel", className)} {...props}>
        {title && <h2 className="next-empty-title">{title}</h2>}
        {(description ?? children) && <p className="next-empty-desc">{description ?? children}</p>}
        {action}
      </section>
    );
  }
  if (variant === "card") {
    return (
      <div className={cn("next-empty-card", className)} {...props}>
        <p className="next-empty-text">{children}</p>
        {action}
      </div>
    );
  }
  if (variant === "plain") {
    return (
      <p className={cn("next-empty-text", className)} {...props}>
        {children}
      </p>
    );
  }
  return (
    <p className={cn("next-empty-inline", className)} {...props}>
      {children}
    </p>
  );
}
