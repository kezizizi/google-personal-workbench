import { useEffect, useId, useRef, type DialogHTMLAttributes, type ReactNode } from "react";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";
import { NextButton } from "./NextButton";

export interface NextDialogProps extends Omit<DialogHTMLAttributes<HTMLDialogElement>, "title" | "open" | "onClose"> {
  /** 受控打开；省略表示挂载即打开（条件渲染的写法），关闭时回调 onClose。 */
  open?: boolean;
  title: ReactNode;
  onClose: () => void;
  wide?: boolean;
  /** 请求进行中：拦截 Esc 并禁用关闭按钮（悬停说明「正在保存」），避免弹窗关了请求结果却无处显示。 */
  busy?: boolean;
  children: ReactNode;
}

/**
 * 原生 <dialog> 模态弹窗：showModal() 进入 Top Layer，Esc / 关闭按钮 / 回调都会关闭，
 * 关闭后可再次打开，并把焦点归还给打开前的元素（DESIGN.md §5.2）。
 * <dialog> 始终保持挂载，内容仅在打开时渲染，所以关闭不会丢失浏览器的焦点归还。
 */
export function NextDialog({ open = true, title, onClose, wide, busy, className, children, onCancel, ...props }: NextDialogProps) {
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
      el.returnValue = "";
      const opener = openerRef.current;
      openerRef.current = null;
      // 只在焦点确实丢了（落在 body 或弹窗内）时归还，避免抢走用户已经移到别处的焦点。
      const active = document.activeElement;
      const focusLost = !active || active === document.body || el.contains(active);
      if (opener?.isConnected && focusLost) opener.focus({ preventScroll: true });
      // 父组件把 open 设为 false 引起的关闭不再回调 onClose；只在用户关闭（Esc、X）时回调。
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
    <dialog
      ref={dialogRef}
      className={cn("next-modal-dialog", wide && "next-modal-dialog-wide", className)}
      aria-labelledby={titleId}
      onCancel={(event) => {
        if (busy) event.preventDefault();
        onCancel?.(event);
      }}
      {...props}
    >
      <div className="next-dialog-header">
        <h1 id={titleId} className="next-dialog-title">
          {title}
        </h1>
        <NextButton variant="ghost" size="icon" aria-label="关闭" disabled={busy} title={busy ? "正在保存，请稍候" : undefined} onClick={() => dialogRef.current?.close()}>
          <X className="size-4" aria-hidden="true" />
        </NextButton>
      </div>
      <div className="next-dialog-body">{open ? children : null}</div>
    </dialog>
  );
}
