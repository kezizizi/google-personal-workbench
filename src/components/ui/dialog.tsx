import { useRef, type ReactNode } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { Button } from "./button";
import { cn } from "@/lib/utils";

interface OverlayProps { title: string; onClose: () => void; children: ReactNode; sheet?: boolean; wide?: boolean; full?: boolean }

function Overlay({ title, onClose, children, sheet, wide, full }: OverlayProps) {
  const opener = useRef<HTMLElement | null>(null);

  return <DialogPrimitive.Root open onOpenChange={(open: boolean) => { if (!open) onClose(); }}>
    <DialogPrimitive.Portal>
      <DialogPrimitive.Overlay className="fixed inset-0 z-overlay bg-foreground/20 transition-opacity" />
      <DialogPrimitive.Content aria-modal="true" aria-describedby={undefined}
        onOpenAutoFocus={() => {
          opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
        }}
        onCloseAutoFocus={(event: Event) => {
          event.preventDefault();
          if (document.activeElement === document.body && opener.current?.isConnected) opener.current.focus();
        }}
        className={cn("fixed z-overlay flex flex-col border border-hairline bg-popover text-foreground shadow-overlay outline-none",
          sheet ? "inset-y-0 right-0 w-full max-w-xl animate-sheet-in" : "left-1/2 top-1/2 max-h-dialog w-[calc(100%_-_2rem)] max-w-lg rounded-xl animate-dialog-in",
          wide && "max-w-3xl", full && "max-w-[96vw] 2xl:max-w-[110rem]")}>
        <header className="flex shrink-0 items-center justify-between gap-4 px-6 py-4">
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

/** 对话框：只放短确认与短表单（新建、编辑日程、分类、首次设置）。成块的功能放进固定区域页面。 */
export const Dialog = (props: Omit<OverlayProps, "sheet">) => <Overlay {...props} />;
/** 侧栏面板：辅助内容（每日简报、AI 助手），不承载主流程。 */
export const Sheet = (props: Omit<OverlayProps, "sheet">) => <Overlay {...props} sheet />;
