import { Children, Fragment, isValidElement, useEffect, useImperativeHandle, useRef, useState, type ComponentProps, type ReactNode } from "react";
import * as SelectPrimitive from "@radix-ui/react-select";
import { Check, ChevronDown, ChevronUp } from "lucide-react";
import { cn } from "@/lib/utils";
import { fieldClassName } from "./field-styles";

const selectClassName = cn(fieldClassName, "h-9 pl-2.5 pr-8");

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
  const ariaProps = Object.fromEntries(Object.entries(props).filter(([name]) => name.startsWith("aria-") || name === "data-feature"));
  const nativeProps = Object.fromEntries(Object.entries(props).filter(([name]) => name !== "data-feature"));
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
          className="z-popover max-h-[var(--radix-select-content-available-height)] min-w-[var(--radix-select-trigger-width)] overflow-hidden rounded-md border border-hairline bg-popover text-sm text-foreground shadow-overlay">
          <SelectPrimitive.ScrollUpButton className="flex justify-center py-1"><ChevronUp className="size-4" /></SelectPrimitive.ScrollUpButton>
          <SelectPrimitive.Viewport className="p-1">
            {options.map(({ value, label, disabled }, index) => <SelectPrimitive.Item key={`${index}:${value}`} value={toRadixValue(value)} disabled={disabled}
              className="relative flex cursor-default select-none items-center rounded-sm py-1.5 pl-2 pr-8 outline-none data-[disabled]:opacity-50 data-[highlighted]:bg-fill">
              <SelectPrimitive.ItemText>{label}</SelectPrimitive.ItemText>
              <SelectPrimitive.ItemIndicator className="absolute right-2"><Check className="size-4" /></SelectPrimitive.ItemIndicator>
            </SelectPrimitive.Item>)}
          </SelectPrimitive.Viewport>
          <SelectPrimitive.ScrollDownButton className="flex justify-center py-1"><ChevronDown className="size-4" /></SelectPrimitive.ScrollDownButton>
        </SelectPrimitive.Content>
      </SelectPrimitive.Portal>
    </SelectPrimitive.Root>
    {/* Keep the original form value, required validation and React change event on a real select. */}
    <select {...nativeProps} ref={nativeSelect} value={controlled ? selectedValue ?? "" : undefined} defaultValue={defaultValue}
      disabled={disabled} required={required} onChange={event => {
        if (!controlled) setSelected(event.target.value);
        onChange?.(event);
      }}
      tabIndex={-1} aria-hidden="true" className="pointer-events-none absolute inset-0 h-full w-full opacity-0"
      onFocus={event => { props.onFocus?.(event); trigger.current?.focus(); }}>{children}</select>
  </span>;
}
