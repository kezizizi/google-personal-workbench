import { forwardRef, type ButtonHTMLAttributes } from "react";
import { cn } from "@/lib/utils";

export interface NextSwitchProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "onChange" | "role"> {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
}

/** 开关（role="switch"）。名称用 aria-label 或 aria-labelledby 提供。 */
export const NextSwitch = forwardRef<HTMLButtonElement, NextSwitchProps>(function NextSwitch(
  { checked, onCheckedChange, className, onClick, ...props },
  ref,
) {
  return (
    <button
      ref={ref}
      type="button"
      role="switch"
      aria-checked={checked}
      className={cn("next-switch-track", className)}
      onClick={(event) => {
        onClick?.(event);
        if (!event.defaultPrevented) onCheckedChange(!checked);
      }}
      {...props}
    >
      <span className="next-switch-thumb" />
    </button>
  );
});
