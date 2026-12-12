import { cloneElement, isValidElement, useId, type ReactElement, type ReactNode } from "react";
import { cn } from "@/lib/utils";
import { NextButton, NextDisabledReason, NextNotice, type NextButtonProps } from "./next-ui";

/** 设置页共用的小零件：只做布局与「禁用必须写明原因」的约定，控件本身全部来自 next-ui。 */

/** 按钮：reason 有值时按钮禁用，并在旁边常驻写出原因（aria-describedby 关联）。 */
export function ReasonButton({ reason, disabled, children, ...props }: NextButtonProps & { reason?: string }) {
  const id = useId();
  const blocked = !!reason;
  return <span className="next-settings-action">
    <NextButton {...props} disabled={disabled || blocked} aria-describedby={blocked ? id : props["aria-describedby"]}>{children}</NextButton>
    {blocked && <NextDisabledReason id={id}>{reason}</NextDisabledReason>}
  </span>;
}

/** 带标签的表单行。hint 是常驻的辅助说明；只有单个禁用控件会自动用 aria-describedby 关联它（读屏能读到禁用原因）。 */
export function SettingsField({ label, hint, children, className }: { label: string; hint?: ReactNode; children: ReactNode; className?: string }) {
  const hintId = useId();
  return <div className={cn("next-settings-field", className)}>
    <label className="next-settings-label">
      <span>{label}</span>
      {hint && isValidElement(children) && !(children.props as { "aria-describedby"?: string })["aria-describedby"]
        && (children.props as { disabled?: boolean }).disabled
        ? cloneElement(children as ReactElement<{ "aria-describedby"?: string }>, { "aria-describedby": hintId })
        : children}
    </label>
    {hint && <p id={hintId} className="next-settings-hint">{hint}</p>}
  </div>;
}

/** 面板里的一个分区：标题固定用 h3（页面 h1 → 面板 h2 → 分区 h3，不跳级）。 */
export function SettingsSection({ title, description, actions, children, label, className, ...rest }: {
  title: string; description?: ReactNode; actions?: ReactNode; children: ReactNode; label?: string; className?: string; "data-feature"?: string;
}) {
  return <section className={cn("next-settings-section", className)} aria-label={label ?? title} {...rest}>
    <header className="next-settings-section-head">
      <div className="min-w-0">
        <h3 className="next-settings-h3">{title}</h3>
        {description && <p className="next-settings-hint">{description}</p>}
      </div>
      {actions}
    </header>
    {children}
  </section>;
}

export type PillTone = "neutral" | "success" | "attention" | "danger" | "info";
export function Pill({ tone = "neutral", children, className }: { tone?: PillTone; children: ReactNode; className?: string }) {
  return <span className={cn("next-settings-pill", `is-${tone}`, className)}>{children}</span>;
}

/** 出错与结果提示：错误用 danger（role=alert），其余用 info。 */
export function SettingsNotice({ error, message }: { error?: string; message?: string }) {
  if (error) return <NextNotice tone="danger">{error}</NextNotice>;
  if (message) return <NextNotice tone="info">{message}</NextNotice>;
  return null;
}

/** 二次确认条：危险操作先说明后果，再给「确认 / 取消」。 */
export function ConfirmBar({ label, lines, confirmLabel, busy, danger, onConfirm, onCancel, children }: {
  label: string; lines: string[]; confirmLabel: string; busy?: boolean; danger?: boolean;
  onConfirm: () => void; onCancel: () => void; children?: ReactNode;
}) {
  return <div role="group" aria-label={label} className="next-settings-confirm">
    {lines.map(line => <p key={line} className="next-settings-confirm-line">{line}</p>)}
    {children}
    <div className="next-settings-row">
      <NextButton size="sm" variant={danger ? "danger-solid" : "primary"} disabled={busy} onClick={onConfirm}>{busy ? "处理中…" : confirmLabel}</NextButton>
      <NextButton size="sm" variant="ghost" disabled={busy} onClick={onCancel}>取消</NextButton>
    </div>
  </div>;
}
