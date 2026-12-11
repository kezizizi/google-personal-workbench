import { useEffect, useId, useRef, type DialogHTMLAttributes, type ReactNode } from "react";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";
import { NextButton } from "./NextButton";

export interface NextDrawerProps extends Omit<DialogHTMLAttributes<HTMLDialogElement>, "title" | "open" | "onClose"> {
  open: boolean;
  title: ReactNode;
  onClose: () => void;
  children: ReactNode;
}

/**
 * 右侧滑出的抽屉：原生 <dialog> + showModal()（Top Layer、Esc 关闭、焦点归还），手机上占满宽度。
 * 与 NextDialog 的区别：关闭后内容仍保持挂载，所以抽屉里没写完的文字、进行中的任务状态不会丢。
 */
export function NextDrawer({ open, title, onClose, className, children, ...props }: NextDrawerProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const programmaticCloseRef = useRef(false);
  const openerRef = useRef<HTMLElement | null>(null);
  const titleId = useId();
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    const el = dialogRef.current;
    if (!el) return;
    if (open && !el.open) {
      openerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      el.showModal();
    } else if (!open && el.open) {
      programmaticCloseRef.current = true;
      el.close();
    }
  }, [open]);

  useEffect(() => {
    const el = dialogRef.current;
    if (!el) return;
    const handleClose = () => {
      const opener = openerRef.current;
      openerRef.current = null;
      const active = document.activeElement;
      const focusLost = !active || active === document.body || el.contains(active);
      if (opener?.isConnected && focusLost) opener.focus({ preventScroll: true });
      if (programmaticCloseRef.current) {
        programmaticCloseRef.current = false;
        return;
      }
      onCloseRef.current();
    };
    el.addEventListener("close", handleClose);
    return () => {
      el.removeEventListener("close", handleClose);
      if (el.open) el.close();
    };
  }, []);

  return (
    <dialog ref={dialogRef} className={cn("next-drawer", className)} aria-labelledby={titleId} {...props}>
      <div className="next-dialog-header">
        <h2 id={titleId} className="next-dialog-title">
          {title}
        </h2>
        <NextButton variant="ghost" size="icon" aria-label="关闭" onClick={() => dialogRef.current?.close()}>
          <X className="size-4" aria-hidden="true" />
        </NextButton>
      </div>
      <div className="next-drawer-body">{children}</div>
    </dialog>
  );
}
