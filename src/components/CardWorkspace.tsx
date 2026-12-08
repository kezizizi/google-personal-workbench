import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { Activity, AlertTriangle, Check, FileText, FolderKanban, FolderOpen, History, Paperclip, Pin, Plus, Target, TrendingUp, Type, X } from "lucide-react";
import { apiGet, apiPost } from "@/lib/api";
import { cardStates, dateOf, dateRangeLabel, lines, scheduleDateTime, type Graph, type Overview, type Project, type Session, type Wave } from "@/lib/model";
import { ActionGraph } from "./ActionGraph";
import { Dispatch, WavePanel } from "./Dispatch";
import { DispatchHistory } from "./DispatchHistory";
import { updateDispatchDraft, useDispatchDraft } from "@/lib/dispatchDrafts";
import { Badge, Button, Checkbox, Input, Select, Separator, Switch, Textarea } from "./ui/controls";
import { Dialog, Tabs } from "./ui/overlays";
import { useToast } from "./ui/toast";
import { Field, Notice, Status, useAction } from "./shared";
import { DateTimeField } from "./BoardForms";

const SessionTerminal = lazy(() => import("./SessionTerminal"));

function uploadData(file: File) {
  if (file.size > 8 * 1024 * 1024) return Promise.reject(new Error("附件须在 8 MiB 以内。"));
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(new Error("无法读取附件。"));
    reader.readAsDataURL(file);
  });
}
type Candidate = {
  filename: string; local_path: string; chat: string; sender: string; time: string;
  size_bytes: number | null; bound_cards: string[]; exists: boolean;
};
type Draft = {
  name: string; category: string; status: string; background: string; goal: string; completed: string;
  blockers: string; workspace_dir: string; deadline_at: string; due_at: string; start_at: string; end_at: string; location: string;
};
function draftFrom(card: Project): Draft {
  return { name: card.name, category: card.category, status: card.status, background: card.background || "", goal: card.goal || "",
    completed: (card.completed || []).join("\n"), blockers: (card.blockers || []).join("\n"),
    workspace_dir: card.workspace_dir || "", deadline_at: card.deadline_at || "",
    due_at: card.linked_source?.due_at || "", start_at: card.linked_source?.due_at || "",
    end_at: card.linked_source?.end_at || "", location: card.linked_source?.location || "" };
}
const summary = [
  ["background", "背景", FileText],
  ["goal", "目标", Target],
  ["completed", "进展", TrendingUp],
  ["blockers", "卡点", AlertTriangle],
] as const;
const emptyGraph: Graph = { version: 1, nodes: [], edges: [] };

