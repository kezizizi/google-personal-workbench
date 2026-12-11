import { forwardRef, type InputHTMLAttributes, type ReactNode } from "react";
import { cn } from "@/lib/utils";

export interface NextCheckboxProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "onChange"> {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  /** 可见标签；省略时请用 aria-label 提供名称。 */
  label?: ReactNode;
}

/** 复选框：原生 <input type="checkbox">，选中态按 DESIGN.md §2.2（深松绿底 + 对勾）。 */
export const NextCheckbox = forwardRef<HTMLInputElement, NextCheckboxProps>(function NextCheckbox(
  { checked, onCheckedChange, label, className, ...props },
  ref,
) {
  return (
    <label className={cn("next-check", props.disabled && "is-disabled", className)}>
      <input
        ref={ref}
        type="checkbox"
        className="next-check-input"
        checked={checked}
        onChange={(event) => onCheckedChange(event.target.checked)}
        {...props}
      />
      {label !== undefined && <span className="next-check-label">{label}</span>}
    </label>
  );
});
