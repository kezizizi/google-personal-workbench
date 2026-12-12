import { useId, useState, type FormEvent } from "react";
import { Check, Circle } from "lucide-react";
import { cn } from "@/lib/utils";
import { api, ApiError } from "@/lib/api";
import { shiftDate, type CalendarEntry, type CalendarWrite, type Recurrence } from "@/lib/calendarWeek";
import { scheduleDateTime, type Category, type Project } from "@/lib/model";
import { addMinutesLocal, joinDateTime, splitDateTime, weekdayIndex } from "@/lib/nextCalendar";
import { NextButton, NextCheckbox, NextDialog, NextDisabledReason, NextSelect, NextTimePicker } from "./next-ui";

const WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const END_OFFSETS = [
  { label: "+30 分钟", minutes: 30 },
  { label: "+1 小时", minutes: 60 },
  { label: "+2 小时", minutes: 120 },
];

type Frequency = Recurrence["frequency"] | "none";

/** 新版日程弹窗：功能与旧版 CalendarEntryDialog 一一对应（CAL-06.02 … CAL-06.05），控件换成共享组件。 */
export function NextCalendarEntryDialog({ entry, occurrence, initial, day, categories, cards, zone, openCard, close, changed, linked }: {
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
  const allDayEnd = entry?.all_day && endLocal > startLocal ? shiftDate(endLocal, -1) : endLocal;
  const firstStart = splitDateTime(startLocal || initial?.start || day + "T09:00");
  const firstEnd = splitDateTime(entry ? allDayEnd : initial?.end || "");
  const [kind, setKind] = useState(entry?.kind ?? "event");
  const [title, setTitle] = useState(entry?.title ?? "");
  const [category, setCategory] = useState(entry?.category ?? "");
  const [cardId, setCardId] = useState(entry?.card_id ?? "");
  const [allDay, setAllDay] = useState(entry?.all_day ?? false);
  const [startDate, setStartDate] = useState(firstStart.date);
  const [startTime, setStartTime] = useState(entry?.all_day ? "" : firstStart.time);
  // 同一天时结束日期留空（沿用「默认同一天」），开始日期改了结束日期不会被甩在旧日期上
  const [endDate, setEndDate] = useState(entry?.all_day || firstEnd.date !== firstStart.date ? firstEnd.date : "");
  const [endTime, setEndTime] = useState(entry?.all_day ? "" : firstEnd.time);
  const [due, setDue] = useState(entry ? dueLocal.slice(0, 10) : day);
  const [dueTime, setDueTime] = useState(dueLocal.slice(11));
  const [done, setDone] = useState(entry?.status === "done");
  const [frequency, setFrequency] = useState<Frequency>(entry?.recurrence?.frequency ?? "none");
  const [weekdays, setWeekdays] = useState<number[]>(entry?.recurrence?.frequency === "weekly" ? entry.recurrence.weekdays : []);
  const [monthDay, setMonthDay] = useState(entry?.recurrence?.frequency === "monthly" ? String(entry.recurrence.month_day) : "");
  const [until, setUntil] = useState(entry?.recurrence?.until ?? "");
  const [location, setLocation] = useState(entry?.location ?? "");
  const [notes, setNotes] = useState(entry?.notes ?? "");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // 设为行动卡后弹窗不关闭：用返回的日程版本继续编辑，下拉框里补上新卡。
  const [revision, setRevision] = useState(entry?.revision ?? 0);
  const [linkedId, setLinkedId] = useState(entry?.card_id ?? "");
  const [created, setCreated] = useState<{ id: string; name: string }>();
  const ids = { title: useId(), kind: useId(), category: useId(), startDate: useId(), endDate: useId(), due: useId(),
    frequency: useId(), monthDay: useId(), until: useId(), location: useId(), notes: useId(), card: useId(),
    saveReason: useId(), kindReason: useId(), cardReason: useId() };
  const occurrenceDay = occurrence?.occurrence_date;
  const occurrenceDone = occurrenceDay && entry?.completed_occurrence_dates?.includes(occurrenceDay);
  const recurring = frequency !== "none";
  const missingTitle = !title.trim();
  const startStamp = joinDateTime(startDate, allDay ? "" : startTime);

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
    let startAt = startStamp;
    let endAt = "";
    if (kind === "event") {
      if (!startDate) { setError("请填写开始日期。"); return null; }
      if (!allDay && !startTime) { setError("请填写开始时间。"); return null; }
      if (allDay) {
        endAt = endDate ? shiftDate(endDate, 1) : "";
        if (endDate && endDate < startDate) { setError("结束时间不能早于开始时间。"); return null; }
      } else {
        if (endDate && endDate !== startDate && !endTime) { setError("请填写结束时间。"); return null; }
        endAt = endTime ? `${endDate || startDate}T${endTime}` : "";
        if (endAt && endAt < startAt) { setError("结束时间不能早于开始时间。"); return null; }
      }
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
    startAt = kind === "event" ? startAt : "";
    return {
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
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (missingTitle) return;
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
    setAllDay(value);
    if (value) return;
    setStartTime(current => current || "09:00");
    const begin = startTime || "09:00";
    setEndTime(current => current || (endDate ? addMinutesLocal(`${startDate || day}T${begin}`, 60).slice(11, 16) : ""));
  }

  function changeFrequency(value: Frequency) {
    setFrequency(value);
    // 切到「每周」时默认勾选当天，避免空选保存失败（巡检第 13 条）。
    if (value === "weekly" && !weekdays.length) {
      const base = kind === "event" ? startDate : due;
      if (base) setWeekdays([weekdayIndex(base)]);
    }
  }

  const onClose = () => { if (!busy) close(); };

  if (entry && confirmDelete) return <NextDialog title="删除日程" busy={busy} onClose={onClose}>
    <p className="ncal-hint" style={{ fontSize: "var(--next-text-base)", color: "var(--next-text-primary)" }}>
      确定删除「{entry.title}」{entry.recurrence ? "的整个重复系列" : ""}？
    </p>
    {error && <div role="alert" className="next-alert-danger">{error}</div>}
    <div className="ncal-foot">
      <NextButton disabled={busy} onClick={() => { setError(""); setConfirmDelete(false); }}>返回</NextButton>
      <NextButton variant="danger-solid" data-feature="CAL-06.05" disabled={busy}
        onClick={() => void write({ op: "delete", id: entry.id, expected_revision: revision })}>
        {busy ? "正在删除…" : "确认删除"}
      </NextButton>
    </div>
  </NextDialog>;

  const dateTimeRow = (opts: { dateId: string; dateLabel: string; date: string; setDate: (v: string) => void; time?: string;
    setTime?: (v: string) => void; timeLabel?: string; required?: boolean; extra?: React.ReactNode }) => (
    <div className="next-field-group">
      <label className="next-field-label" htmlFor={opts.dateId}>{opts.dateLabel}</label>
      <div className="ncal-when-row">
        <input id={opts.dateId} type="date" className="next-field-input" value={opts.date} required={opts.required}
          onChange={event => opts.setDate(event.target.value)} />
        {opts.setTime && <NextTimePicker label={opts.timeLabel || "时间"} value={opts.time || ""} onChange={opts.setTime} disabled={busy} />}
      </div>
      {opts.extra}
    </div>
  );

  return <NextDialog wide busy={busy} title={entry ? "编辑日程" : "新建日程"} onClose={onClose}>
    <form className="ncal-dialog-form" onSubmit={save}>
      {entry?.recurrence && <div className="ncal-occurrence-bar">
        <span>{occurrenceDay ? `本次发生于 ${occurrenceDay}，保存将更新整个系列。` : "保存将更新整个重复系列。"}</span>
        {entry.kind === "todo" && occurrenceDay && <NextButton data-feature="CAL-06.03" size="sm" disabled={busy}
          onClick={() => void write({ op: "update", id: entry.id, expected_revision: revision,
            fields: { occurrence_completion: { date: occurrenceDay, done: !occurrenceDone } } })}>
          {occurrenceDone ? "撤销本次完成" : "完成本次"}
        </NextButton>}
      </div>}
      <fieldset data-feature="CAL-06.02" disabled={busy} className="ncal-fieldset">
        <div className="next-field-group">
          <label className="next-field-label" htmlFor={ids.title}>名称</label>
          <input id={ids.title} className="next-field-input" value={title} required autoFocus={!entry}
            onChange={event => setTitle(event.target.value)} />
        </div>
        <div className="next-field-row-2">
          <div className="next-field-group">
            <label className="next-field-label" htmlFor={ids.kind}>类型</label>
            <NextSelect id={ids.kind} value={kind} disabled={!!entry} aria-describedby={entry ? ids.kindReason : undefined}
              onChange={event => setKind(event.target.value === "todo" ? "todo" : "event")}>
              <option value="event">活动</option><option value="todo">待办</option>
            </NextSelect>
            {entry && <NextDisabledReason id={ids.kindReason} className="ncal-hint">创建后不能改类型</NextDisabledReason>}
          </div>
          <div className="next-field-group">
            <label className="next-field-label" htmlFor={ids.category}>分类</label>
            <NextSelect id={ids.category} value={category} onChange={event => setCategory(event.target.value)}>
              <option value="">未分类</option>
              {categories.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
              {category && !categories.some(item => item.id === category) && <option value={category}>原分类已移除</option>}
            </NextSelect>
          </div>
        </div>
        {kind === "event" ? <>
          <NextCheckbox label="全天" checked={allDay} onCheckedChange={toggleAllDay} disabled={busy} />
          {dateTimeRow({ dateId: ids.startDate, dateLabel: allDay ? "开始日期" : "开始", date: startDate, setDate: setStartDate, required: true,
            ...(allDay ? {} : { time: startTime, setTime: setStartTime, timeLabel: "开始时间" }) })}
          {dateTimeRow({ dateId: ids.endDate, dateLabel: allDay ? "最后一天（可选）" : "结束（可选，默认同一天）", date: endDate, setDate: setEndDate,
            ...(allDay ? {} : { time: endTime, setTime: setEndTime, timeLabel: "结束时间" }),
            extra: allDay ? undefined : <div className="ncal-offsets" role="group" aria-label="结束时间偏移">
              {END_OFFSETS.map(offset => <NextButton key={offset.label} size="sm" disabled={busy || !startStamp.includes("T")}
                onClick={() => {
                  const next = addMinutesLocal(startStamp, offset.minutes);
                  if (!next) return;
                  setEndDate(next.slice(0, 10) === startDate ? "" : next.slice(0, 10));
                  setEndTime(next.slice(11, 16));
                }}>{offset.label}</NextButton>)}
            </div> })}
          <div className="next-field-group">
            <label className="next-field-label" htmlFor={ids.location}>地点</label>
            <input id={ids.location} className="next-field-input" value={location} onChange={event => setLocation(event.target.value)} />
          </div>
        </> : <>
          <div className="ncal-due-row">
            <div className="next-field-group">
              <label className="next-field-label" htmlFor={ids.due}>{recurring ? "截止日期" : "截止日期（可选）"}</label>
              <input id={ids.due} type="date" className="next-field-input" value={due} required={recurring}
                onChange={event => setDue(event.target.value)} />
            </div>
            {due && <div className="next-field-group">
              <span className="next-field-label">截止时间（可选）</span>
              <NextTimePicker label="截止时间" value={dueTime} onChange={setDueTime} disabled={busy} />
            </div>}
          </div>
        </>}
        <div data-feature="CAL-06.04" className="next-field-group">
          <div className="ncal-link-row">
            <label className="next-field-label" htmlFor={ids.card}>关联行动卡</label>
            {!cardId && !linkedId && <NextButton size="sm" disabled={busy || !entry || missingTitle}
              aria-describedby={!entry || missingTitle ? ids.cardReason : undefined} onClick={() => void makeCard()}>
              设为行动卡
            </NextButton>}
            {cardId && (created?.id === cardId || cards?.some(item => item.id === cardId)) && openCard && (
              <NextButton size="sm" variant="ghost" onClick={() => { close(); openCard(cardId); }}>查看行动卡</NextButton>
            )}
          </div>
          <NextSelect id={ids.card} value={cardId} onChange={event => setCardId(event.target.value)}>
            <option value="">不关联</option>
            {(cards || []).filter(item => item.status !== "archived" || item.id === cardId)
              .map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            {created && !cards?.some(item => item.id === created.id) && <option value={created.id}>{created.name}</option>}
            {cardId && created?.id !== cardId && !cards?.some(item => item.id === cardId) && <option value={cardId}>原行动卡已删除</option>}
          </NextSelect>
          {!cardId && !linkedId && (!entry || missingTitle) && <NextDisabledReason id={ids.cardReason} className="ncal-hint">
            {!entry ? "先保存日程，才能设为行动卡。" : "先填写名称，才能设为行动卡。"}
          </NextDisabledReason>}
          {created?.id === cardId && <p className="ncal-hint" role="status">已创建并关联行动卡</p>}
          {entry?.card_deleted && !created && !cardId && <p className="ncal-hint">原关联的行动卡已删除，此日程已失去关联。</p>}
        </div>
        <div data-feature="CAL-06.03" className="next-field-group">
          <label className="next-field-label" htmlFor={ids.frequency}>重复</label>
          <NextSelect id={ids.frequency} value={frequency} disabled={busy} style={{ maxWidth: "12rem" }} onChange={event => {
            const { value } = event.target;
            if (value === "none" || value === "daily" || value === "weekly" || value === "monthly") changeFrequency(value);
          }}>
            <option value="none">不重复</option><option value="daily">每天</option>
            <option value="weekly">每周</option><option value="monthly">每月</option>
          </NextSelect>
        </div>
        {frequency === "weekly" && <div role="group" aria-label="每周重复日期" className="ncal-weekdays">
          {WEEKDAYS.map((label, index) => <NextCheckbox key={label} label={label} checked={weekdays.includes(index)} disabled={busy}
            onCheckedChange={checked => setWeekdays(current => checked ? [...current, index] : current.filter(item => item !== index))} />)}
        </div>}
        {frequency === "monthly" && <div className="next-field-group">
          <label className="next-field-label" htmlFor={ids.monthDay}>每月几日</label>
          <input id={ids.monthDay} type="number" min={1} max={31} step={1} required className="next-field-input" value={monthDay}
            style={{ maxWidth: "8rem" }} onChange={event => setMonthDay(event.target.value)} />
        </div>}
        {recurring && <div className="next-field-group">
          <label className="next-field-label" htmlFor={ids.until}>重复结束日期（可选）</label>
          <input id={ids.until} type="date" className="next-field-input" value={until} style={{ maxWidth: "12rem" }}
            onChange={event => setUntil(event.target.value)} />
        </div>}
        <div className="next-field-group">
          <label className="next-field-label" htmlFor={ids.notes}>备注</label>
          <textarea id={ids.notes} className="next-field-textarea" rows={2} value={notes} onChange={event => setNotes(event.target.value)} />
        </div>
      </fieldset>
      {error && <div role="alert" className="next-alert-danger">{error}</div>}
      <div className="ncal-foot">
        {entry && <NextButton data-feature="CAL-06.05" variant="danger-outline" className="ncal-foot-start" disabled={busy}
          onClick={() => { setError(""); setConfirmDelete(true); }}>删除</NextButton>}
        {missingTitle && <NextDisabledReason id={ids.saveReason}>请先填写名称</NextDisabledReason>}
        {kind === "todo" && !recurring && <button type="button" aria-pressed={done} disabled={busy}
          className={cn("ncal-done-btn", done && "is-done")} onClick={() => setDone(value => !value)}>
          {done ? <Check aria-hidden="true" className="size-4" strokeWidth={3} /> : <Circle aria-hidden="true" className="size-4" />}
          已完成
        </button>}
        <NextButton data-feature="CAL-06.02" type="submit" variant="primary" disabled={busy || missingTitle}
          aria-describedby={missingTitle ? ids.saveReason : undefined}>{busy ? "正在保存…" : "保存"}</NextButton>
      </div>
    </form>
  </NextDialog>;
}
