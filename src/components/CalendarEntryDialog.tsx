import { useId, useState, type FormEvent, type ReactNode } from "react";
import { Button, Checkbox, Dialog, Input, Select, Textarea } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { shiftDate, type CalendarEntry, type CalendarWrite, type Recurrence } from "@/lib/calendarWeek";
import { scheduleDateTime, type Category, type Project } from "@/lib/model";
import { cn } from "@/lib/utils";
import { Notice } from "./shared";

const WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const QUICK_TIMES = ["08:00", "09:00", "10:00", "12:00", "14:00", "15:00", "16:00", "18:00", "20:00", "21:00"];
const END_OFFSETS = [
  { label: "+30 分钟", minutes: 30 },
  { label: "+1 小时", minutes: 60 },
  { label: "+2 小时", minutes: 120 },
];

function addMinutesLocal(value: string, minutes: number): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(value.slice(0, 16));
  if (!m) return "";
  const dt = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5]) + minutes));
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${dt.getUTCFullYear()}-${pad(dt.getUTCMonth() + 1)}-${pad(dt.getUTCDate())}T${pad(dt.getUTCHours())}:${pad(dt.getUTCMinutes())}`;
}

function QuickTimeBar({ label, value, onPick, extra }: {
  label: string; value: string; onPick: (time: string) => void; extra?: ReactNode;
}) {
  return <div role="group" aria-label={label} className="flex flex-wrap gap-1">
    {extra}
    {QUICK_TIMES.map(time => {
      const active = value === time;
      return <Button key={time} type="button" variant="ghost" size="sm" aria-pressed={active}
        className={cn("min-h-0 h-auto border px-1.5 py-0.5 text-xs tabular-nums",
          active ? "border-transparent bg-fill font-semibold" : "border-hairline bg-card text-ink-secondary")}
        onClick={() => onPick(time)}>{time}</Button>;
    })}
  </div>;
}

export function CalendarEntryDialog({ entry, occurrence, initial, day, categories, cards, zone, openCard, close, changed, linked }: {
  entry?: CalendarEntry;
  occurrence?: CalendarEntry;
  initial?: { start: string; end: string };
  day: string;
  categories: Category[];
  cards?: Project[];
  zone?: string;
  openCard?: (id: string) => void;
  close: () => void;
  changed: () => void;
  linked?: () => void;
}) {
  const startLocal = scheduleDateTime(entry?.start_at, zone);
  const endLocal = scheduleDateTime(entry?.end_at, zone);
  const dueLocal = scheduleDateTime(entry?.due_at, zone);
  const [kind, setKind] = useState(entry?.kind ?? "event");
  const [title, setTitle] = useState(entry?.title ?? "");
  const [category, setCategory] = useState(entry?.category ?? "");
  const [cardId, setCardId] = useState(entry?.card_id ?? "");
  const [allDay, setAllDay] = useState(entry?.all_day ?? false);
  const [start, setStart] = useState(startLocal || initial?.start || day + "T09:00");
  const [end, setEnd] = useState(entry?.all_day && endLocal > startLocal ? shiftDate(endLocal, -1) : endLocal || initial?.end || "");
  const [due, setDue] = useState(entry ? dueLocal.slice(0, 10) : day);
  const [dueTime, setDueTime] = useState(dueLocal.slice(11));
  const [done, setDone] = useState(entry?.status === "done");
  const [frequency, setFrequency] = useState<Recurrence["frequency"] | "none">(entry?.recurrence?.frequency ?? "none");
  const [weekdays, setWeekdays] = useState(entry?.recurrence?.frequency === "weekly" ? entry.recurrence.weekdays : []);
  const [monthDay, setMonthDay] = useState(entry?.recurrence?.frequency === "monthly" ? String(entry.recurrence.month_day) : "");
  const [until, setUntil] = useState(entry?.recurrence?.until ?? "");
  const [location, setLocation] = useState(entry?.location ?? "");
  const [notes, setNotes] = useState(entry?.notes ?? "");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // 设为行动卡后对话框不关闭：用返回的日程版本继续编辑，下拉框里补上新卡。
  const [revision, setRevision] = useState(entry?.revision ?? 0);
  const [linkedId, setLinkedId] = useState(entry?.card_id ?? ""); // 已保存的关联
  const [created, setCreated] = useState<{ id: string; name: string }>();
  const startId = useId();
  const endId = useId();
  const dueTimeId = useId();
  const occurrenceDay = occurrence?.occurrence_date;
  const occurrenceDone = occurrenceDay && entry?.completed_occurrence_dates?.includes(occurrenceDay);
  const recurring = frequency !== "none";

  async function write(body: CalendarWrite) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await api.writeCalendarEntry(body);
      changed();
    } catch (reason) {
      if (reason instanceof ApiError && (reason.status === 409 || reason.status === 404)) {
        setError("日程已在别处修改或删除，请关闭后重新打开。");
      } else {
        setError(reason instanceof Error ? reason.message : String(reason));
      }
    } finally {
      setBusy(false);
    }
  }

  function buildFields(withCard: boolean) {
    const date = (value: string) => allDay ? value.slice(0, 10) : value;
    const startAt = date(start);
    const endAt = end && (allDay ? shiftDate(end.slice(0, 10), 1) : end);
    if (kind === "event" && end && date(end) < startAt) {
      setError("结束时间不能早于开始时间。");
      return null;
    }
    const dueAt = due && (dueTime ? `${due}T${dueTime}` : due);
    if (frequency === "weekly" && !weekdays.length) {
      setError("请至少选择一个重复星期。");
      return null;
    }
    const ending = until ? { until } : {};
    let recurrence: Recurrence | null = null;
    if (frequency === "daily") recurrence = { frequency, ...ending };
    if (frequency === "weekly") recurrence = { frequency, weekdays, ...ending };
    if (frequency === "monthly") recurrence = { frequency, month_day: Number(monthDay), ...ending };
    const fields = {
      kind,
      title: title.trim(),
      ...(category !== entry?.category ? { category } : {}),
      ...(withCard && (cardId !== linkedId || (entry?.card_deleted && !created)) ? { card_id: cardId } : {}),
      notes,
      ...(recurrence || entry?.recurrence ? { recurrence } : {}),
      ...(kind === "event" ? {
        start_at: entry && startAt === startLocal ? entry.start_at : startAt,
        end_at: entry && endAt === endLocal ? entry.end_at : endAt,
        location,
      } : {
        due_at: entry && dueAt === dueLocal ? entry.due_at : dueAt,
        ...(!recurring ? { status: done ? "done" as const : "open" as const } : {}),
      }),
    };
    return fields;
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = buildFields(true);
    if (fields) void write(entry ? { op: "update", id: entry.id, expected_revision: revision, fields } : { op: "create", fields });
  }

  // 以表单当前内容为准：未保存的修改和日程一起保存，再建卡并关联，后端一个事务完成。
  async function makeCard() {
    if (busy || !entry) return;
    const fields = buildFields(false);
    if (!fields) return;
    setBusy(true);
    setError("");
    try {
      const { item } = await api.writeCalendarEntry({ op: "create_card", id: entry.id, expected_revision: revision, fields });
      if (item?.card_id) {
        setRevision(item.revision);
        setLinkedId(item.card_id);
        setCardId(item.card_id);
        setCreated({ id: item.card_id, name: item.title });
        linked?.();
      } else {
        setError("创建行动卡失败，请稍后重试。");
      }
    } catch (reason) {
      if (reason instanceof ApiError && (reason.status === 409 || reason.status === 404)) {
        setError("日程已在别处修改或删除，请关闭后重新打开。");
      } else {
        setError(reason instanceof Error ? reason.message : String(reason));
      }
    } finally {
      setBusy(false);
    }
  }

  function toggleAllDay(value: boolean) {
    setStart(current => value ? current.slice(0, 10) : current ? current + "T09:00" : "");
    setEnd(current => value ? current.slice(0, 10) : current ? current + "T10:00" : "");
    setAllDay(value);
  }

  if (entry && confirmDelete) return <Dialog title="删除日程" onClose={() => { if (!busy) close(); }}>
    <p className="break-words text-sm">确定删除「{entry.title}」{entry.recurrence ? "的整个重复系列" : ""}？</p>
    {error && <Notice error>{error}</Notice>}
    <div className="mt-4 flex justify-end gap-2">
      <Button variant="secondary" disabled={busy} onClick={() => { setError(""); setConfirmDelete(false); }}>返回</Button>
      <Button data-feature="CAL-06.05" disabled={busy} onClick={() => void write({ op: "delete", id: entry.id, expected_revision: revision })}>
        {busy ? "正在删除…" : "确认删除"}
      </Button>
    </div>
  </Dialog>;

  return <Dialog title={entry ? "编辑日程" : "新建日程"} onClose={() => { if (!busy) close(); }}>
    <form className="grid gap-3 text-sm" onSubmit={save}>
      {entry?.recurrence && <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-ink-secondary">{occurrenceDay ? `本次发生于 ${occurrenceDay}，保存将更新整个系列。` : "保存将更新整个重复系列。"}</p>
        {entry.kind === "todo" && occurrenceDay && <Button data-feature="CAL-06.03" type="button" variant="secondary" disabled={busy}
          onClick={() => void write({ op: "update", id: entry.id, expected_revision: revision,
            fields: { occurrence_completion: { date: occurrenceDay, done: !occurrenceDone } } })}>
          {occurrenceDone ? "撤销本次完成" : "完成本次"}
        </Button>}
      </div>}
      <fieldset data-feature="CAL-06.02" disabled={busy} className="grid min-w-0 gap-3">
        <label className="grid gap-1">名称<Input value={title} onChange={event => setTitle(event.target.value)} required /></label>
        <div className="grid grid-cols-2 gap-3">
          <div data-feature="CAL-06.04" className="grid min-w-0 gap-1">类型<Select aria-label="类型" value={kind} disabled={!!entry} onChange={event => setKind(event.target.value === "todo" ? "todo" : "event")}>
            <option value="event">活动</option><option value="todo">待办</option>
          </Select></div>
          <div data-feature="CAL-06.04" className="grid min-w-0 gap-1">分类<Select aria-label="分类" value={category} onChange={event => setCategory(event.target.value)}>
            <option value="">未分类</option>
            {categories.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            {category && !categories.some(item => item.id === category) && <option value={category}>原分类已移除</option>}
          </Select></div>
        </div>
        {kind === "event" ? <>
          <Checkbox label="全天" checked={allDay} onChange={toggleAllDay} disabled={busy} />
          <div className="grid gap-1.5">
            <label htmlFor={startId}>{allDay ? "开始日期" : "开始时间"}</label>
            <Input id={startId} type={allDay ? "date" : "datetime-local"} value={start} required onChange={event => setStart(event.target.value)} />
            {!allDay && <QuickTimeBar label="开始常用时间" value={start.slice(11, 16)}
              onPick={time => setStart(`${start.slice(0, 10) || day}T${time}`)} />}
          </div>
          <div className="grid gap-1.5">
            <label htmlFor={endId}>{allDay ? "最后一天（可选）" : "结束时间（可选）"}</label>
            <Input id={endId} type={allDay ? "date" : "datetime-local"} value={end} onChange={event => setEnd(event.target.value)} />
            {!allDay && <QuickTimeBar label="结束常用时间" value={end.slice(11, 16)}
              onPick={time => setEnd(`${end.slice(0, 10) || start.slice(0, 10) || day}T${time}`)}
              extra={/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(start) ? END_OFFSETS.map(offset => (
                <Button key={offset.label} type="button" variant="secondary" size="sm"
                  className="min-h-0 h-auto px-1.5 py-0.5 text-xs tabular-nums"
                  onClick={() => {
                    const next = addMinutesLocal(start, offset.minutes);
                    if (next) setEnd(next);
                  }}>{offset.label}</Button>
              )) : null} />}
          </div>
          <label className="grid gap-1">地点<Input value={location} onChange={event => setLocation(event.target.value)} /></label>
        </> : <>
          <label className="grid gap-1">{recurring ? "截止日期" : "截止日期（可选）"}<Input type="date" value={due}
            required={recurring} onChange={event => setDue(event.target.value)} /></label>
          {due && <div className="grid gap-1.5">
            <label htmlFor={dueTimeId}>截止时间（可选）</label>
            <Input id={dueTimeId} type="time" value={dueTime} onChange={event => setDueTime(event.target.value)} />
            <QuickTimeBar label="截止常用时间" value={dueTime.slice(0, 5)} onPick={setDueTime} />
          </div>}
          {!recurring && <Checkbox label="已完成" checked={done} onChange={setDone} disabled={busy} />}
        </>}
        <div data-feature="CAL-06.03" className="grid gap-1">重复<Select aria-label="重复" value={frequency} disabled={busy} onChange={event => {
          const { value } = event.target;
          if (value === "none" || value === "daily" || value === "weekly" || value === "monthly") setFrequency(value);
        }}>
          <option value="none">不重复</option><option value="daily">每天</option>
          <option value="weekly">每周</option><option value="monthly">每月</option>
        </Select></div>
        {frequency === "weekly" && <div role="group" aria-label="每周重复日期" className="flex flex-wrap gap-2">
          {WEEKDAYS.map((label, index) => <Checkbox key={label} label={label} checked={weekdays.includes(index)}
            disabled={busy} onChange={checked => setWeekdays(current => checked ? [...current, index] : current.filter(day => day !== index))} />)}
        </div>}
        {frequency === "monthly" && <label className="grid gap-1">每月几日
          <Input type="number" min={1} max={31} step={1} required value={monthDay} onChange={event => setMonthDay(event.target.value)} />
        </label>}
        {recurring && <label className="grid gap-1">重复结束日期（可选）
          <Input type="date" value={until} onChange={event => setUntil(event.target.value)} />
        </label>}
        <label className="grid gap-1">备注<Textarea rows={2} value={notes} onChange={event => setNotes(event.target.value)} /></label>
        <div data-feature="CAL-06.04" className="grid min-w-0 gap-1">
          <div className="flex items-center justify-between gap-2">
            <span>关联行动卡</span>
            {!cardId && !linkedId && <Button type="button" variant="secondary" size="sm" disabled={busy || !entry || !title.trim()} onClick={() => void makeCard()}>
              设为行动卡
            </Button>}
            {cardId && (created?.id === cardId || cards?.some(item => item.id === cardId)) && openCard && (
              <Button type="button" variant="ghost" size="sm" className="h-auto px-1.5 py-0.5 text-xs text-primary"
                onClick={() => { close(); openCard(cardId); }}>
                查看行动卡
              </Button>
            )}
          </div>
          <Select aria-label="关联行动卡" value={cardId} onChange={event => setCardId(event.target.value)}>
            <option value="">不关联</option>
            {(cards || []).filter(item => item.status !== "archived" || item.id === cardId)
              .map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            {created && !cards?.some(item => item.id === created.id) && <option value={created.id}>{created.name}</option>}
            {cardId && created?.id !== cardId && !cards?.some(item => item.id === cardId) && <option value={cardId}>原行动卡已删除</option>}
          </Select>
          {created?.id === cardId && <Notice>已创建并关联行动卡</Notice>}
          {!entry && <p className="text-xs text-ink-secondary">先保存日程，才能设为行动卡。</p>}
          {entry?.card_deleted && !created && !cardId && <Notice>原关联的行动卡已删除，此日程已失去关联。</Notice>}
        </div>
      </fieldset>
      {error && <Notice error>{error}</Notice>}
      <div className="flex justify-end gap-2">
        {entry && <Button data-feature="CAL-06.05" className="mr-auto text-danger" variant="ghost" disabled={busy} onClick={() => { setError(""); setConfirmDelete(true); }}>删除</Button>}
        <Button variant="secondary" disabled={busy} onClick={close}>取消</Button>
        <Button data-feature="CAL-06.02" type="submit" disabled={busy || !title.trim()}>{busy ? "正在保存…" : "保存"}</Button>
      </div>
    </form>
  </Dialog>;
}
