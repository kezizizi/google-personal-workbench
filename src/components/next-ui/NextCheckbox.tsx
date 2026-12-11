import { forwardRef, type InputHTMLAttributes, type ReactNode } from "react";
import { cn } from "@/lib/utils";

export interface NextCheckboxProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "onChange" | "checked"> {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  /** 可见标签，同时是控件的可访问名称；省略时请用 aria-label 提供名称。 */
  label?: ReactNode;
  /** 标签前的附加内容（例如分类色点）。 */
  adornment?: ReactNode;
}

/** 勾选框：原生 <input type="checkbox">（键盘、读屏零成本），样式统一；选中态用深松绿。 */
export const NextCheckbox = forwardRef<HTMLInputElement, NextCheckboxProps>(function NextCheckbox(
  { checked, onCheckedChange, label, adornment, className, disabled, ...props },
  ref,
) {
  return (
    <label className={cn("next-check", disabled && "is-disabled", className)}>
      <input
        ref={ref}
        type="checkbox"
        className="next-check-input"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onCheckedChange(event.target.checked)}
        {...props}
      />
      {adornment}
      {label !== undefined && <span className="next-check-label">{label}</span>}
    </label>
  );
});