interface CardWorkspaceProps {
  card: Project; overview: Overview; sessions: Session[]; waves: Wave[]; terminal?: Session;
  selectedAssistantKeys?: string[];
  openDesk: (id: string, sessionId?: string) => void;
  openTerminal: (session: Session | undefined) => void; dispatchFirst?: boolean; pinned: boolean; pinDisabled: boolean;
  onPin: (checked: boolean) => void; refresh: () => Promise<void>; refreshDispatch: () => Promise<void>; close: () => void;
}
export function CardWorkspace({ card, overview, sessions, waves, terminal, selectedAssistantKeys, openDesk, openTerminal, dispatchFirst, pinned, pinDisabled,
  onPin, refresh, refreshDispatch, close }: CardWorkspaceProps) {
  const [workspaceNotice, setWorkspaceNotice] = useState("");
  const [workspaceError, setWorkspaceError] = useState("");
  const toast = useToast();
  const action = useAction<"save" | "complete" | "reopen" | "delete" | "workspace" | "conflict">();
  const [draft, setDraft] = useState(() => draftFrom(card));
  const [edited, setEdited] = useState<Partial<Draft>>({});
  const dispatchDraft = useDispatchDraft(card.id);
  const { selected, controller, promptScope, objective, prompt, manualSkills } = dispatchDraft;
  const hasDispatchDraft = controller || promptScope || objective.trim() || prompt.trim() || manualSkills.length > 0;
  const [view, setView] = useState(dispatchFirst || hasDispatchDraft ? "workspace" : "graph");
  const selectedAssistants = overview.agent_catalog.filter(agent => agent.settings_key && selectedAssistantKeys?.includes(agent.settings_key));
  const [graph, setGraph] = useState<Graph>(card.action_graph || emptyGraph);
  const [saving, setSaving] = useState(false);
  const [graphError, setGraphError] = useState("");
  const [progress, setProgress] = useState("");
  const [progressOpen, setProgressOpen] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [candidates, setCandidates] = useState<Candidate[] | null>(null);
  const [pickerQuery, setPickerQuery] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [attachmentsOpen, setAttachmentsOpen] = useState(false);
  const [localPath, setLocalPath] = useState("");
  const [deleteConfirm, setDeleteConfirm] = useState(false);
  const [saveNotice, setSaveNotice] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const graphQueue = useRef(Promise.resolve());
  const graphFailed = useRef(false);
  const graphRef = useRef(graph);
  const graphRevision = useRef(0);
  const values = { ...draft, ...edited };
  const source = card.linked_source;
  const google = overview.google_capabilities;
  const deleteRemote = !!source && !source.local && !!google?.enabled && !!google.available &&
    (source.kind === "task" ? google.tasks : source.kind === "event" && google.calendar);
  const set = (key: keyof Draft, value: string) => setEdited(current => ({ ...current, [key]: value }));
  const currentSession = terminal && (sessions.find(item => item.session_id === terminal.session_id) || terminal);
  const reloadDispatch = async () => { await Promise.all([refresh(), refreshDispatch()]); };

  useEffect(() => { setDraft(draftFrom(card)); }, [card]);
  useEffect(() => {
    if (saving) return;
    graphRef.current = card.action_graph || emptyGraph;
    setGraph(graphRef.current);
  }, [card.action_graph, saving]);
  useEffect(() => {
    if (dispatchFirst) setView("workspace");
  }, [dispatchFirst]);
  useEffect(() => { if (currentSession) setView("workspace"); }, [currentSession?.session_id]);

  function saveGraph(change: (graph: Graph) => Graph) {
    const next = change(graphRef.current);
    graphRef.current = next;
    setGraph(next);
    setSaving(true);
    setGraphError("");
    const revision = ++graphRevision.current;
    graphQueue.current = graphQueue.current.then(async () => {
      try {
        await apiPost("/api/projects/upsert", { action: "update", id: card.id, action_graph: next });
        graphFailed.current = false;
        if (revision === graphRevision.current) setGraphError("");
      } catch (error) {
        graphFailed.current = true;
        setGraphError(error instanceof Error ? error.message : String(error));
      } finally {
        if (revision === graphRevision.current) {
          await refresh();
          if (revision === graphRevision.current) setSaving(false);
        }
      }
    });
  }
  async function save(changes: Partial<Draft> = {}) {
    await graphQueue.current;
    const delta = { ...edited, ...changes };
    if (!Object.keys(delta).length) return;
    if (delta.name !== undefined && !delta.name.trim()) throw new Error("请输入行动卡标题。");
    const { completed, blockers, ...fields } = delta;
    await apiPost("/api/projects/upsert", { action: "update", id: card.id, ...fields,
      ...(completed !== undefined && { completed: lines(completed) }),
      ...(blockers !== undefined && { blockers: lines(blockers) }),
    });
    await refresh();
    setEdited(current => Object.fromEntries(Object.entries(current).filter(([key, value]) => delta[key as keyof Draft] !== value)));
    setSaveNotice("已保存");
  }
  async function beforeDispatch() {
    await graphQueue.current;
    if (graphFailed.current) throw new Error("步骤保存失败，请先修正步骤再派单。");
    await save();
  }
  async function link(files: { local_path: string; filename?: string }[]) {
    if (!files.length) return;
    await apiPost("/api/attachments/link-local", { project_id: card.id, files });
    setLocalPath("");
    await refresh();
  }

  const visibleCandidates = (candidates || []).filter(row => {
    const needle = pickerQuery.trim().toLowerCase();
    return !needle || `${row.filename} ${row.chat} ${row.sender}`.toLowerCase().includes(needle);
  });

  const sourceFields: Record<string, string> = {
    title: "标题", summary: "标题", background: "背景", goal: "目标", progress: "进展",
    blockers: "卡点", due: "计划日期", start: "开始时间", end: "结束时间", location: "地点", status: "完成状态",
  };
  const sourceValue = (value: string | string[], field: string) => {
    if (field === "status" && typeof value === "string") {
      return ({ needsAction: "未完成", completed: "已完成", ...cardStates })[value] || "未知状态";
    }
    return (Array.isArray(value) ? value.join(" / ") : value) || "空";
  };
  const conflicts = Object.entries(card.linked_source?.write_conflicts || {});

  return <article className="paper-panel grid gap-5 sm:p-8" aria-label="行动卡编排">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <h1 className="break-words text-2xl font-semibold tracking-tight sm:text-3xl">{card.name}</h1>
        <Status value={card.status} />
        {dateOf(card) && <Badge>{dateRangeLabel(dateOf(card), card.linked_source?.end_at, overview.time_zone)}{card.linked_source?.location && ` · ${card.linked_source.location}`}</Badge>}
        {pinned && <Badge tone="sage"><Pin className="size-3" />置顶聚焦</Badge>}
      </div>
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <form className="flex min-w-0 items-center gap-2" onSubmit={event => {
          event.preventDefault();
          void action.run(async () => {
            await graphQueue.current;
            await apiPost("/api/projects/upsert", { action: "update", id: card.id, add_progress: progress.trim() });
            setProgress("");
            await refresh();
            setSaveNotice("进展已记录");
          });
        }}>
          <Input aria-label="记录进展" placeholder="输入进展，按回车保存" value={progress} onChange={event => setProgress(event.target.value)} />
          <Button type="submit" variant="secondary" disabled={action.busy || !progress.trim()}>记录</Button>
        </form>
        <Button size="icon" variant="ghost" aria-label="返回聚焦流" onClick={close}><X className="size-5" /></Button>
      </div>
    </header>
    <div className="grid gap-3 sm:grid-cols-3">
      <Field label="标题" icon={<Type className="size-3.5 text-primary/80" />}><Input value={values.name} onChange={event => set("name", event.target.value)} /></Field>
      <Field label="状态" icon={<Activity className="size-3.5 text-primary/80" />}><Select value={values.status} onChange={event => set("status", event.target.value)}>
        {!(values.status in cardStates) && <option value={values.status}>{values.status}</option>}
        {Object.entries(cardStates).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </Select></Field>
      <Field label="分类" icon={<FolderKanban className="size-3.5 text-primary/80" />}><Select value={values.category} onChange={event => set("category", event.target.value)}>
        {!overview.categories.some(category => category.id === values.category) && <option value={values.category}>{values.category || "默认分类"}</option>}
        {overview.categories.map(category => <option key={category.id} value={category.id}>{category.name}</option>)}
      </Select></Field>
    </div>
    <div className="grid gap-3 sm:grid-cols-3">
      {source?.kind !== "task" || !source.local
        ? <DateTimeField label="行动卡截止日期" value={values.deadline_at} dateOnly onChange={value => set("deadline_at", value)} />
        : null}
      {source?.kind === "task" && <DateTimeField label={source.local ? "待办日期" : "Google 计划日期"}
        value={values.due_at} dateOnly onChange={value => set("due_at", value)} />}
      {source?.kind === "event" && <>
        <DateTimeField label="活动开始" value={scheduleDateTime(values.start_at, overview.time_zone)}
          dateOnly={source.due_at?.length === 10} onChange={value => value && set("start_at", value)} />
        <DateTimeField label="活动结束" value={scheduleDateTime(values.end_at, overview.time_zone)}
          dateOnly={source.due_at?.length === 10} onChange={value => value && set("end_at", value)} />
        <Field label="活动地点"><Input value={values.location} onChange={event => set("location", event.target.value)} /></Field>
      </>}
    </div>
    <div className="grid gap-3.5 sm:grid-cols-2">{summary.map(([key, label, Icon]) => <Field key={key} label={label} icon={<Icon className="size-3.5 text-primary/80" />}>
      <Textarea className="min-h-[152px] text-[15px]" rows={5} value={values[key]} onChange={event => set(key, event.target.value)} />
    </Field>)}</div>
    <Tabs value={view} onChange={setView} items={[{ value: "graph", label: "行动图" }, { value: "workspace", label: "工作区" }]}>
      {view === "graph" ? <div className="grid gap-3">
        <ActionGraph graph={graph} agents={selectedAssistants} selected={selected}
          select={selected => updateDispatchDraft(card.id, { selected })} save={saveGraph} saving={saving} dispatch={() => setView("workspace")} />
        {graphError && <Notice error>{graphError}</Notice>}
      </div> : <div className="grid gap-3">
    <div className="grid gap-2 rounded-node border border-[var(--border-hairline)] bg-secondary/70 p-3.5">
      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-[220px] flex-1">
          <Field label="执行目录" icon={<FolderOpen className="size-3.5 text-primary/80" />}>
            <Input value={values.workspace_dir} placeholder="选择或输入本机绝对目录路径（派单给本机助手时必填）"
              onChange={event => { set("workspace_dir", event.target.value); setWorkspaceNotice(""); setWorkspaceError(""); }} />
          </Field>
        </div>
        <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => void action.run(async () => {
          setWorkspaceNotice("");
          setWorkspaceError("");
          const result = await apiPost<{ ok?: boolean; path?: string; error?: string }>("/api/system/pick-folder");
          if (!result.path) {
            if (result.error) {
              setWorkspaceError(result.error);
              toast(result.error, "error");
            } else {
              setWorkspaceNotice("未选择目录");
            }
            return;
          }
          set("workspace_dir", result.path);
          await apiPost("/api/projects/upsert", { action: "update", id: card.id, workspace_dir: result.path });
          await refresh();
          setWorkspaceNotice(`已绑定工作区：${result.path}`);
          toast("工作区路径已保存");
        }, "workspace")}><FolderOpen className="size-4" />{action.operation === "workspace" ? "选择中…" : "选择工作区"}</Button>
        <Button size="sm" variant="secondary" disabled={action.busy || !values.workspace_dir.trim()} onClick={() => void action.run(async () => {
          setWorkspaceNotice("");
          setWorkspaceError("");
          await apiPost("/api/system/open-path", { path: values.workspace_dir.trim() });
          toast("已打开工作区目录", "info");
        }, "workspace")}>打开工作区</Button>
      </div>
      {workspaceError && <Notice error>{workspaceError}</Notice>}
      {workspaceNotice && <p className="text-xs text-accent-foreground">{workspaceNotice}</p>}
    </div>
    <Dispatch card={{ ...card, workspace_dir: values.workspace_dir }} graph={graph} selected={selected} agents={selectedAssistants}
      initialAdapters={overview.dispatch_adapters} modelConfigured={overview.model_configured} localSkills={overview.skills}
      beforeDispatch={beforeDispatch} openTerminal={session => openDesk(card.id, session.session_id)} reload={reloadDispatch} />
    <Button size="sm" variant="secondary" className="justify-self-start" onClick={() => openDesk(card.id)}>打开派单工作台</Button>
    <DispatchHistory projectId={card.id} />
    {currentSession && <><div className="flex justify-end"><Button variant="ghost" size="sm" onClick={() => openTerminal(undefined)}>收起终端</Button></div>
      <Suspense fallback={<Notice>正在载入终端…</Notice>}><SessionTerminal key={currentSession.session_id} session={currentSession} projectId={card.id} reload={reloadDispatch} /></Suspense></>}
    <WavePanel card={card} agents={selectedAssistants} waves={waves.filter(wave => wave.project_id === card.id)} sessions={sessions}
      setTerminal={openTerminal} reload={reloadDispatch} beforeDispatch={beforeDispatch} selected={selected} />
      </div>}
    </Tabs>
    <Separator />
    <div className="flex flex-wrap items-center gap-2">
      <Button variant="secondary" size="sm" aria-expanded={progressOpen} onClick={() => setProgressOpen(!progressOpen)}>
        <History className="size-4" />进展记录 {card.completed?.length || 0} 条
      </Button>
      <Button variant="secondary" size="sm" aria-expanded={attachmentsOpen} onClick={() => setAttachmentsOpen(!attachmentsOpen)}>
        <Paperclip className="size-4" />参考原件 {Math.max(card.attachments?.length || 0, card.attachment_bindings?.length || 0)} 份
      </Button>
      <Switch checked={pinned} disabled={!pinned && pinDisabled} onCheckedChange={onPin} label="置顶焦点" />
      {!pinned && pinDisabled && <span className="text-xs text-muted-foreground">最多置顶 3 张</span>}
    </div>
    {progressOpen && <div className="grid gap-2 rounded-node border border-[var(--border-hairline)] bg-secondary/80 p-4 text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold text-foreground">历史进展记录</span>
        <span className="text-xs text-muted-foreground">共 {card.completed?.length || 0} 条</span>
      </div>
      {!card.completed?.length ? <p className="text-xs text-slate">暂无进展记录，可在右上角输入框快速追加。</p> :
        <ol className="grid gap-2">
          {card.completed.map((entry, idx) => <li key={idx} className="flex items-start gap-2.5 rounded-input border border-[var(--border-hairline)] bg-card px-3 py-2 text-sm leading-relaxed shadow-paper">
            <span className="mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-pill bg-accent text-[11px] font-semibold tabular-nums text-accent-foreground">{idx + 1}</span>
            <span className="min-w-0 flex-1 break-words text-foreground">{entry}</span>
          </li>)}
        </ol>}
    </div>}
    {attachmentsOpen && <div className="grid gap-3 rounded-node bg-secondary p-4">
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => fileInput.current?.click()}><Plus className="size-4" />上传附件</Button>
        <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => void action.run(async () => {
          const result = await apiPost<{ files?: { local_path: string; filename?: string }[] }>("/api/system/pick-files");
          await link(result.files || []);
        })}>选择本地原件</Button>
        <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => void action.run(async () => {
          setPicked(new Set());
          setPickerQuery("");
          setPickerOpen(true);
          if (!candidates) setCandidates((await apiGet<{ candidates: Candidate[] }>("/api/attachments/candidates")).candidates);
        })}>从微信原件中选择</Button>
        <Input ref={fileInput} type="file" className="hidden" aria-label="选择上传附件" onChange={event => {
          const file = event.target.files?.[0];
          event.target.value = "";
          if (file) void action.run(async () => {
            await apiPost("/api/attachments/upload", { project_id: card.id, filename: file.name, content_base64: await uploadData(file) });
            await refresh();
          });
        }} />
      </div>
      <div className="flex flex-wrap gap-2">
        <Input className="flex-1 basis-48" placeholder="输入原件的本地路径" aria-label="本地附件路径" value={localPath} onChange={event => setLocalPath(event.target.value)} />
        <Button size="sm" variant="secondary" disabled={action.busy || !localPath.trim()} onClick={() => void action.run(() => link([{ local_path: localPath.trim() }]))}>绑定本地文件</Button>
      </div>
      {card.attachments?.map(path => <Button key={path} size="sm" variant="ghost" className="h-auto justify-start whitespace-normal break-all text-left" onClick={() => void action.run(async () => {
        await apiPost("/api/system/open-path", { path });
      })}>{path}</Button>)}
      {!!card.attachment_bindings?.length && <ul className="grid gap-1 text-sm">
        {card.attachment_bindings.map(file => <li key={file.file_id}>
          <a className="font-medium text-primary underline" target="_blank" rel="noreferrer"
            href={`https://drive.google.com/open?id=${encodeURIComponent(file.file_id)}`}>{file.name}</a>
        </li>)}
      </ul>}
    </div>}
    {(card.linked_source?.source_deleted || card.linked_source?.calendar_event_deleted) && <Notice>Google 来源已删除，行动卡已保留。</Notice>}
    {card.linked_source?.write_error && <Notice error>Google 写入失败 · {card.linked_source.write_error}</Notice>}
    {!!Object.keys(card.linked_source?.pending_fields || {}).length && !conflicts.length && !card.linked_source?.write_error &&
      <Notice>改动已保存到工作台，等待 Google 确认。</Notice>}
    {conflicts.map(([field, conflict]) => <section className="grid gap-2 rounded-node border p-3 text-sm" key={field}>
      <strong>{conflict.reason === "shared_notes" ? "共享活动的参与者可能看到这段内容" : `${sourceFields[field] || field}存在同步冲突`}</strong>
      <div>工作台 · {sourceValue(conflict.workbench, field)}</div>
      <div>Google · {sourceValue(conflict.google, field)}</div>
      <div className="flex flex-wrap gap-2">
        {(["google", "workbench"] as const).map(choice => <Button type="button" size="sm" variant="secondary"
          disabled={action.busy} key={choice} onClick={() => void action.run(async () => {
            await apiPost("/api/source/conflict", { id: card.id, field, conflict, choice });
            await refresh();
          }, "conflict")}>{action.operation === "conflict" ? "正在处理…" : choice === "google" ? "保留 Google" : conflict.reason === "shared_notes" ? "确认写入共享活动" : "保留工作台"}</Button>)}
      </div>
    </section>)}
    {Object.entries(card.drive_conflicts || {}).map(([field, conflict]) => <section className="grid gap-2 rounded-node border p-3 text-sm" key={field}>
      <strong>Drive 同步冲突 · {sourceFields[field] || field}</strong>
      <pre className="max-h-40 overflow-auto whitespace-pre-wrap">{JSON.stringify({
        工作台: field === "status" && typeof conflict.workbench === "string" ? sourceValue(conflict.workbench, field) : conflict.workbench,
        Drive: field === "status" && typeof conflict.google === "string" ? sourceValue(conflict.google, field) : conflict.google,
      }, null, 2)}</pre>
      <div className="flex flex-wrap gap-2">
        {(["google", "workbench"] as const).map(choice => <Button type="button" size="sm" variant="secondary"
          disabled={action.busy} key={choice} onClick={() => void action.run(async () => {
            await apiPost("/api/source/conflict", { id: card.id, field, conflict, choice, channel: "drive" });
            await refresh();
          }, "conflict")}>{action.operation === "conflict" ? "正在处理…" : choice === "google" ? "保留 Drive" : "保留工作台"}</Button>)}
      </div>
    </section>)}
    {(action.error || saveNotice) && <Notice error={!!action.error}>{action.error || saveNotice}</Notice>}
    <footer className="flex flex-wrap items-center justify-end gap-2">
      {card.linked_source && <Button variant="ghost" disabled={action.busy} onClick={() => void action.run(async () => {
        await apiPost("/api/projects/upsert", { action: "unlink_source", id: card.id });
        await refresh();
        close();
      })}>取消上板</Button>}
      <Button variant="ghost" disabled={action.busy} onClick={() => setDeleteConfirm(true)}>删除行动卡</Button>
      <Button variant="secondary" disabled={action.busy || !Object.keys(edited).length} onClick={() => void action.run(() => save(), "save")}>
        {action.operation === "save" ? "保存中…" : "保存修改"}
      </Button>
      <Button disabled={action.busy} onClick={() => void action.run(() => save({ status: card.status === "done" ? "in_progress" : "done" }), card.status === "done" ? "reopen" : "complete")}>
        <Check className="size-4" />{action.operation === "complete" ? "标记完成中…" : action.operation === "reopen" ? "恢复中…" : card.status === "done" ? "恢复进行中" : "标记完成"}
      </Button>
    </footer>
    {deleteConfirm && <Dialog title="删除行动卡" onClose={() => setDeleteConfirm(false)}>
      <p className="mb-4 text-sm text-slate">确认删除「{card.name}」？{deleteRemote && "对应的 Google 日程或待办也会删除。"}</p>
      {action.error && <Notice error>{action.error}</Notice>}
      <div className="mt-3 flex justify-end gap-2"><Button variant="ghost" onClick={() => setDeleteConfirm(false)}>取消</Button>
        <Button disabled={action.busy} onClick={() => void action.run(async () => {
          await apiPost("/api/projects/upsert", { action: "delete", id: card.id, ...(deleteRemote && source ? {
            delete_google_source: true, google_source: [source.kind, source.item_id, source.container_id],
          } : { force_local_only: true }) });
          await refresh();
          close();
        }, "delete")}>{action.operation === "delete" ? "删除中…" : "确认删除"}</Button></div>
    </Dialog>}
    {pickerOpen && <Dialog title="从微信原件中选择" onClose={() => setPickerOpen(false)} wide>
      <p className="mb-3 text-xs text-slate">这些是微信采集时登记过的文件，仍留在微信自己的目录里，工作台只记住路径。勾选后加入本卡的「参考原件」。</p>
      <Input className="mb-3" placeholder="搜索文件名、会话或发送人" aria-label="搜索微信原件" value={pickerQuery} onChange={event => setPickerQuery(event.target.value)} />
      {!candidates ? <p className="text-sm text-slate">读取中…</p> : !visibleCandidates.length ? <p className="text-sm text-slate">没有登记过的原件。先在「消息来源」里跑一次微信采集。</p> :
        <div className="grid max-h-80 gap-1 overflow-auto">
          {visibleCandidates.map(row => <label key={row.local_path} className="flex items-start gap-3 rounded-input border border-[var(--border-hairline)] bg-card px-3 py-2">
            <span className="pt-0.5"><Checkbox checked={picked.has(row.local_path)} label={row.filename} onChange={next => setPicked(previous => {
              const copy = new Set(previous);
              if (next) copy.add(row.local_path); else copy.delete(row.local_path);
              return copy;
            })} /></span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm text-foreground" title={row.filename}>{row.filename}</span>
              <span className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                <span>{row.chat}{row.sender ? ` · ${row.sender}` : ""}{row.time ? ` · ${row.time}` : ""}</span>
                {row.size_bytes != null && <span className="tabular-nums">{Math.max(1, Math.round(row.size_bytes / 1024))} KB</span>}
                {!row.exists && <Badge tone="clay">文件已不在本机</Badge>}
                {!!row.bound_cards.length && <Badge tone="sage">已挂 {row.bound_cards.length} 张卡</Badge>}
              </span>
            </span>
          </label>)}
        </div>}
      {action.error && <Notice error>{action.error}</Notice>}
      <div className="mt-3 flex items-center justify-end gap-2">
        <span className="mr-auto text-xs text-muted-foreground">已选 {picked.size} 份</span>
        <Button variant="ghost" onClick={() => setPickerOpen(false)}>取消</Button>
        <Button disabled={action.busy || !picked.size} onClick={() => void action.run(async () => {
          await link(Array.from(picked).map(local_path => ({ local_path })));
          setPicked(new Set());
          setPickerOpen(false);
        })}>加入本卡</Button>
      </div>
    </Dialog>}
  </article>;
}
