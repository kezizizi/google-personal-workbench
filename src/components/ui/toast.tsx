import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { CheckCircle2, CircleAlert, Info, X } from "lucide-react";
import { hasNextPage, readPageVersions, subscribePageVersions } from "@/lib/pageSwitch";
import { cn } from "@/lib/utils";
import { NextButton } from "../next-ui/NextButton";

type ToastTone = "success" | "error" | "info";
type ToastItem = { id: string; text: string; tone: ToastTone };

const ToastContext = createContext<(text: string, tone?: ToastTone) => void>(() => {});

export function useToast() {
  return useContext(ToastContext);
}

const toastIcon = (tone: ToastTone) => tone === "error" ? CircleAlert : tone === "info" ? Info : CheckCircle2;

const nextShellActive = () => readPageVersions().shell === "next" && hasNextPage("shell");

/** 当前最上层的已打开模态弹窗（原生 <dialog> 或旧版 Radix 对话框）：优先取含焦点的那个，否则取 DOM 中最后一个。 */
const OPEN_MODAL = "dialog[open], [role='dialog'][data-state='open']";
const topDialog = (): HTMLElement | null => {
  const open = Array.from(document.querySelectorAll<HTMLElement>(OPEN_MODAL));
  if (!open.length) return null;
  const active = document.activeElement;
  return open.find(el => el.contains(active)) ?? open[open.length - 1];
};

/**
 * 新版框架的提示条（SHELL-02.03）：原生 popover="manual" 进入 Top Layer。模态 <dialog> 打开时，
 * 外面的元素是惰性的、点不到，所以此时把提示条挂进最上层的 <dialog> 里，关闭按钮才能点。
 */
function NextToastStack({ items, dismiss }: { items: ToastItem[]; dismiss: (id: string) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const [host, setHost] = useState<HTMLElement>(() => topDialog() ?? document.body);
  const last = items[items.length - 1]?.id;

  useEffect(() => {
    const sync = () => setHost(current => {
      const next = topDialog() ?? document.body;
      return next === current ? current : next;
    });
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(document.body, { subtree: true, attributes: true, attributeFilter: ["open", "data-state"], childList: true });
    return () => observer.disconnect();
  }, []);

  useEffect(() => { // 每来一条都重新弹出一次，保证排在刚打开的弹窗之上
    const el = ref.current;
    if (!el || typeof el.showPopover !== "function") return;
    try {
      if (el.matches(":popover-open")) el.hidePopover();
      if (last) el.showPopover();
    } catch { /* 测试环境不支持 Popover 时忽略 */ }
  }, [last, host]);

  return createPortal(
    <div ref={ref} {...({ popover: "manual" } as Record<string, string>)} aria-live="polite" className="next-toast-stack">
      {items.map(item => {
        const Icon = toastIcon(item.tone);
        return <div key={item.id} role="status" className={cn("next-toast-item", item.tone === "error" && "is-danger")}>
          <Icon className="size-4 shrink-0" aria-hidden="true" />
          <span className="next-toast-text">{item.text}</span>
          <NextButton data-feature="SHELL-02.03" variant="ghost" size="icon" aria-label="关闭提示" onClick={() => dismiss(item.id)}>
            <X className="size-3.5" aria-hidden="true" />
          </NextButton>
        </div>;
      })}
    </div>,
    host,
  );
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const [next, setNext] = useState(nextShellActive);
  useEffect(() => subscribePageVersions(() => setNext(nextShellActive())), []);

  const push = useCallback((text: string, tone: ToastTone = "success") => {
    const id = crypto.randomUUID();
    setItems(current => [...current.slice(-3), { id, text, tone }]);
    window.setTimeout(() => {
      setItems(current => current.filter(item => item.id !== id));
    }, 3200);
  }, []);

  const dismiss = (id: string) => setItems(current => current.filter(item => item.id !== id));

  return <ToastContext.Provider value={push}>
    {children}
    {next ? <NextToastStack items={items} dismiss={dismiss} /> : <div aria-live="polite" className="pointer-events-none fixed bottom-24 right-4 z-toast grid max-w-sm gap-2 sm:bottom-8 sm:right-6">
      {items.map(item => {
        const Icon = toastIcon(item.tone);
        return <div key={item.id} role="status" className={cn(
          "pointer-events-auto flex items-center gap-2.5 rounded-lg border border-strong bg-card px-4 py-3 text-sm shadow-overlay animate-toast-in",
          item.tone === "error" ? "text-danger" : item.tone === "info" ? "text-ink-secondary" : "text-accent-foreground",
        )}>
          <Icon className="size-4 shrink-0" />
          <span className="min-w-0 flex-1 break-words font-medium">{item.text}</span>
          <button type="button" data-feature="SHELL-02.03" aria-label="关闭提示" onClick={() => dismiss(item.id)}
            className="rounded-full p-1 text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground">
            <X className="size-3.5" />
          </button>
        </div>;
      })}
    </div>}
  </ToastContext.Provider>;
}
