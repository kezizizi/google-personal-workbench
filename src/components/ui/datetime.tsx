import { useMemo, useState } from "react";
import * as PopoverPrimitive from "@radix-ui/react-popover";
import { CalendarDays, ChevronLeft, ChevronRight, Clock } from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "./controls";

const WEEKDAYS = ["一", "二", "三", "四", "五", "六", "日"];
const QUICK_TIMES = ["08:00", "08:30", "09:00", "09:30", "10:00", "10:30", "11:00", "12:00", "14:00", "14:30", "15:00", "16:00", "17:00", "18:00", "19:30", "21:00"];
const pad = (n: number) => String(n).padStart(2, "0");

function parseDate(value: string) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value.trim());
  if (!m) return undefined;
  return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
}

export function DatePicker({ value, onChange, ariaLabel = "选择日期", placeholder = "选择日期" }: {
  value: string; onChange: (value: string) => void; ariaLabel?: string; placeholder?: string;
}) {
  const [open, setOpen] = useState(false);
  const initial = parseDate(value) || new Date();
  const [view, setView] = useState(() => ({ year: initial.getFullYear(), month: initial.getMonth() }));

  const cells = useMemo(() => {
    const first = new Date(view.year, view.month, 1);
    const offset = (first.getDay() + 6) % 7;
    const total = new Date(view.year, view.month + 1, 0).getDate();
    const list: (number | null)[] = Array.from({ length: offset }, () => null);
    for (let day = 1; day <= total; day += 1) list.push(day);
    return list;
  }, [view]);

  const shiftMonth = (delta: number) => {
    const next = new Date(view.year, view.month + delta, 1);
    setView({ year: next.getFullYear(), month: next.getMonth() });
  };

  const today = new Date();
  const todayStr = `${today.getFullYear()}-${pad(today.getMonth() + 1)}-${pad(today.getDate())}`;

  return <PopoverPrimitive.Root open={open} onOpenChange={next => {
    if (next) {
      const current = parseDate(value) || new Date();
      setView({ year: current.getFullYear(), month: current.getMonth() });
    }
    setOpen(next);
  }}>
    <PopoverPrimitive.Trigger asChild>
      <button type="button" aria-label={ariaLabel}
        className="flex h-9 w-full items-center justify-between gap-2 rounded-input border border-[var(--border-hairline)] bg-input px-3 text-left text-sm transition-all hover:border-[var(--border-subtle)] focus-visible:ring-2 focus-visible:ring-ring">
        <span className={cn("tabular-nums", !value && "text-muted-foreground")}>{value || placeholder}</span>
        <CalendarDays className="size-4 shrink-0 text-slate" />
      </button>
    </PopoverPrimitive.Trigger>
    <PopoverPrimitive.Portal>
      <PopoverPrimitive.Content align="start" sideOffset={6}
        className="z-[75] w-72 rounded-card border border-[var(--border-subtle)] bg-popover p-3 shadow-dock backdrop-blur-md animate-pop-in">
        <div className="mb-2 flex items-center justify-between">
          <Button variant="ghost" size="icon" aria-label="上个月" onClick={() => shiftMonth(-1)}><ChevronLeft className="size-4" /></Button>
          <span className="text-sm font-semibold tabular-nums">{view.year} 年 {view.month + 1} 月</span>
          <Button variant="ghost" size="icon" aria-label="下个月" onClick={() => shiftMonth(1)}><ChevronRight className="size-4" /></Button>
        </div>
        <div className="mb-1 grid grid-cols-7 text-center text-[11px] font-medium text-muted-foreground">
          {WEEKDAYS.map(w => <span key={w} className="py-1">{w}</span>)}
        </div>
        <div className="grid grid-cols-7 gap-1">
          {cells.map((day, idx) => {
            if (!day) return <span key={`empty-${idx}`} />;
            const iso = `${view.year}-${pad(view.month + 1)}-${pad(day)}`;
            const active = value === iso;
            const isToday = iso === todayStr;
            return <button key={iso} type="button" onClick={() => { onChange(iso); setOpen(false); }}
              className={cn(
                "flex h-8 w-full items-center justify-center rounded-input text-xs font-medium tabular-nums transition-all active:scale-95",
                active ? "bg-primary text-primary-foreground shadow-paper" :
                  isToday ? "bg-accent text-accent-foreground" : "hover:bg-secondary",
              )}>{day}</button>;
          })}
        </div>
        <div className="mt-2.5 flex items-center justify-between border-t border-[var(--border-hairline)] pt-2">
          <Button variant="ghost" size="sm" onClick={() => { onChange(todayStr); setOpen(false); }}>今天</Button>
          {value && <Button variant="ghost" size="sm" onClick={() => { onChange(""); setOpen(false); }}>清除</Button>}
        </div>
      </PopoverPrimitive.Content>
    </PopoverPrimitive.Portal>
  </PopoverPrimitive.Root>;
}

