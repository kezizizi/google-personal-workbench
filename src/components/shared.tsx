import { useRef, useState, type ReactNode } from "react";
import { AlertCircle } from "lucide-react";
import { Badge } from "./ui/controls";
import { cardStates } from "@/lib/model";
import { uiText } from "@/lib/utils";

export function Status({ value }: { value: string }) {
  const tone = value === "blocked" ? "clay" : value.startsWith("needs_") ? "amber" : ["in_progress", "done"].includes(value) ? "sage" : "neutral";
  return <Badge tone={tone}>{cardStates[value] || value}</Badge>;
}
export function Notice({ children, error }: { children: ReactNode; error?: boolean }) {
  return <p role={error ? "alert" : "status"} className={error ? "flex items-start gap-2 rounded-input bg-clay-soft px-3 py-2 text-sm text-clay" : "rounded-input bg-secondary px-3 py-2 text-sm text-slate"}>
    {error && <AlertCircle className="mt-0.5 size-4 shrink-0" />}{typeof children === "string" ? uiText(children) : children}
  </p>;
}
export function Field({ label, icon, children }: { label: string; icon?: ReactNode; children: ReactNode }) {
  return <label className="grid min-w-0 gap-1.5 text-sm font-medium text-slate">
    <span className="inline-flex items-center gap-1.5 text-xs font-semibold tracking-wide text-slate">{icon}{label}</span>
    {children}
  </label>;
}
export function useAction<Operation extends string = never>() {
  const running = useRef(false);
  const [busy, setBusy] = useState(false);
  const [operation, setOperation] = useState<Operation>();
  const [error, setError] = useState("");
  const run = async (action: () => Promise<void>, operation?: Operation) => {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setOperation(operation);
    setError("");
    try { await action(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : String(reason)); }
    finally { running.current = false; setBusy(false); setOperation(undefined); }
  };
  return { busy, operation, error, run };
}
