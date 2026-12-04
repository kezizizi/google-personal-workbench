import { Children, Fragment, forwardRef, isValidElement, useEffect, useId, useImperativeHandle, useRef, useState, type ButtonHTMLAttributes, type ComponentProps, type ReactNode } from "react";
import * as CheckboxPrimitive from "@radix-ui/react-checkbox";
import * as ScrollAreaPrimitive from "@radix-ui/react-scroll-area";
import * as SelectPrimitive from "@radix-ui/react-select";
import * as SeparatorPrimitive from "@radix-ui/react-separator";
import * as SwitchPrimitive from "@radix-ui/react-switch";
import { cva } from "class-variance-authority";
import { Check, ChevronDown, ChevronUp } from "lucide-react";
import { cn } from "@/lib/utils";

export const buttonVariants = cva(
  "inline-flex shrink-0 items-center justify-center gap-2 rounded-pill font-medium transition-all duration-150 ease-out active:scale-[0.98] focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50",
  {
    variants: {
      variant: { primary: "bg-primary text-primary-foreground shadow-paper hover:bg-primary-hover hover:shadow-paper-hover", secondary: "border border-[var(--border-hairline)] bg-secondary hover:border-[var(--border-subtle)] hover:bg-muted", ghost: "hover:bg-secondary/80" },
      size: { default: "min-h-9 px-4 text-sm", sm: "min-h-8 px-3 text-xs", icon: "h-8 w-8" },
    },
    defaultVariants: { variant: "primary", size: "default" },
  },
);

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "ghost"; size?: "default" | "sm" | "icon" };

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button({ className, variant, size, type = "button", ...props }, ref) {
  return <button ref={ref} type={type} className={cn(buttonVariants({ variant, size }), className)} {...props} />;
});

export function Input({ className, ...props }: ComponentProps<"input">) {
  return <input className={cn("h-9 w-full min-w-0 rounded-input bg-input px-3 text-sm placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring", className)} {...props} />;
}

export function Textarea({ className, ...props }: ComponentProps<"textarea">) {
  return <textarea className={cn("w-full min-w-0 resize-y rounded-input border border-[var(--border-hairline)] bg-[var(--surface-paper-elevated)] px-3.5 py-2.5 text-sm leading-[1.7] tracking-[0.01em] shadow-paper transition-all duration-200 placeholder:text-muted-foreground hover:border-[var(--border-subtle)] focus-visible:border-[var(--border-focus)] focus-visible:ring-2 focus-visible:ring-ring/25 focus-visible:shadow-paper-hover", className)} {...props} />;
}

const badgeVariants = cva("inline-flex items-center gap-1.5 rounded-pill px-2.5 py-1 text-xs font-medium leading-tight tabular-nums transition-colors", {
  variants: { tone: { neutral: "border border-[var(--border-hairline)] bg-secondary text-slate", sage: "bg-accent text-accent-foreground shadow-paper", clay: "bg-clay-soft text-clay shadow-paper", amber: "bg-amber-soft text-amber shadow-paper" } },
  defaultVariants: { tone: "neutral" },
});

export function Badge({ children, tone, className }: { children: ReactNode; tone?: "neutral" | "sage" | "clay" | "amber"; className?: string }) {
  return <span className={cn(badgeVariants({ tone }), className)}>{children}</span>;
}

const selectClassName = "h-9 w-full min-w-0 rounded-input bg-input pl-3 pr-8 text-sm focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50";

type SelectOption = { value: string; label: string; disabled?: boolean };

function getSelectOptions(children: ReactNode): SelectOption[] {
  return Children.toArray(children).flatMap(child => {
    if (!isValidElement<ComponentProps<"option">>(child)) return [];
    if (child.type === Fragment) return getSelectOptions(child.props.children);
    if (child.type !== "option") return [];
    const text = Children.toArray(child.props.children).join("");
    return [{ value: String(child.props.value ?? text), label: child.props.label || text, disabled: child.props.disabled }];
  });
}

