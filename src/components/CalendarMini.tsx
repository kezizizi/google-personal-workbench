import { ChevronLeft, ChevronRight } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui";
import { monthStart, monthWeeks, shiftMonth, weekStart } from "@/lib/calendarWeek";
import { cn } from "@/lib/utils";

const WEEKDAYS = ["一", "二", "三", "四", "五", "六", "日"];

export function CalendarMini({ anchor, today, view, pick }: { anchor: string; today: string; view: "day" | "week" | "month"; pick: (day: string) => void }) {
  const [shown, setShown] = useState({ anchor, month: monthStart(anchor) });
  // Follow the main view whenever it moves to another month.
  if (shown.anchor !== anchor) setShown({ anchor, month: monthStart(anchor) });
  const month = shown.month;
  const range = view === "week" ? weekStart(anchor) : "";
  return <div data-feature="CAL-02.01" className="grid gap-1" role="group" aria-label="迷你月历">
    <div className="flex items-center justify-between">
      <span className="text-sm font-semibold tabular-nums">{month.slice(0, 4)}年{Number(month.slice(5, 7))}月</span>
      <span className="flex">
        <Button variant="ghost" size="icon" aria-label="上个月" onClick={() => setShown({ anchor, month: shiftMonth(month, -1) })}><ChevronLeft aria-hidden="true" className="size-4" /></Button>
        <Button variant="ghost" size="icon" aria-label="下个月" onClick={() => setShown({ anchor, month: shiftMonth(month, 1) })}><ChevronRight aria-hidden="true" className="size-4" /></Button>
      </span>
    </div>
    <div className="grid grid-cols-7 text-center text-xs text-ink-muted">{WEEKDAYS.map(name => <span key={name} className="py-1">{name}</span>)}</div>
    {monthWeeks(month).map(days => <div key={days[0]} className="grid grid-cols-7">
      {days.map(day => {
        const inRange = view === "month" ? false : view === "week" ? weekStart(day) === range : day === anchor;
        return <button key={day} type="button" onClick={() => pick(day)} aria-label={`跳转到${month.slice(0, 4) === day.slice(0, 4) ? "" : day.slice(0, 4) + "年"}${Number(day.slice(5, 7))}月${Number(day.slice(8))}日`}
          aria-current={day === today ? "date" : undefined}
          className={cn("grid h-8 place-items-center rounded-sm text-xs tabular-nums hover:bg-fill focus-visible:ring-2 focus-visible:ring-ring",
            day.slice(0, 7) !== month.slice(0, 7) && "text-ink-muted opacity-60", inRange && "bg-fill",
            day === today && "bg-primary font-semibold text-primary-foreground hover:bg-primary-hover")}>{Number(day.slice(8))}</button>;
      })}
    </div>)}
  </div>;
}
