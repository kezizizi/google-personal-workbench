import type { ReactNode } from "react";
import * as TabsPrimitive from "@radix-ui/react-tabs";
import { cn } from "@/lib/utils";

/** 视图标签：下划线式，当前项用墨色字 + 墨色下划线。 */
export function Tabs({ items, value, onChange, children, label = "切换内容" }: { items: readonly { value: string; label: string }[]; value: string; onChange: (value: string) => void; children: ReactNode; label?: string }) {
  return <TabsPrimitive.Root value={value} onValueChange={onChange}>
    <TabsPrimitive.List aria-label={label} className="mb-5 flex flex-wrap gap-x-1 border-b border-hairline">
      {items.map(item => <TabsPrimitive.Trigger key={item.value} value={item.value}
        className={cn("-mb-px border-b-2 px-2.5 py-2 text-sm font-medium transition-colors",
          value === item.value ? "border-foreground text-foreground" : "border-transparent text-ink-muted hover:text-foreground")}>
        {item.label}
      </TabsPrimitive.Trigger>)}
    </TabsPrimitive.List>
    <TabsPrimitive.Content value={value}>{children}</TabsPrimitive.Content>
  </TabsPrimitive.Root>;
}
