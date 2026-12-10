import { useEffect, useState } from "react";
import { CalendarDays } from "lucide-react";
import { Badge, Button } from "@/components/ui";
import { api } from "@/lib/api";
import { formatEntrySchedule } from "@/lib/calendarCardLinks";
import type { CalendarEntry } from "@/lib/calendarWeek";
import { cn } from "@/lib/utils";
import { Notice } from "./shared";

export function CardLinkedSchedules({ cardId, revision, zone, openEntry }: {
  cardId: string;
  revision: number;
  zone?: string;
  openEntry: (entryId: string) => void;
}) {
  const [entries, setEntries] = useState<CalendarEntry[]>();
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    api.cardCalendarEntries(cardId, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setEntries(result.items);
      setError("");
    }).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : String(reason));
    });
    return () => controller.abort();
  }, [cardId, revision]);

  return (
    <section aria-label="关联日程" data-feature="CARD-03.01 CAL-06.01" className="grid gap-2 rounded-md border border-hairline bg-canvas p-3.5">
      <div className="flex items-center justify-between gap-2">
        <h2 className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
          <CalendarDays className="size-3.5 text-primary/80" aria-hidden="true" />
          关联日程
        </h2>
        {entries && <span className="text-xs tabular-nums text-ink-muted">{entries.length} 条</span>}
      </div>
      {error && <Notice error>{error}</Notice>}
      {!entries && !error && <p className="text-xs text-ink-muted">正在读取关联日程…</p>}
      {entries && !entries.length && (
        <p className="text-xs text-ink-muted">暂无关联日程，可在日历中新建或编辑日程时关联此行动卡。</p>
      )}
      {entries && entries.length > 0 && (
        <ul className="grid gap-1.5">
          {entries.map(entry => (
            <li key={entry.id}>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                className="h-auto w-full justify-between gap-2 py-2 text-left"
                onClick={() => openEntry(entry.id)}
              >
                <span className="flex min-w-0 items-center gap-2">
                  <Badge tone={entry.status === "done" ? "success" : "neutral"}>
                    {entry.kind === "todo" ? "待办" : "活动"}
                  </Badge>
                  <span className={cn("truncate font-medium", entry.status === "done" && "line-through text-ink-muted")}>
                    {entry.title}
                  </span>
                </span>
                <span className="shrink-0 text-xs tabular-nums text-ink-muted">
                  {formatEntrySchedule(entry, zone)}
                </span>
              </Button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
