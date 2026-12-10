import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { ActivityEntry } from "@/lib/apiTypes";
import { describeActivity } from "@/lib/cardActivity";
import { Badge } from "@/components/ui";
import { Notice } from "./shared";

const tones = { user: "neutral", assistant: "info", candidate: "success", system: "neutral" } as const;
const stamp = (at: string) => at.slice(0, 16).replace("T", " ");

/** 卡片动态时间线：谁、因为什么、来源（用户、派单助手、确认的候选、内置助手）与时间，新到旧。 */
export function CardActivity({ cardId, revision }: { cardId: string; revision: number }) {
  const [entries, setEntries] = useState<ActivityEntry[]>();
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    api.cardActivity(cardId, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setEntries(result.items);
      setError("");
    }).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : String(reason));
    });
    return () => controller.abort();
  }, [cardId, revision]);

  return <section className="grid gap-2 rounded-md border border-hairline bg-secondary/80 p-4 text-sm" aria-label="卡片动态" data-feature="CARD-06.02">
    <div className="flex items-center justify-between gap-2">
      <span className="font-semibold text-foreground">卡片动态</span>
      {entries && <span className="text-xs text-muted-foreground">共 {entries.length} 条</span>}
    </div>
    {error && <Notice error>{error}</Notice>}
    {!entries && !error && <p className="text-xs text-ink-secondary">正在读取动态…</p>}
    {entries && !entries.length && <p className="text-xs text-ink-secondary">还没有动态。</p>}
    {!!entries?.length && <ol className="grid gap-2">
      {entries.map(entry => {
        const view = describeActivity(entry);
        return <li key={entry.id} data-activity-kind={entry.actor.kind} className="grid gap-1 rounded-md border border-hairline bg-card px-3 py-2 leading-relaxed">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={tones[entry.actor.kind] || "neutral"}>{view.who}</Badge>
            <time className="text-xs tabular-nums text-muted-foreground" dateTime={entry.at}>{stamp(entry.at)}</time>
          </div>
          <p className="break-words text-foreground">{view.what}</p>
          {view.reason && <p className="break-words text-xs text-ink-secondary">{view.reason}</p>}
          {view.source && <p className="break-words text-xs text-muted-foreground">来源：{view.source}</p>}
        </li>;
      })}
    </ol>}
  </section>;
}