// Prefix every value so the legacy empty option is selectable and cannot collide with another item.
const toRadixValue = (value: string) => `option:${value}`;

export function Select(props: ComponentProps<"select">) {
  const options = getSelectOptions(props.children);
  const hasNativeOnlyOptions = Children.toArray(props.children).some(child => isValidElement(child) && child.type === "optgroup");
  if (props.multiple || (props.size ?? 0) > 1 || Array.isArray(props.value) || Array.isArray(props.defaultValue) || hasNativeOnlyOptions) {
    return <select {...props} className={cn(selectClassName, props.className)} />;
  }
  return <SingleSelect {...props} options={options} />;
}

function SingleSelect({ children, className, options, disabled, id, required, value, defaultValue, tabIndex, title, ref, onChange, ...props }:
  ComponentProps<"select"> & { options: SelectOption[] }) {
  const nativeSelect = useRef<HTMLSelectElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const [selected, setSelected] = useState(defaultValue == null ? undefined : String(defaultValue));
  const requestedValue = value == null ? selected : String(value);
  const selectedValue = options.find(item => item.value === requestedValue)?.value ?? options.find(item => !item.disabled)?.value;
  const ariaProps = Object.fromEntries(Object.entries(props).filter(([name]) => name.startsWith("aria-")));
  const controlled = value != null;
  useImperativeHandle(ref, () => nativeSelect.current!, []);
  useEffect(() => {
    if (controlled) return;
    const select = nativeSelect.current;
    const form = select?.form;
    if (!select || !form) return;
    const syncReset = () => queueMicrotask(() => setSelected(select.value));
    form.addEventListener("reset", syncReset);
    return () => form.removeEventListener("reset", syncReset);
  }, [controlled, props.form]);

  return <span className={cn("relative inline-flex min-w-0 items-center", className)}>
    <SelectPrimitive.Root disabled={disabled} value={selectedValue === undefined ? "" : toRadixValue(selectedValue)} onValueChange={(radixValue: string) => {
      const option = options.find(item => toRadixValue(item.value) === radixValue);
      const select = nativeSelect.current;
      if (!option || !select) return;
      select.value = option.value;
      select.dispatchEvent(new Event("change", { bubbles: true }));
    }}>
      <SelectPrimitive.Trigger ref={trigger} id={id} title={title} tabIndex={tabIndex} aria-required={required} {...ariaProps}
        className={cn(selectClassName, "flex items-center justify-between text-left [&>span]:truncate")}>
        <SelectPrimitive.Value />
        <SelectPrimitive.Icon asChild>
          <ChevronDown className="pointer-events-none absolute right-2 size-4 text-muted-foreground" aria-hidden="true" />
        </SelectPrimitive.Icon>
      </SelectPrimitive.Trigger>
      <SelectPrimitive.Portal>
        <SelectPrimitive.Content position="popper" sideOffset={4}
          className="z-[60] max-h-[var(--radix-select-content-available-height)] min-w-[var(--radix-select-trigger-width)] overflow-hidden rounded-input border border-border bg-popover text-sm text-[color:var(--popover-foreground)] shadow-dock">
          <SelectPrimitive.ScrollUpButton className="flex justify-center py-1"><ChevronUp className="size-4" /></SelectPrimitive.ScrollUpButton>
          <SelectPrimitive.Viewport className="p-1">
            {options.map(({ value, label, disabled }, index) => <SelectPrimitive.Item key={`${index}:${value}`} value={toRadixValue(value)} disabled={disabled}
              className="relative flex cursor-default select-none items-center rounded-input py-1.5 pl-2 pr-8 outline-none data-[disabled]:opacity-50 data-[highlighted]:bg-accent data-[highlighted]:text-accent-foreground">
              <SelectPrimitive.ItemText>{label}</SelectPrimitive.ItemText>
              <SelectPrimitive.ItemIndicator className="absolute right-2"><Check className="size-4" /></SelectPrimitive.ItemIndicator>
            </SelectPrimitive.Item>)}
          </SelectPrimitive.Viewport>
          <SelectPrimitive.ScrollDownButton className="flex justify-center py-1"><ChevronDown className="size-4" /></SelectPrimitive.ScrollDownButton>
        </SelectPrimitive.Content>
      </SelectPrimitive.Portal>
    </SelectPrimitive.Root>
    {/* Keep the original form value, required validation and React change event on a real select. */}
    <select {...props} ref={nativeSelect} value={controlled ? selectedValue ?? "" : undefined} defaultValue={defaultValue}
      disabled={disabled} required={required} onChange={event => {
        if (!controlled) setSelected(event.target.value);
        onChange?.(event);
      }}
      tabIndex={-1} aria-hidden="true" className="pointer-events-none absolute inset-0 h-full w-full opacity-0"
      onFocus={event => { props.onFocus?.(event); trigger.current?.focus(); }}>{children}</select>
  </span>;
}

