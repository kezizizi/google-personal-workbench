import { useRef, type ReactElement, type ReactNode } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import * as TabsPrimitive from "@radix-ui/react-tabs";
import * as TooltipPrimitive from "@radix-ui/react-tooltip";
import { X } from "lucide-react";
import { buttonVariants, Button } from "./controls";
import { cn } from "@/lib/utils";

interface OverlayProps { title: string; onClose: () => void; children: ReactNode; sheet?: boolean; wide?: boolean }

function Overlay({ title, onClose, children, sheet, wide }: OverlayProps) {
  const opener = useRef<HTMLElement | null>(null);

  return <DialogPrimitive.Root open onOpenChange={(open: boolean) => { if (!open) onClose(); }}>
    <DialogPrimitive.Portal>
      <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-[color-mix(in_srgb,var(--foreground)_22%,transparent)] backdrop-blur-[2px] transition-opacity" />
      <DialogPrimitive.Content aria-modal="true" aria-describedby={undefined}
        onOpenAutoFocus={() => {
          opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
        }}
        onCloseAutoFocus={(event: Event) => {
          event.preventDefault();
          if (document.activeElement === document.body && opener.current?.isConnected) opener.current.focus();
        }}
        className={cn("fixed z-50 flex flex-col border border-[var(--border-hairline)] bg-popover text-[color:var(--popover-foreground)] shadow-dock outline-none",
          sheet ? "inset-y-0 right-0 w-full max-w-xl animate-sheet-in" : "left-1/2 top-1/2 max-h-[90dvh] w-[calc(100%_-_2rem)] max-w-lg rounded-panel animate-dialog-in",
          wide && "max-w-3xl")}>
        <header className="flex shrink-0 items-center justify-between gap-4 px-6 py-5">
          <DialogPrimitive.Title className="text-lg font-semibold">{title}</DialogPrimitive.Title>
          <DialogPrimitive.Close asChild>
            <Button size="icon" variant="ghost" aria-label="关闭"><X className="size-4" /></Button>
          </DialogPrimitive.Close>
        </header>
        <div className="min-h-0 overflow-auto px-6 pb-6">{children}</div>
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  </DialogPrimitive.Root>;
}

export const Dialog = (props: Omit<OverlayProps, "sheet">) => <Overlay {...props} />;
export const Sheet = (props: Omit<OverlayProps, "sheet">) => <Overlay {...props} sheet />;

export function Tooltip({ label, children }: { label: string; children: ReactElement }) {
  return <TooltipPrimitive.Provider delayDuration={0}>
    <TooltipPrimitive.Root>
      <TooltipPrimitive.Trigger asChild>{children}</TooltipPrimitive.Trigger>
      <TooltipPrimitive.Portal>
        <TooltipPrimitive.Content sideOffset={6} className="z-[60] rounded-input bg-foreground px-2 py-1 text-xs text-primary-foreground">
          {label}
        </TooltipPrimitive.Content>
      </TooltipPrimitive.Portal>
    </TooltipPrimitive.Root>
  </TooltipPrimitive.Provider>;
}

export function Tabs({ items, value, onChange, children }: { items: readonly { value: string; label: string }[]; value: string; onChange: (value: string) => void; children: ReactNode }) {
  return <TabsPrimitive.Root value={value} onValueChange={onChange}>
    <TabsPrimitive.List aria-label="切换内容" className="mb-4 flex flex-wrap gap-1 rounded-input bg-secondary p-1">
      {items.map(item => <TabsPrimitive.Trigger key={item.value} value={item.value}
        className={buttonVariants({ size: "sm", variant: value === item.value ? "primary" : "ghost" })}>
        {item.label}
      </TabsPrimitive.Trigger>)}
    </TabsPrimitive.List>
    <TabsPrimitive.Content value={value}>{children}</TabsPrimitive.Content>
  </TabsPrimitive.Root>;
}
