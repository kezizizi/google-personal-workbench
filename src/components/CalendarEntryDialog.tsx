import { useState, type FormEvent } from "react";
import { Button, Checkbox, Dialog, Input, Select, Textarea } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { shiftDate, type CalendarEntry, type CalendarWrite } from "@/lib/calendarWeek";
import { scheduleDateTime, type Category } from "@/lib/model";
import { Notice } from "./shared";

export function CalendarEntryDialog({ entry, day, initial, categories, zone, close, changed }: {
  entry?: CalendarEntry;
  initial?: { start: string; end: string };
  day: string;
  categories: Category[];
  zone?: string;
  close: () => void;
  changed: () => void;
}) {
  const startLocal = scheduleDateTime(entry?.start_at, zone);
  const endLocal = scheduleDateTime(entry?.end_at, zone);
  const dueLocal = scheduleDateTime(entry?.due_at, zone);
  const [kind, setKind] = useState(entry?.kind ?? "event");
  const [title, setTitle] = useState(entry?.title ?? "");
  const [category, setCategory] = useState(entry?.category ?? "");
  const [allDay, setAllDay] = useState(entry?.all_day ?? false);
  const [start, setStart] = useState(startLocal || initial?.start || day + "T09:00");
  const [end, setEnd] = useState(entry?.all_day && endLocal > startLocal ? shiftDate(endLocal, -1) : endLocal || initial?.end || "");
  const [due, setDue] = useState(entry ? dueLocal.slice(0, 10) : day);
  const [dueTime, setDueTime] = useState(dueLocal.slice(11));
  const [done, setDone] = useState(entry?.status === "done");
  const [location, setLocation] = useState(entry?.location ?? "");
  const [notes, setNotes] = useState(entry?.notes ?? "");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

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

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const date = (value: string) => allDay ? value.slice(0, 10) : value;
    const startAt = date(start);
    const endAt = end && (allDay ? shiftDate(end.slice(0, 10), 1) : end);
    if (kind === "event" && end && date(end) < startAt) {
      setError("结束时间不能早于开始时间。");
      return;
    }
    const dueAt = due && (dueTime ? `${due}T${dueTime}` : due);
    const fields = {
      kind,
      title: title.trim(),
      ...(category !== entry?.category ? { category } : {}),
      notes,
      ...(kind === "event" ? {
        start_at: entry && startAt === startLocal ? entry.start_at : startAt,
        end_at: entry && endAt === endLocal ? entry.end_at : endAt,
        location,
      } : {
        due_at: entry && dueAt === dueLocal ? entry.due_at : dueAt,
        status: done ? "done" as const : "open" as const,
      }),
    };
    void write(entry ? { op: "update", id: entry.id, expected_revision: entry.revision, fields } : { op: "create", fields });
  }

  function toggleAllDay(value: boolean) {
    setStart(current => value ? current.slice(0, 10) : current ? current + "T09:00" : "");
    setEnd(current => value ? current.slice(0, 10) : current ? current + "T10:00" : "");
    setAllDay(value);
  }

  if (entry && confirmDelete) return <Dialog title="删除日程" onClose={() => { if (!busy) close(); }}>
    <p className="break-words text-sm">确定删除「{entry.title}」？</p>
    {error && <Notice error>{error}</Notice>}
    <div className="mt-4 flex justify-end gap-2">
      <Button variant="secondary" disabled={busy} onClick={() => { setError(""); setConfirmDelete(false); }}>返回</Button>
      <Button disabled={busy} onClick={() => void write({ op: "delete", id: entry.id, expected_revision: entry.revision })}>
        {busy ? "正在删除…" : "确认删除"}
      </Button>
    </div>
  </Dialog>;

  return <Dialog title={entry ? "编辑日程" : "新建日程"} onClose={() => { if (!busy) close(); }}>
    <form className="grid gap-3 text-sm" onSubmit={save}>
      <fieldset disabled={busy} className="grid min-w-0 gap-3">
        <label className="grid gap-1">名称<Input value={title} onChange={event => setTitle(event.target.value)} required /></label>
        <div className="grid grid-cols-2 gap-3">
          <div className="grid min-w-0 gap-1">类型<Select aria-label="类型" value={kind} disabled={!!entry} onChange={event => setKind(event.target.value === "todo" ? "todo" : "event")}>
            <option value="event">活动</option><option value="todo">待办</option>
          </Select></div>
          <div className="grid min-w-0 gap-1">分类<Select aria-label="分类" value={category} onChange={event => setCategory(event.target.value)}>
            <option value="">未分类</option>
            {categories.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            {category && !categories.some(item => item.id === category) && <option value={category}>原分类已移除</option>}
          </Select></div>
        </div>
        {kind === "event" ? <>
          <Checkbox label="全天" checked={allDay} onChange={toggleAllDay} disabled={busy} />
          <label className="grid gap-1">{allDay ? "开始日期" : "开始时间"}
            <Input type={allDay ? "date" : "datetime-local"} value={start} required onChange={event => setStart(event.target.value)} />
          </label>
          <label className="grid gap-1">{allDay ? "最后一天（可选）" : "结束时间（可选）"}
            <Input type={allDay ? "date" : "datetime-local"} value={end} onChange={event => setEnd(event.target.value)} />
          </label>
          <label className="grid gap-1">地点<Input value={location} onChange={event => setLocation(event.target.value)} /></label>
        </> : <>
          <label className="grid gap-1">截止日期（可选）<Input type="date" value={due} onChange={event => setDue(event.target.value)} /></label>
          {due && <label className="grid gap-1">截止时间（可选）<Input type="time" value={dueTime} onChange={event => setDueTime(event.target.value)} /></label>}
          <Checkbox label="已完成" checked={done} onChange={setDone} disabled={busy} />
        </>}
        <label className="grid gap-1">备注<Textarea rows={2} value={notes} onChange={event => setNotes(event.target.value)} /></label>
      </fieldset>
      {error && <Notice error>{error}</Notice>}
      <div className="flex justify-end gap-2">
        {entry && <Button className="mr-auto text-danger" variant="ghost" disabled={busy} onClick={() => { setError(""); setConfirmDelete(true); }}>删除</Button>}
        <Button variant="secondary" disabled={busy} onClick={close}>取消</Button>
        <Button type="submit" disabled={busy || !title.trim()}>{busy ? "正在保存…" : "保存"}</Button>
      </div>
    </form>
  </Dialog>;
}
