import type { ReactNode } from "react";
import * as ScrollAreaPrimitive from "@radix-ui/react-scroll-area";
import { cn } from "@/lib/utils";

export function ScrollArea({ children, className }: { children: ReactNode; className?: string }) {
  return <ScrollAreaPrimitive.Root className={cn("relative grid min-h-0 min-w-0 overflow-hidden", className)}>
    <ScrollAreaPrimitive.Viewport className="min-h-0 min-w-0 rounded-[inherit] [gap:inherit] [&>div]:!grid [&>div]:[gap:inherit]">
      {children}
    </ScrollAreaPrimitive.Viewport>
    <ScrollAreaPrimitive.Scrollbar orientation="vertical" className="flex w-2 touch-none select-none p-0.5">
      <ScrollAreaPrimitive.Thumb className="relative flex-1 rounded-full bg-ink-faint" />
    </ScrollAreaPrimitive.Scrollbar>
    <ScrollAreaPrimitive.Scrollbar orientation="horizontal" className="flex h-2 touch-none select-none flex-col p-0.5">
      <ScrollAreaPrimitive.Thumb className="relative flex-1 rounded-full bg-ink-faint" />
    </ScrollAreaPrimitive.Scrollbar>
    <ScrollAreaPrimitive.Corner />
  </ScrollAreaPrimitive.Root>;
}
