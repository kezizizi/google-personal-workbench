import { useState } from "react";
import { apiPost } from "@/lib/api";
import { cardStates, type Category, type Source } from "@/lib/model";
import { Button, Input, Select, Textarea } from "./ui/controls";
import { Field, Notice, useAction } from "./shared";

export function NewCardForm({ categories, initial, done }: { categories: Category[]; initial?: string; done: (id: string) => Promise<void> }) {
  const action = useAction();
  const [name, setName] = useState("");
  const [category, setCategory] = useState(initial || categories[0]?.id || "");
  const [status, setStatus] = useState("pending");
  const [goal, setGoal] = useState("");
  const [owners, setOwners] = useState("");
  const [key] = useState(() => "TASK-" + crypto.randomUUID());
  return <form className="grid gap-3" onSubmit={event => {
    event.preventDefault();
    void action.run(async () => {
      const people = owners.split(/[、，]/).map(person => person.trim()).filter(Boolean);
      const result = await apiPost<{ id: string }>("/api/projects/upsert", {
        action: "create", id: key, name: name.trim(), category, status, goal: goal.trim(),
        ...(people.length > 0 && { owners: people }),
      });
      await done(result.id);
    });
  }}>
    <Field label="行动卡标题"><Input autoFocus required value={name} onChange={event => setName(event.target.value)} /></Field>
    <div className="grid gap-2 sm:grid-cols-2">
      <Field label="分类"><Select value={category} onChange={event => setCategory(event.target.value)}>
        {!categories.length && <option value="">默认分类</option>}{categories.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </Select></Field>
      <Field label="状态"><Select value={status} onChange={event => setStatus(event.target.value)}>
        {Object.entries(cardStates).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </Select></Field>
    </div>
    <Field label="负责人"><Input value={owners} placeholder="多人用顿号分隔" onChange={event => setOwners(event.target.value)} /></Field>
    <Field label="目标"><Textarea rows={3} value={goal} onChange={event => setGoal(event.target.value)} /></Field>
    {action.error && <Notice error>{action.error}</Notice>}
    <Button type="submit" className="justify-self-end" disabled={action.busy || !name.trim()}>新建行动卡</Button>
  </form>;
}
export function CategoryForm({ categories, done }: { categories: Category[]; done: () => Promise<void> }) {
  const action = useAction();
  const [name, setName] = useState("");
  const [selected, setSelected] = useState("");
  const [confirm, setConfirm] = useState(false);
  return <form className="grid gap-3" onSubmit={event => {
    event.preventDefault();
    void action.run(async () => {
      await apiPost("/api/categories/upsert", { action: selected ? "rename" : "create", id: selected || undefined, name: name.trim() });
      await done();
    });
  }}>
    <Field label="分类"><Select value={selected} onChange={event => { setSelected(event.target.value); setConfirm(false); setName(categories.find(item => item.id === event.target.value)?.name || ""); }}>
      <option value="">添加分类</option>{categories.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}
    </Select></Field>
    <Field label="分类名称"><Input autoFocus required value={name} onChange={event => setName(event.target.value)} /></Field>
    {action.error && <Notice error>{action.error}</Notice>}
    {confirm && <Notice>确定移除此分类？卡片保留并由工作台重新归类。</Notice>}
    <div className="flex justify-end gap-2">
      {selected && <Button variant="ghost" disabled={action.busy} onClick={() => {
        if (!confirm) { setConfirm(true); return; }
        void action.run(async () => { await apiPost("/api/categories/upsert", { action: "delete", id: selected }); await done(); });
      }}>{confirm ? "确认删除分类" : "删除分类"}</Button>}
      <Button type="submit" disabled={action.busy || !name.trim()}>{selected ? "保存分类" : "添加分类"}</Button>
    </div>
  </form>;
}
export function ScheduleForm({ source, categories, googleAllowed, done }: { source?: Source; categories: Category[]; googleAllowed: boolean; done: () => Promise<void> }) {
  const action = useAction();
  const [kind, setKind] = useState(source?.kind || "event");
  const [name, setName] = useState(source?.summary || "");
  const startRaw = source?.raw_start || source?.sort_ts || source?.due_date || source?.date || "";
  const endRaw = source?.raw_end || source?.end_at || "";
  const [allDay, setAllDay] = useState(!!source && startRaw.length === 10 && kind === "event");
  const [start, setStart] = useState(startRaw.slice(0, 16));
  const [end, setEnd] = useState(endRaw.slice(0, 16));
  const [location, setLocation] = useState(source?.location || "");
  const [notes, setNotes] = useState(source?.description || source?.notes || "");
  const [category, setCategory] = useState(source?.category || "");
  const [google, setGoogle] = useState(!!source && !source.local);
  const [key] = useState(() => "LS-" + crypto.randomUUID());
  const [confirm, setConfirm] = useState(false);
  const ids = { kind, item_id: source?.id, container_id: kind === "event" ? source?.cal_id : source?.list_id, local: source?.local === true };
  const submit = () => action.run(async () => {
    const startValue = kind === "task" || allDay ? start.slice(0, 10) : start.slice(0, 16);
    const endValue = allDay ? end.slice(0, 10) : end.slice(0, 16);
    const values = { kind, name: name.trim(), category, location, start_at: startValue, end_at: kind === "event" ? endValue : "",
      deadline_at: startValue.slice(0, 10), background: notes };
    if (!google) await apiPost("/api/local-schedules/upsert", { ...values, action: source ? "update" : "create", id: source?.id || key,
      bound_project_id: source?.bound_project_id || undefined, ...(source && { notes }) });
    else if (source) await apiPost("/api/source/update", { ...ids, title: name.trim(), category, notes,
      ...(kind === "task" ? { due_at: startValue } : { start_at: startValue, end_at: endValue, location }) });
    else {
      const result = await apiPost<{ google?: boolean; warning?: string; error?: string }>("/api/schedules/create", { ...values, client_key: key });
      if (!result.google) throw new Error(result.warning || result.error || "日程已保存到本机，Google 写入状态请在日程列表核对。");
    }
    await done();
  });
  return <form className="grid gap-3" onSubmit={event => { event.preventDefault(); void submit(); }}>
    <Field label="事项名称"><Input autoFocus required value={name} onChange={event => setName(event.target.value)} /></Field>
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
      <Field label={kind === "task" ? "截止日期" : "开始时间"}><Input type={kind === "task" || allDay ? "date" : "datetime-local"}
        value={kind === "task" || allDay ? start.slice(0, 10) : start} required={kind === "event"} onChange={event => setStart(event.target.value)} /></Field>
      {kind === "event" && <>
        <Field label="结束时间"><Input type={allDay ? "date" : "datetime-local"} value={allDay ? end.slice(0, 10) : end} onChange={event => setEnd(event.target.value)} /></Field>
        <Field label="地点"><Input value={location} onChange={event => setLocation(event.target.value)} /></Field>
      </>}
    </div>
    <Field label="备注"><Textarea rows={3} value={notes} onChange={event => setNotes(event.target.value)} /></Field>
    {action.error && <Notice error>{action.error}</Notice>}
    {confirm && <Notice>{google ? "确认从 Google 删除此事项？" : "确认从本机删除此事项？"}</Notice>}
    <div className="flex flex-wrap justify-end gap-2">
      {source && <Button variant="ghost" disabled={action.busy} onClick={() => {
        if (!confirm) { setConfirm(true); return; }
        void action.run(async () => { await apiPost("/api/source/delete", { ...ids, bound_project_id: source.bound_project_id || "" }); await done(); });
      }}>{confirm ? "确认删除" : "删除"}</Button>}
      {source?.kind === "task" && source.status !== "done" && <Button variant="secondary" disabled={action.busy} onClick={() => void action.run(async () => {
        await apiPost("/api/tasks/complete", { list_id: source.local ? "local" : source.list_id, task_id: source.id, local: source.local === true });
        await done();
      })}>标记完成</Button>}
      <Button type="submit" disabled={action.busy || !name.trim()}>{source ? "保存日程" : "创建日程"}</Button>
    </div>
  </form>;
}
