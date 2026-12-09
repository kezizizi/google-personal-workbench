import { useId } from "react";
import * as SwitchPrimitive from "@radix-ui/react-switch";
import { cn } from "@/lib/utils";

export function Switch({ checked, onCheckedChange, label, disabled, id }: { checked: boolean; onCheckedChange: (value: boolean) => void; label: string; disabled?: boolean; id?: string }) {
  const generatedId = useId();
  const controlId = id ?? generatedId;
  return <label htmlFor={controlId} className={cn("inline-flex items-center gap-2", !disabled && "cursor-pointer")}>
    <SwitchPrimitive.Root id={controlId} checked={checked} onCheckedChange={onCheckedChange} disabled={disabled}
      className="flex h-5 w-9 shrink-0 items-center rounded-full bg-strong p-0.5 transition-colors data-[state=checked]:bg-primary disabled:opacity-50">
      <SwitchPrimitive.Thumb className="block size-4 rounded-full bg-card shadow-raised transition-transform data-[state=checked]:translate-x-4" />
    </SwitchPrimitive.Root>
    <span>{label}</span>
  </label>;
}
