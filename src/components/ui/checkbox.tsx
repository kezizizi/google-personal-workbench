import { useId } from "react";
import * as CheckboxPrimitive from "@radix-ui/react-checkbox";
import { Check } from "lucide-react";

export function Checkbox({ checked, onChange, label, disabled }: { checked: boolean; onChange: (value: boolean) => void; label: string; disabled?: boolean }) {
  const id = useId();
  return <label htmlFor={id} className="inline-flex cursor-pointer items-center gap-2">
    <CheckboxPrimitive.Root id={id} checked={checked} disabled={disabled} onCheckedChange={(value: boolean | "indeterminate") => onChange(value === true)}
      className="flex size-4 shrink-0 items-center justify-center rounded border border-strong bg-input transition-colors data-[state=checked]:border-primary data-[state=checked]:bg-primary data-[state=checked]:text-primary-foreground disabled:opacity-50">
      <CheckboxPrimitive.Indicator><Check aria-hidden="true" className="size-3.5" /></CheckboxPrimitive.Indicator>
    </CheckboxPrimitive.Root>
    <span>{label}</span>
  </label>;
}
