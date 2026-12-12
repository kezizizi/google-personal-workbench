import { useId, type ReactNode } from "react";
import { X } from "lucide-react";
import { scheduleDateTime } from "@/lib/model";
import { NextButton, NextTimePicker } from "./next-ui";

/** 表单字段：可见标签 + 控件；控件自己用 aria-label 或 id 关联。 */
export function NextField({ label, children, className }: { label: ReactNode; children: ReactNode; className?: string }) {
  return <div className={`next-field-group ${className || ""}`}><span className="next-field-label">{label}</span>{children}</div>;
}

export function InboxTag({ children, tone }: { children: ReactNode; tone?: "success" | "muted" | "attention" | "danger" }) {
  return <span className={`next-inbox-tag${tone ? ` is-${tone}` : ""}`}>{children}</span>;
}

/** 日期 + 时间两个控件；值为 YYYY-MM-DD 或 YYYY-MM-DDTHH:MM。optionalTime 时可只填日期。 */
export function InboxDateTime({ label, value, timeZone, optionalTime, onChange }: {
  label: string; value: string; timeZone?: string; optionalTime?: boolean; onChange: (value: string) => void;
}) {
  const id = useId();
  const local = scheduleDateTime(value, timeZone);
  const date = local.slice(0, 10);
  const time = local.length >= 16 ? local.slice(11, 16) : "";
  const setDate = (next: string) => onChange(!next ? "" : time || !optionalTime ? `${next}T${time || "09:00"}` : next);
  const setTime = (next: string) => onChange(date ? (next ? `${date}T${next}` : date) : "");
  return <NextField label={label}>
    <div className="next-inbox-datetime">
      <input id={id} type="date" aria-label={`${label}日期`} className="next-field-input" value={date} onChange={event => setDate(event.target.value)} />
      <NextTimePicker label={`${label}时间`} value={time} onChange={setTime} disabled={!date} />
      {optionalTime && time && <NextButton variant="ghost" size="icon" aria-label={`清除${label}时间`} onClick={() => onChange(date)}>
        <X className="size-4" aria-hidden="true" />
      </NextButton>}
    </div>
  </NextField>;
}