export function TimePicker({ value, onChange, ariaLabel = "选择时间", placeholder = "选择时间" }: {
  value: string; onChange: (value: string) => void; ariaLabel?: string; placeholder?: string;
}) {
  const [open, setOpen] = useState(false);
  const [hour = "09", minute = "00"] = (value || "09:00").split(":");
  const setPart = (nextHour: string, nextMin: string) => onChange(`${nextHour}:${nextMin}`);

  return <PopoverPrimitive.Root open={open} onOpenChange={setOpen}>
    <PopoverPrimitive.Trigger asChild>
      <button type="button" aria-label={ariaLabel}
        className="flex h-9 w-full items-center justify-between gap-2 rounded-input border border-[var(--border-hairline)] bg-input px-3 text-left text-sm transition-all hover:border-[var(--border-subtle)] focus-visible:ring-2 focus-visible:ring-ring">
        <span className={cn("tabular-nums", !value && "text-muted-foreground")}>{value || placeholder}</span>
        <Clock className="size-4 shrink-0 text-slate" />
      </button>
    </PopoverPrimitive.Trigger>
    <PopoverPrimitive.Portal>
      <PopoverPrimitive.Content align="start" sideOffset={6}
        className="z-[75] w-72 rounded-card border border-[var(--border-subtle)] bg-popover p-3 shadow-dock backdrop-blur-md animate-pop-in">
        <div className="mb-2.5 flex items-center gap-2">
          <label className="grid flex-1 gap-1 text-xs text-slate">时
            <select aria-label="小时" value={hour} onChange={e => setPart(e.target.value, minute)}
              className="h-8 rounded-input bg-input px-2 text-sm tabular-nums">
              {Array.from({ length: 24 }, (_, i) => pad(i)).map(h => <option key={h} value={h}>{h} 时</option>)}
            </select>
          </label>
          <label className="grid flex-1 gap-1 text-xs text-slate">分
            <select aria-label="分钟" value={minute} onChange={e => setPart(hour, e.target.value)}
              className="h-8 rounded-input bg-input px-2 text-sm tabular-nums">
              {["00", "05", "10", "15", "20", "25", "30", "35", "40", "45", "50", "55"].map(m => <option key={m} value={m}>{m} 分</option>)}
            </select>
          </label>
        </div>
        <p className="mb-1.5 text-[11px] font-medium text-muted-foreground">常用时间点</p>
        <div className="grid grid-cols-4 gap-1.5">
          {QUICK_TIMES.map(t => <button key={t} type="button" onClick={() => { onChange(t); setOpen(false); }}
            className={cn("rounded-input py-1.5 text-xs font-medium tabular-nums transition-all active:scale-95",
              value === t ? "bg-primary text-primary-foreground shadow-paper" : "bg-secondary hover:bg-accent hover:text-accent-foreground")}>
            {t}
          </button>)}
        </div>
      </PopoverPrimitive.Content>
    </PopoverPrimitive.Portal>
  </PopoverPrimitive.Root>;
}
