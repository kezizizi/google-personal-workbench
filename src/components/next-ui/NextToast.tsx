import { useCallback, useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";
import { NextButton } from "./NextButton";

export interface NextToastMessage {
  id: number;
  text: string;
  tone?: "default" | "danger";
}

/** 提示条状态：show() 弹出一条，dismiss() 关闭；同一时刻只有一条。 */
export function useNextToast() {
  const [toast, setToast] = useState<NextToastMessage>();
  const show = useCallback((text: string, tone: "default" | "danger" = "default") => {
    setToast({ id: Date.now() + Math.random(), text, tone });
  }, []);
  const dismiss = useCallback(() => setToast(undefined), []);
  return { toast, show, dismiss };
}

/**
 * Toast：原生 popover="manual" + showPopover() 进入 Top Layer，不会被弹窗遮罩压住；
 * 3.4 秒后自动消失（焦点在条内时不消失），弹窗打开时收起；role=status 播报。
 */
export function NextToast({
  toast,
  onDismiss,
  label = "操作提示",
}: {
  toast?: NextToastMessage;
  onDismiss: () => void;
  label?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (!toast || document.querySelector("dialog[open]")) {
      if (typeof el.hidePopover === "function" && el.matches(":popover-open")) {
        el.hidePopover();
      }
      if (toast) onDismiss();
      return;
    }
    if (typeof el.showPopover === "function") {
      try {
        el.showPopover();
      } catch {
        // 已经打开或测试环境不支持 Popover 时忽略
      }
    }
    const observer = new MutationObserver(() => {
      if (document.querySelector("dialog[open]")) onDismiss();
    });
    observer.observe(document.body, { subtree: true, attributes: true, attributeFilter: ["open"], childList: true });
    const timer = window.setTimeout(() => {
      if (!el.contains(document.activeElement)) onDismiss();
    }, 3400);
    return () => {
      observer.disconnect();
      window.clearTimeout(timer);
    };
  }, [toast, onDismiss]);

  return (
    <div role="region" aria-label={label}>
      <div aria-live="polite" className="sr-only">
        {toast ? toast.text : ""}
      </div>
      <div
        ref={ref}
        {...({ popover: "manual" } as Record<string, string>)}
        className={cn("next-toast", toast?.tone === "danger" && "is-danger")}
      >
        {toast && (
          <>
            <span>{toast.text}</span>
            <NextButton variant="ghost" size="icon" aria-label="关闭提示" onClick={onDismiss}>
              <X className="size-3.5" aria-hidden="true" />
            </NextButton>
          </>
        )}
      </div>
    </div>
  );
}