export function Switch({ checked, onCheckedChange, label, disabled, id }: { checked: boolean; onCheckedChange: (value: boolean) => void; label: string; disabled?: boolean; id?: string }) {
  const generatedId = useId();
  const controlId = id ?? generatedId;
  return <label htmlFor={controlId} className={cn("inline-flex items-center gap-2", !disabled && "cursor-pointer")}>
    <SwitchPrimitive.Root id={controlId} checked={checked} onCheckedChange={onCheckedChange} disabled={disabled}
      className="flex h-6 w-11 shrink-0 items-center rounded-pill bg-input p-1 focus-visible:ring-2 focus-visible:ring-ring data-[state=checked]:bg-primary disabled:opacity-50">
      <SwitchPrimitive.Thumb className="block size-4 rounded-pill bg-popover shadow-paper transition-transform data-[state=checked]:translate-x-5" />
    </SwitchPrimitive.Root>
    <span>{label}</span>
  </label>;
}

export function Checkbox({ checked, onChange, label, disabled }: { checked: boolean; onChange: (value: boolean) => void; label: string; disabled?: boolean }) {
  const id = useId();
  return <label htmlFor={id} className="inline-flex cursor-pointer items-center gap-2">
    <CheckboxPrimitive.Root id={id} checked={checked} disabled={disabled} onCheckedChange={(value: boolean | "indeterminate") => onChange(value === true)}
      className="flex size-4 shrink-0 items-center justify-center rounded border border-ring focus-visible:ring-2 focus-visible:ring-ring data-[state=checked]:bg-primary data-[state=checked]:text-primary-foreground">
      <CheckboxPrimitive.Indicator><Check aria-hidden="true" className="size-3.5" /></CheckboxPrimitive.Indicator>
    </CheckboxPrimitive.Root>
    <span>{label}</span>
  </label>;
}

export function Separator() {
  return <SeparatorPrimitive.Root className="h-px w-full shrink-0 bg-border" />;
}

export function ScrollArea({ children, className }: { children: ReactNode; className?: string }) {
  return <ScrollAreaPrimitive.Root className={cn("relative grid min-h-0 min-w-0 overflow-hidden", className)}>
    <ScrollAreaPrimitive.Viewport className="min-h-0 min-w-0 rounded-[inherit] [gap:inherit] [&>div]:!grid [&>div]:[gap:inherit]">
      {children}
    </ScrollAreaPrimitive.Viewport>
    <ScrollAreaPrimitive.Scrollbar orientation="vertical" className="flex w-2 touch-none select-none p-0.5">
      <ScrollAreaPrimitive.Thumb className="relative flex-1 rounded-pill bg-muted-foreground" />
    </ScrollAreaPrimitive.Scrollbar>
    <ScrollAreaPrimitive.Scrollbar orientation="horizontal" className="flex h-2 touch-none select-none flex-col p-0.5">
      <ScrollAreaPrimitive.Thumb className="relative flex-1 rounded-pill bg-muted-foreground" />
    </ScrollAreaPrimitive.Scrollbar>
    <ScrollAreaPrimitive.Corner />
  </ScrollAreaPrimitive.Root>;
}
