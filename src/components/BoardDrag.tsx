import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { createPortal } from "react-dom";
import { GripVertical } from "lucide-react";
import type { Project } from "@/lib/model";
import { Status } from "./shared";

export type SectionKind = "pins" | "schedule" | "ongoing";

export type DragPayload = { kind: SectionKind; index: number; card: Project; ids: string[] };

export type ActiveDrag = {
  payload: DragPayload;
  x: number;
  y: number;
  width: number;
  overPins: boolean;
  overCard?: { kind: SectionKind; index: number };
};

interface UseBoardDragOptions {
  onPinCard: (id: string) => void;
  onMoveCard: (kind: SectionKind, ids: string[], from: number, to: number) => void;
}

function hitTest(clientX: number, clientY: number) {
  const els = document.elementsFromPoint(clientX, clientY);
  let overPins = false;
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
    if (el.dataset.dropZone === "pins") overPins = true;
    if (overPins && overCard) break;
  }
  return { overPins, overCard };
}

export function useBoardDrag({ onPinCard, onMoveCard }: UseBoardDragOptions) {
  const [active, setActive] = useState<ActiveDrag>();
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
        document.body.style.userSelect = "none";
      }
      const { overPins, overCard } = hitTest(moveEvent.clientX, moveEvent.clientY);
      setActive({
        payload,
        x: moveEvent.clientX - offsetX,
        y: moveEvent.clientY - offsetY,
        width,
        overPins,
        overCard,
      });
    };

    const onUp = (upEvent: PointerEvent) => {
      cleanup();
      if (!engaged) {
        setActive(undefined);
        return;
      }
      const { overPins, overCard } = hitTest(upEvent.clientX, upEvent.clientY);
      setActive(undefined);

      if (overPins && payload.kind !== "pins") {
        onPinCard(payload.card.id);
      } else if (overCard && overCard.kind === payload.kind && overCard.index !== payload.index) {
        onMoveCard(payload.kind, payload.ids, payload.index, overCard.index);
      }
    };

    const onCancel = () => {
      cleanup();
      setActive(undefined);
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
  };
}

export function DragOverlay({ active }: { active?: ActiveDrag }) {
  if (!active || typeof document === "undefined") return null;

  const { payload, x, y, width, overPins } = active;
  return createPortal(
    <div
      aria-hidden="true"
      className="pointer-events-none fixed left-0 top-0 z-drag"
      style={{
        width,
        transform: `translate3d(${Math.round(x)}px, ${Math.round(y)}px, 0) scale(1.02) rotate(0.6deg)`,
      }}
    >
      <article className="rounded-lg border border-primary/40 bg-card p-4 shadow-overlay sm:p-5">
        <div className="mb-2 flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-primary">
            <GripVertical className="size-3.5" />
            {overPins && payload.kind !== "pins" ? "松手置顶到此刻聚焦" : "拖动调整位置"}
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
    </div>,
    document.body,
  );
}
