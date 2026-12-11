import { useRef, type HTMLAttributes, type KeyboardEvent, type ReactNode } from "react";
import { cn } from "@/lib/utils";

export interface NextSegmentOption<T extends string> {
  value: T;
  label: ReactNode;
  disabled?: boolean;
  "data-feature"?: string;
  "aria-label"?: string;
}

export interface NextSegmentedProps<T extends string> extends Omit<HTMLAttributes<HTMLDivElement>, "onChange" | "role"> {
  options: NextSegmentOption<T>[];
  value: T;
  onValueChange: (value: T) => void;
  "aria-label": string;
}

/** 分段按钮（role="radiogroup"）：选中态按 DESIGN.md §2.2；方向键切换。 */
export function NextSegmented<T extends string>({ options, value, onValueChange, className, ...props }: NextSegmentedProps<T>) {
  const groupRef = useRef<HTMLDivElement>(null);

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const keys = ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"];
    if (!keys.includes(event.key)) return;
    const enabled = options.filter((option) => !option.disabled);
    if (!enabled.length) return;
    event.preventDefault();
    const current = enabled.findIndex((option) => option.value === value);
    const forward = event.key === "ArrowRight" || event.key === "ArrowDown";
    const target = enabled[(current + (forward ? 1 : -1) + enabled.length) % enabled.length];
    onValueChange(target.value);
    groupRef.current?.querySelector<HTMLButtonElement>(`[data-seg-value="${CSS.escape(target.value)}"]`)?.focus();
  }

  return (
    <div ref={groupRef} role="radiogroup" className={cn("next-seg", className)} onKeyDown={onKeyDown} {...props}>
      {options.map(({ value: optionValue, label, disabled, ...rest }) => {
        const selected = optionValue === value;
        return (
          <button
            key={optionValue}
            type="button"
            role="radio"
            aria-checked={selected}
            data-seg-value={optionValue}
            tabIndex={selected ? 0 : -1}
            disabled={disabled}
            className="next-seg-btn"
            onClick={() => onValueChange(optionValue)}
            {...rest}
          >
            {label}
          </button>
        );
      })}
    </div>
  );
}
