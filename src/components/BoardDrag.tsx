import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { createPortal } from "react-dom";
import { ArrowRight, CalendarDays, GripVertical, Pin, Sparkles } from "lucide-react";
import { dateLabel, type Project, type Source } from "@/lib/model";
import { Badge } from "@/components/ui";
import { Status } from "./shared";

export type SectionKind = "pins" | "schedule" | "ongoing";

export type DragPayload =
  | { type: "card"; kind: SectionKind; index: number; card: Project; ids: string[] }
  | { type: "source"; source: Source };

export type ActiveDrag = {
  payload: DragPayload;
  x: number;
  y: number;
  width: number;
  overZone?: "pins" | "board";
  overCard?: { kind: SectionKind; index: number };
};

interface UseBoardDragOptions {
  onPinCard: (id: string) => void;
  onMoveCard: (kind: SectionKind, ids: string[], from: number, to: number) => void;
  onDropSource: (source: Source, pinToFocus: boolean) => void;
}

function hitTest(clientX: number, clientY: number) {
  const els = document.elementsFromPoint(clientX, clientY);
  let overZone: "pins" | "board" | undefined;
  let overCard: { kind: SectionKind; index: number } | undefined;
  for (const el of els) {
    if (!(el instanceof HTMLElement)) continue;
    if (!overCard && el.dataset.dropCard) {
      const [kind, idx] = el.dataset.dropCard.split(":");
      const index = Number(idx);
      if ((kind === "pins" || kind === "schedule" || kind === "ongoing") && Number.isInteger(index)) {
        overCard = { kind, index };
      }
    }
    if (!overZone && el.dataset.dropZone) {
      const z = el.dataset.dropZone;
      if (z === "pins" || z === "board") overZone = z;
    }
    if (overZone && overCard) break;
  }
  return { overZone, overCard };
}

export function useBoardDrag({ onPinCard, onMoveCard, onDropSource }: UseBoardDragOptions) {
  const [active, setActive] = useState<ActiveDrag>();
  const suppressedClick = useRef(false);
  const cleanupRef = useRef<(() => void) | null>(null);

  useEffect(() => () => { cleanupRef.current?.(); }, []);

  function beginDrag(payload: DragPayload, event: ReactPointerEvent<HTMLElement>) {
    if (event.button !== 0 || event.pointerType === "touch") return;
    const target = event.target as HTMLElement | null;
    if (target?.closest("button, a, input, select, textarea") && !target.closest("[data-drag-handle]")) {
      return;
    }
    const rect = event.currentTarget.getBoundingClientRect();
    const startX = event.clientX;
    const startY = event.clientY;
    const offsetX = startX - rect.left;
    const offsetY = startY - rect.top;
    const width = rect.width;
    let engaged = false;
    const prevUserSelect = document.body.style.userSelect;

    const cleanup = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onCancel);
      document.body.style.userSelect = prevUserSelect;
      cleanupRef.current = null;
    };

    const onMove = (moveEvent: PointerEvent) => {
      const dx = moveEvent.clientX - startX;
      const dy = moveEvent.clientY - startY;
      if (!engaged && Math.hypot(dx, dy) < 6) return;
      if (!engaged) {
        engaged = true;
        suppressedClick.current = true;
        document.body.style.userSelect = "none";
      }
      const { overZone, overCard } = hitTest(moveEvent.clientX, moveEvent.clientY);
      setActive({
        payload,
        x: moveEvent.clientX - offsetX,
        y: moveEvent.clientY - offsetY,
        width,
        overZone,
        overCard,
      });
    };

    const onUp = (upEvent: PointerEvent) => {
      cleanup();
      if (!engaged) {
        setActive(undefined);
        return;
      }
      const { overZone, overCard } = hitTest(upEvent.clientX, upEvent.clientY);
      setActive(undefined);
      setTimeout(() => { suppressedClick.current = false; }, 60);

      if (payload.type === "card") {
        if (overZone === "pins" && payload.kind !== "pins") {
          onPinCard(payload.card.id);
        } else if (overCard && overCard.kind === payload.kind && overCard.index !== payload.index) {
          onMoveCard(payload.kind, payload.ids, payload.index, overCard.index);
        }
      } else if (payload.type === "source") {
        if (overZone === "pins") {
          onDropSource(payload.source, true);
        } else if (overZone === "board" || overCard) {
          onDropSource(payload.source, false);
        }
      }
    };

    const onCancel = () => {
      cleanup();
      setActive(undefined);
      setTimeout(() => { suppressedClick.current = false; }, 60);
    };

    cleanupRef.current?.();
    cleanupRef.current = cleanup;
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onCancel);
  }

  return {
    active,
    beginDrag,
    wasJustDragged: () => suppressedClick.current,
  };
}

export function DragOverlay({ active, timeZone }: { active?: ActiveDrag; timeZone?: string }) {
  if (!active || typeof document === "undefined") return null;

  const { payload, x, y, width, overZone } = active;
  return createPortal(
    <div
      aria-hidden="true"
      className="pointer-events-none fixed left-0 top-0 z-drag"
      style={{
        width,
        transform: `translate3d(${Math.round(x)}px, ${Math.round(y)}px, 0) scale(1.02) rotate(0.6deg)`,
      }}
    >
      {payload.type === "card" ? (
        <article className="rounded-lg border border-primary/40 bg-card p-4 shadow-overlay sm:p-5">
          <div className="mb-2 flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-medium text-primary">
              <GripVertical className="size-3.5" />
              {overZone === "pins" && payload.kind !== "pins" ? "松手置顶到此刻聚焦" : "拖动调整位置"}
            </span>
            <Status value={payload.card.status} />
          </div>
          <h3 className="text-base font-semibold leading-snug text-foreground">{payload.card.name}</h3>
          {(payload.card.next_actions?.[0] || payload.card.goal) && (
            <p className="mt-1.5 line-clamp-2 text-xs text-ink-secondary">
              {payload.card.next_actions?.[0] || payload.card.goal}
            </p>
          )}
        </article>
      ) : (
        <article className="rounded-lg border border-primary/45 bg-card p-3.5 shadow-overlay">
          <div className="mb-1.5 flex items-center justify-between gap-2">
            <Badge tone="success">
              {overZone === "pins" ? <><Pin className="size-3" />松手置顶上板</> : <><Sparkles className="size-3" />松手立即上板</>}
            </Badge>
            <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
              <CalendarDays className="size-3" />
              {dateLabel(payload.source.raw_start || payload.source.sort_ts || payload.source.due_date || payload.source.date, timeZone) || "待办"}
            </span>
          </div>
          <p className="text-sm font-semibold leading-snug text-foreground">{payload.source.summary}</p>
          <p className="mt-1 flex items-center gap-1 text-xs text-ink-secondary">
            {payload.source.local ? "本地日程" : payload.source.cal_name || payload.source.list_title || "Google 日程"}
            <ArrowRight className="ml-auto size-3.5 text-primary" />
          </p>
        </article>
      )}
    </div>,
    document.body,
  );
}
