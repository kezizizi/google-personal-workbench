import { cardStates } from "@/lib/model";
import codexSvg from "@/assets/assistant-icons/codex.svg";
import claudeSvg from "@/assets/assistant-icons/claude.svg";
import antigravitySvg from "@/assets/assistant-icons/antigravity.svg";
import deepseekSvg from "@/assets/assistant-icons/deepseek.svg";

const STATUS_CLASS: Record<string, string> = {
  in_progress: "next-status-in_progress",
  pending: "next-status-pending",
  todo: "next-status-pending",
  blocked: "next-status-blocked",
  overdue: "next-status-overdue",
  needs_verification: "next-status-needs_verification",
  needs_decision: "next-status-needs_decision",
  done: "next-status-done",
  archived: "next-status-archived",
};

function StatusShapeIcon({ value }: { value: string }) {
  switch (value) {
    case "in_progress":
      return (
        <svg className="next-status-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.3" strokeLinecap="round" aria-hidden="true">
          <path d="M21 12a9 9 0 1 1-6.219-8.56" />
        </svg>
      );
    case "pending":
    case "todo":
      return (
        <svg className="next-status-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true">
          <circle cx="12" cy="12" r="8" />
        </svg>
      );
    case "blocked":
      return (
        <svg className="next-status-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <polygon points="7.86 2 16.14 2 22 7.86 22 16.14 16.14 22 7.86 22 2 16.14 2 7.86 7.86 2" />
          <line x1="12" x2="12" y1="8" y2="12" />
          <line x1="12" x2="12.01" y1="16" y2="16" />
        </svg>
      );
    case "overdue":
      return (
        <svg className="next-status-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M5 22h14" />
          <path d="M5 2h14" />
          <path d="M17 22v-4.172a2 2 0 0 0-.586-1.414L12 12l-4.414 4.414A2 2 0 0 0 7 17.828V22" />
          <path d="M7 2v4.172a2 2 0 0 0 .586 1.414L12 12l4.414-4.414A2 2 0 0 0 17 6.172V2" />
        </svg>
      );
    case "needs_verification":
      return (
        <svg className="next-status-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z" />
          <circle cx="12" cy="12" r="3" />
        </svg>
      );
    case "needs_decision":
      return (
        <svg className="next-status-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <circle cx="12" cy="12" r="9" />
          <path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3" />
          <path d="M12 17h.01" />
        </svg>
      );
    case "done":
      return (
        <svg className="next-status-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M20 6 9 17l-5-5" />
        </svg>
      );
    case "archived":
    default:
      return (
        <svg className="next-status-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <rect x="4" y="4" width="16" height="16" rx="2" />
          <path d="M9 12h6" />
        </svg>
      );
  }
}

export function NextStatusBadge({ value, label: customLabel }: { value: string; label?: string }) {
  const label = customLabel || cardStates[value] || value;
  const cls = STATUS_CLASS[value] || "next-status-archived";
  return (
    <span className={`next-status-pill ${cls}`}>
      <StatusShapeIcon value={value} />
      <span>{label}</span>
    </span>
  );
}

interface AssistantIconInfo {
  key: string;
  label: string;
  src: string;
  boosted?: boolean;
}

const ASSISTANT_ICON_DEFS: AssistantIconInfo[] = [
  { key: "codex", label: "Codex", src: codexSvg, boosted: true },
  { key: "claude", label: "Claude", src: claudeSvg },
  { key: "antigravity", label: "Antigravity", src: antigravitySvg, boosted: true },
  { key: "deepseek", label: "DeepSeek", src: deepseekSvg },
];

export function matchAssistantIcon(agentName: string): AssistantIconInfo | undefined {
  const lower = agentName.toLocaleLowerCase();
  if (lower.includes("codex") || lower.includes("openai")) return ASSISTANT_ICON_DEFS[0];
  if (lower.includes("claude") || lower.includes("anthropic")) return ASSISTANT_ICON_DEFS[1];
  if (lower.includes("antigravity") || lower.includes("agy") || lower.includes("gemini")) return ASSISTANT_ICON_DEFS[2];
  if (lower.includes("deepseek")) return ASSISTANT_ICON_DEFS[3];
  return undefined;
}

export function AssistantAvatarStack({ agents }: { agents: string[] }) {
  const seen = new Set<string>();
  const icons: AssistantIconInfo[] = [];
  for (const name of agents) {
    const matched = matchAssistantIcon(name);
    if (matched && !seen.has(matched.key)) {
      seen.add(matched.key);
      icons.push(matched);
    }
  }
  if (!icons.length) return null;
  return (
    <div className="next-avatar-stack" aria-label={`参与助手：${icons.map((i) => i.label).join("、")}`}>
      {icons.map((item) => (
        <span key={item.key} className="next-avatar-circle" title={item.label}>
          <img src={item.src} alt={item.label} className={item.boosted ? "is-boosted" : undefined} />
        </span>
      ))}
    </div>
  );
}
