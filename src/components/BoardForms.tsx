import { useState } from "react";
import { X } from "lucide-react";
import { apiPost } from "@/lib/api";
import { CATEGORY_COLORS, CATEGORY_ICONS } from "@/lib/icons";
import { cardStates, scheduleDateTime, type Category, type Source } from "@/lib/model";
import { cn } from "@/lib/utils";
import { Button, Input, Select, Textarea } from "./ui/controls";
import { DatePicker, TimePicker } from "./ui/datetime";
import { Tabs } from "./ui/overlays";
import { useToast } from "./ui/toast";
import { Field, Notice, useAction } from "./shared";

export function DateTimeField({ label, value, dateOnly, optionalTime, timeZone, onChange }: {
  label: string; value: string; dateOnly: boolean; optionalTime?: boolean; timeZone?: string; onChange: (value: string) => void;
}) {
  const datePart = value.slice(0, 10);
  const hasTime = value.length >= 16;
  const timePart = hasTime ? value.slice(11, 16) : (optionalTime ? "" : "09:00");
  const updateDate = (nextDate: string) => {
    if (!nextDate) { onChange(""); return; }
    if (dateOnly) { onChange(nextDate); return; }
    if (optionalTime) { onChange(hasTime ? `${nextDate}T${value.slice(11, 16)}` : nextDate); return; }
    onChange(`${nextDate}T${timePart}`);
  };
  const updateTime = (nextTime: string) => {
    const base = datePart || scheduleDateTime(new Date().toISOString(), timeZone).slice(0, 10);
    onChange(nextTime ? `${base}T${nextTime}` : base);
  };
  return <Field label={label}>
    <div className={cn("grid gap-2", !dateOnly && "grid-cols-[minmax(0,1fr)_128px]")}>
      <DatePicker value={datePart} onChange={updateDate} ariaLabel={label} />
      {!dateOnly && <div className="flex items-center gap-1">
        <div className="min-w-0 flex-1">
          <TimePicker value={datePart ? timePart : ""} placeholder={optionalTime ? "不限时间" : "选择时间"} onChange={updateTime} ariaLabel={`${label}时间`} />
        </div>
        {optionalTime && hasTime && <Button type="button" size="icon" variant="ghost" className="h-8 w-8 shrink-0" aria-label="清除时间" onClick={() => onChange(datePart)}>
          <X className="size-3.5" />
        </Button>}
      </div>}
    </div>
  </Field>;
}

export function UnifiedCreatePanel({ initialTab = "card", categories, initialCategory, googleAllowed, timeZone, onCardDone, onScheduleDone }: {
  initialTab?: "card" | "schedule"; categories: Category[]; initialCategory?: string; googleAllowed: boolean; timeZone?: string;
  onCardDone: (id: string) => Promise<void>; onScheduleDone: () => Promise<void>;
}) {
  const [tab, setTab] = useState<string>(initialTab);
  return <Tabs items={[{ value: "card", label: "行动卡" }, { value: "schedule", label: "日程与待办" }]} value={tab} onChange={setTab}>
    {tab === "card" ? <div className="grid gap-3">
      <Notice>适合需要拆解多步骤、持续记录进展或派发给 AI 助手协作的事务。</Notice>
      <NewCardForm categories={categories} initial={initialCategory} done={onCardDone} />
    </div> : <div className="grid gap-3">
      <Notice>适合按日期时间提醒的活动或待办；创建后可在右侧栏一键上板转为行动卡。</Notice>
      <ScheduleForm categories={categories} googleAllowed={googleAllowed} timeZone={timeZone} done={onScheduleDone} />
    </div>}
  </Tabs>;
}

