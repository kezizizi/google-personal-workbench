import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import { CheckCircle2, CircleAlert, Info, X } from "lucide-react";
import { cn } from "@/lib/utils";

type ToastTone = "success" | "error" | "info";
type ToastItem = { id: string; text: string; tone: ToastTone };

const ToastContext = createContext<(text: string, tone?: ToastTone) => void>(() => {});

export function useToast() {
  return useContext(ToastContext);
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);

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
    <div aria-live="polite" className="pointer-events-none fixed bottom-24 right-4 z-[70] grid max-w-sm gap-2 sm:bottom-8 sm:right-6">
      {items.map(item => {
        const Icon = item.tone === "error" ? CircleAlert : item.tone === "info" ? Info : CheckCircle2;
        return <div key={item.id} role="status" className={cn(
          "pointer-events-auto flex items-center gap-2.5 rounded-card border border-[var(--border-subtle)] bg-[var(--surface-dock)] px-4 py-3 text-sm shadow-dock backdrop-blur-md animate-toast-in",
          item.tone === "error" ? "text-clay" : item.tone === "info" ? "text-slate" : "text-accent-foreground",
        )}>
          <Icon className="size-4 shrink-0" />
          <span className="min-w-0 flex-1 break-words font-medium">{item.text}</span>
          <button type="button" aria-label="关闭提示" onClick={() => dismiss(item.id)}
            className="rounded-pill p-1 text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground">
            <X className="size-3.5" />
          </button>
        </div>;
      })}
    </div>
  </ToastContext.Provider>;
}
