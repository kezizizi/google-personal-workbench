import { cloneElement, isValidElement, useEffect, useId, useState, type ReactElement, type ReactNode } from "react";
import { cn } from "@/lib/utils";

/** 常驻在控件旁的一行禁用原因；控件用 aria-describedby 指向它的 id。 */
export function NextDisabledReason({ id, children, className }: { id?: string; children: ReactNode; className?: string }) {
  return (
    <span id={id} className={cn("next-disabled-reason", className)}>
      {children}
    </span>
  );
}

/**
 * 禁用原因气泡：包住一个控件，reason 有值时在悬停或键盘聚焦时显示原因，
 * 并给子控件加 aria-describedby。禁用的原生按钮收不到焦点与悬停，所以由外层 span 承接（tabIndex=0）。
 * Esc 可临时收起气泡（WCAG 1.4.13）。reason 为空时原样渲染子控件。
 */
export function NextReason({ reason, children }: { reason?: string; children: ReactElement<{ "aria-describedby"?: string }> }) {
  const id = useId();
  const [dismissed, setDismissed] = useState(false);
  useEffect(() => setDismissed(false), [reason]);
  if (!reason || !isValidElement(children)) return children;
  return (
    <span
      className="next-reason"
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.key === "Escape") setDismissed(true);
      }}
      onBlur={() => setDismissed(false)}
      onMouseLeave={() => setDismissed(false)}
    >
      {cloneElement(children, { "aria-describedby": id })}
      <span id={id} role="tooltip" className="next-reason-tip" hidden={dismissed}>
        {reason}
      </span>
    </span>
  );
}