export function NewCardForm({ categories, initial, done }: { categories: Category[]; initial?: string; done: (id: string) => Promise<void> }) {
  const action = useAction();
  const toast = useToast();
  const [name, setName] = useState("");
  const [category, setCategory] = useState(initial || categories[0]?.id || "");
  const [status, setStatus] = useState("pending");
  const [goal, setGoal] = useState("");
  const [key] = useState(() => "TASK-" + crypto.randomUUID());
  return <form className="grid gap-3" onSubmit={event => {
    event.preventDefault();
    void action.run(async () => {
      const result = await apiPost<{ id: string }>("/api/projects/upsert", {
        action: "create", id: key, name: name.trim(), category, status, goal: goal.trim(),
      });
      toast("行动卡已创建");
      await done(result.id);
    });
  }}>
    <Field label="行动卡标题"><Input autoFocus required value={name} placeholder="输入简明事务名称" onChange={event => setName(event.target.value)} /></Field>
    <div className="grid gap-2 sm:grid-cols-2">
      <Field label="分类"><Select value={category} onChange={event => setCategory(event.target.value)}>
        {!categories.length && <option value="">默认分类</option>}{categories.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </Select></Field>
      <Field label="状态"><Select value={status} onChange={event => setStatus(event.target.value)}>
        {Object.entries(cardStates).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </Select></Field>
    </div>
    <Field label="目标"><Textarea rows={3} value={goal} placeholder="希望达成什么结果" onChange={event => setGoal(event.target.value)} /></Field>
    {action.error && <Notice error>{action.error}</Notice>}
    <Button type="submit" className="justify-self-end" disabled={action.busy || !name.trim()}>{action.busy ? "创建中…" : "新建行动卡"}</Button>
  </form>;
}

export function CategoryForm({ categories, done }: { categories: Category[]; done: () => Promise<void> }) {
  const action = useAction();
  const toast = useToast();
  const [name, setName] = useState("");
  const [selected, setSelected] = useState("");
  const [icon, setIcon] = useState("leaf");
  const [color, setColor] = useState("sage");
  const [confirm, setConfirm] = useState(false);
  return <form className="grid gap-3" onSubmit={event => {
    event.preventDefault();
    void action.run(async () => {
      await apiPost("/api/categories/upsert", { action: selected ? "rename" : "create", id: selected || undefined, name: name.trim(), icon, color });
      toast(selected ? "分类已更新" : "分类已添加");
      await done();
    });
  }}>
    <Field label="分类"><Select value={selected} onChange={event => {
      const next = categories.find(item => item.id === event.target.value);
      setSelected(event.target.value);
      setConfirm(false);
      setName(next?.name || "");
      setIcon(next?.icon || "leaf");
      setColor(next?.color || "sage");
    }}>
      <option value="">添加分类</option>{categories.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}
    </Select></Field>
    <Field label="分类名称"><Input autoFocus required value={name} placeholder="输入分类名称" onChange={event => setName(event.target.value)} /></Field>
    <Field label="选择图标">
      <div className="grid grid-cols-5 gap-1.5 rounded-node bg-secondary p-2">
        {CATEGORY_ICONS.map(item => {
          const Icon = item.icon;
          const active = icon === item.id;
          return <button key={item.id} type="button" onClick={() => setIcon(item.id)} aria-pressed={active} aria-label={item.label} title={item.label}
            className={cn(
              "flex h-10 items-center justify-center rounded-input transition-all active:scale-95",
              active ? "bg-primary text-primary-foreground shadow-paper" : "bg-card text-slate hover:bg-accent hover:text-accent-foreground",
            )}>
            <Icon className="size-4" />
          </button>;
        })}
      </div>
    </Field>
    <Field label="卡片色调">
      <div className="flex flex-wrap items-center gap-2 rounded-node bg-secondary p-2.5">
        {CATEGORY_COLORS.map(item => {
          const active = color === item.id;
          return <button key={item.id} type="button" onClick={() => setColor(item.id)} aria-pressed={active} aria-label={item.label} title={item.label}
            className={cn(
              "size-7 rounded-pill border border-[var(--border-subtle)] transition-all active:scale-95",
              active && "scale-110 ring-2 ring-primary ring-offset-2 ring-offset-secondary",
            )}
            style={{ backgroundColor: `rgb(var(${item.varName}))` }} />;
        })}
      </div>
    </Field>
    {action.error && <Notice error>{action.error}</Notice>}
    {confirm && <Notice>确定移除此分类？卡片保留并由工作台重新归类。</Notice>}
    <div className="flex justify-end gap-2">
      {selected && <Button variant="ghost" disabled={action.busy} onClick={() => {
        if (!confirm) { setConfirm(true); return; }
        void action.run(async () => { await apiPost("/api/categories/upsert", { action: "delete", id: selected }); toast("分类已删除"); await done(); });
      }}>{confirm ? "确认删除分类" : "删除分类"}</Button>}
      <Button type="submit" disabled={action.busy || !name.trim()}>{action.busy ? "保存中…" : selected ? "保存分类" : "添加分类"}</Button>
    </div>
  </form>;
}

export function ScheduleForm({ source, categories, googleAllowed, timeZone, done }: {
  source?: Source; categories: Category[]; googleAllowed: boolean; timeZone?: string; done: () => Promise<void>;
}) {
  const action = useAction();
  const toast = useToast();
  const [kind, setKind] = useState(source?.kind || "event");
  const [name, setName] = useState(source?.summary || "");
  const startRaw = source?.raw_start || source?.sort_ts || source?.due_date || source?.date || "";
  const endRaw = source?.raw_end || source?.end_at || "";
  const initialStart = scheduleDateTime(startRaw, timeZone);
  const initialEnd = scheduleDateTime(endRaw, timeZone);
  const [allDay, setAllDay] = useState(!!source && startRaw.length === 10 && kind === "event");
  const [start, setStart] = useState(initialStart);
  const [end, setEnd] = useState(initialEnd);
  const [location, setLocation] = useState(source?.location || "");
  const [notes, setNotes] = useState(source?.description || source?.notes || "");
  const [category, setCategory] = useState(source?.category || "");
  const [google, setGoogle] = useState(!!source && !source.local);
  const [key] = useState(() => "LS-" + crypto.randomUUID());
  const [confirm, setConfirm] = useState(false);
  const ids = { kind, item_id: source?.id, container_id: kind === "event" ? source?.cal_id : source?.list_id, local: source?.local === true };
  const submit = () => action.run(async () => {
    const startValue = !allDay && start === initialStart ? startRaw : (allDay ? start.slice(0, 10) : start);
    const endValue = !allDay && end === initialEnd ? endRaw : (allDay ? end.slice(0, 10) : end);
    const values = { kind, name: name.trim(), category, location, start_at: startValue, end_at: kind === "event" ? endValue : "",
      deadline_at: start.slice(0, 10), background: notes };
    if (!google) await apiPost("/api/local-schedules/upsert", { ...values, action: source ? "update" : "create", id: source?.id || key,
      bound_project_id: source?.bound_project_id || undefined, ...(source && { notes }) });
    else if (source) await apiPost("/api/source/update", { ...ids, title: name.trim(), category, notes,
      ...(kind === "task" ? { due_at: startValue } : { start_at: startValue, end_at: endValue, location }) });
    else {
      const result = await apiPost<{ google?: boolean; warning?: string; error?: string }>("/api/schedules/create", { ...values, client_key: key });
      if (!result.google) throw new Error(result.warning || result.error || "日程已保存到本机，Google 写入状态请在日程列表核对。");
    }
    toast(source ? "日程已更新" : "日程已创建");
    await done();
  });
  return <form className="grid gap-3" onSubmit={event => { event.preventDefault(); void submit(); }}>
    <Field label="事项名称"><Input autoFocus required value={name} placeholder="输入日程或待办名称" onChange={event => setName(event.target.value)} /></Field>
    <div className="grid gap-2 sm:grid-cols-2">
      <Field label="类型"><Select value={kind} disabled={!!source} onChange={event => { setKind(event.target.value as "event" | "task"); setStart(""); setEnd(""); }}>
        <option value="event">活动</option><option value="task">待办</option>
      </Select></Field>
      <Field label="分类"><Select value={category} onChange={event => setCategory(event.target.value)}>
        <option value="">默认分类</option>{categories.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}
      </Select></Field>
      {googleAllowed && !source && <Field label="保存位置"><Select value={google ? "google" : "local"} onChange={event => setGoogle(event.target.value === "google")}>
        <option value="local">本地日程</option><option value="google">Google 日程</option>
      </Select></Field>}
      {kind === "event" && <Field label="日期类型"><Select value={allDay ? "all" : "timed"} onChange={event => { setAllDay(event.target.value === "all"); setStart(""); setEnd(""); }}>
        <option value="timed">指定时间</option><option value="all">全天</option>
      </Select></Field>}
      <DateTimeField label={kind === "task" ? "截止日期" : "开始时间"} value={start} dateOnly={kind === "event" && allDay} optionalTime={kind === "task"} timeZone={timeZone} onChange={setStart} />
      {kind === "event" && <>
        <DateTimeField label="结束时间" value={end} dateOnly={allDay} timeZone={timeZone} onChange={setEnd} />
        <Field label="地点"><Input value={location} placeholder="可选" onChange={event => setLocation(event.target.value)} /></Field>
      </>}
    </div>
    <Field label="备注"><Textarea rows={3} value={notes} onChange={event => setNotes(event.target.value)} /></Field>
    {action.error && <Notice error>{action.error}</Notice>}
    {confirm && <Notice>{google ? "确认从 Google 删除此事项？" : "确认从本机删除此事项？"}</Notice>}
    <div className="flex flex-wrap justify-end gap-2">
      {source && <Button variant="ghost" disabled={action.busy} onClick={() => {
        if (!confirm) { setConfirm(true); return; }
        void action.run(async () => { await apiPost("/api/source/delete", { ...ids, bound_project_id: source.bound_project_id || "" }); toast("日程已删除"); await done(); });
      }}>{confirm ? "确认删除" : "删除"}</Button>}
      {source?.kind === "task" && source.status !== "done" && <Button variant="secondary" disabled={action.busy} onClick={() => void action.run(async () => {
        await apiPost("/api/tasks/complete", { list_id: source.local ? "local" : source.list_id, task_id: source.id, local: source.local === true });
        toast("待办已完成");
        await done();
      })}>标记完成</Button>}
      <Button type="submit" disabled={action.busy || !name.trim() || (kind === "event" && !start)}>{action.busy ? "保存中…" : source ? "保存日程" : "创建日程"}</Button>
    </div>
  </form>;
}
