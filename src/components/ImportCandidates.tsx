import { useEffect, useState } from "react";
import { apiGet, apiPost } from "@/lib/api";
import { scheduleDateTime, type Overview } from "@/lib/model";
import { DateTimeField } from "./BoardForms";
import { Badge, Button, Checkbox, Input, Select, Textarea } from "./ui/controls";
import { Notice, useAction } from "./shared";

type Candidate = {
  id: string; state: string; revision: number; summary: string; source: string; evidence: string;
  kind: string; mode: string; category: string; target_project_id: string; background: string;
  goal: string; start_at: string; end_at: string; due_at: string; location: string; container_id?: string;
  target_source_id?: string;
  source_day?: string;
  review_reason?: string;
  date_type?: "all" | "timed";
  date_from_message?: boolean;
  needs_due_confirmation?: boolean;
  applying?: boolean;
  applying_action?: string;
  legacy_review?: boolean;
  withdraw_pending?: boolean;
  matches?: Match[];
  result?: { id: string; kind: string; source_kind?: string; local?: boolean; sync_state?: string; existing?: string };
};
type ProgressSource = { key: string; id: string; summary: string; kind: string; date: string };
type Match = { id: string; summary: string; start_at: string; end_at: string; due_at: string; location: string };
type RemoteTarget = { id: string; name?: string; title?: string; writable?: boolean };
type RemoteTargets = { event?: RemoteTarget[]; task?: RemoteTarget[] };
type Outcome = { id: string; candidate?: Candidate; error?: string; matches?: Match[]; withdraw_pending?: boolean };
const typeNames: Record<string, string> = {
  event: "新建活动", task: "新建待办", unknown: "类型待确认", append: "追加进展", ongoing: "持续推进",
};
const resultNames: Record<string, string> = {
  event: "已接纳到日程", task: "已接纳到待办", append: "已追加进展", ongoing: "已创建持续推进卡",
};
const syncNames: Record<string, string> = {
  local: "已保存到本地", synced: "Google 已同步", remote_unknown: "Google 结果待核对",
  pending_remote: "Google 写入失败", target_required: "Google 目标待确认",
};
const candidateType = (row: Candidate) => row.mode === "append" ? "append" : row.mode === "ongoing" ? "ongoing" : row.kind;
const draftKey = (id: string) => `workbench-import-draft-${id}`;
function candidateDraft(row: Candidate): Partial<Candidate> {
  try {
    const saved = JSON.parse(localStorage.getItem(draftKey(row.id)) || "null");
    return row.state === "pending" && saved?.revision === row.revision ? saved.fields : {};
  } catch { return {}; }
}
const selectable = (row: Candidate) => row.state === "pending" && ["event", "task"].includes(candidateType(row)) &&
  !!row.summary && !!row.category && !row.applying && !row.matches?.length && !row.needs_due_confirmation &&
  (row.kind !== "event" || !!row.start_at && !!row.end_at);
const batchable = (row: Candidate) => selectable(row) && !row.review_reason && !Object.keys(candidateDraft(row)).length;

export function ImportCandidates({ overview, message, refresh, openCard, locateSource }: {
  overview?: Overview; message?: string; refresh: () => Promise<void>;
  openCard: (id: string) => void; locateSource: (id: string, kind?: string) => void;
}) {
  const [rows, setRows] = useState<Candidate[]>();
  const [tab, setTab] = useState("pending");
  const [selected, setSelected] = useState<string[]>([]);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [receipt, setReceipt] = useState(message || "");
  const action = useAction();
  const load = useAction();
  const [editing, setEditing] = useState("");
  const [withdraw, setWithdraw] = useState("");
  const [matches, setMatches] = useState<Record<string, string>>({});
  const [remoteTargets, setRemoteTargets] = useState<RemoteTargets>({});
  const [progressSources, setProgressSources] = useState<ProgressSource[]>([]);
  const [retryTargets, setRetryTargets] = useState<Record<string, string>>({});

  useEffect(() => {
    const controller = new AbortController();
    void load.run(async () => {
      const response = await apiGet<{ candidates: Candidate[]; remote_targets?: RemoteTargets; progress_sources?: ProgressSource[] }>("/api/wechat/candidates", controller.signal);
      const ordered = response.candidates.reverse();
      setRows(ordered.map(row => ({ ...row, ...candidateDraft(row) })));
      setRemoteTargets(response.remote_targets || {});
      setProgressSources(response.progress_sources || []);
      setEditing(ordered.find(row => Object.keys(candidateDraft(row)).length)?.id || "");
    });
    return () => controller.abort();
  }, []);

  async function run(command: string, ids: string[], edits?: object, revision?: number | Record<string, number>) {
    const needsConfirmation = (command === "append" || command === "reconcile_sync") && ids.some(id => {
      const row = rows?.find(candidate => candidate.id === id);
      return (!!row?.target_source_id?.startsWith('["event",') && !row.target_source_id.endsWith(',"local"]'));
    });
    if (needsConfirmation && !window.confirm("Google 活动的参与者可能看到进展。确认写入这条进展？")) return;
    await action.run(async () => {
      const { results } = await apiPost<{ results: Outcome[] }>("/api/wechat/candidates",
        { ids, action: command, edits: needsConfirmation ? { ...edits, confirm_notes: true } : edits, revision });
      const updates = new Map(results.map(result => [result.id, result]));
      for (const result of results) {
        if (result.candidate) localStorage.removeItem(draftKey(result.id));
      }
      setRows(current => current?.map(row => {
        const result = updates.get(row.id);
        return result?.candidate || (result?.matches ? { ...row, matches: result.matches, withdraw_pending: result.withdraw_pending } : row);
      }));
      setErrors(current => {
        const next = { ...current };
        for (const result of results) {
          if (result.error) next[result.id] = result.error;
          else delete next[result.id];
        }
        return next;
      });
      const successful = results.filter(result => result.candidate);
      setSelected(current => current.filter(id => !successful.some(result => result.id === id)));
      if (command === "withdraw" && successful.length) setWithdraw("");
      if (command === "edit" || command === "withdraw") return refresh();
      setReceipt(`成功 ${successful.length} 项${successful.length !== results.length ? `，待处理 ${results.length - successful.length} 项` : ""}`);
      await refresh();
    });
  }

  const categories = overview?.categories || [];
  const projects = overview?.projects.filter(project => !["done", "archived", "deprecated"].includes(project.status)) || [];
  const visible = (rows || []).filter(row => tab === "pending" ? row.state === "pending" : row.state !== "pending");
  const groups = tab === "pending" ? [
    { label: "新建日程或待办", rows: visible.filter(row => row.mode !== "append") },
    { label: "进展", rows: visible.filter(row => row.mode === "append") },
  ] : [{ label: "", rows: visible }];
  const picked = visible.filter(row => selected.includes(row.id) && batchable(row));

  return <div className="grid gap-4">
    <div className="flex flex-wrap items-center gap-2" aria-label="候选状态">
      <Button size="sm" variant={tab === "pending" ? "primary" : "ghost"} onClick={() => setTab("pending")}>待审</Button>
      <Button size="sm" variant={tab === "done" ? "primary" : "ghost"} onClick={() => setTab("done")}>已处理</Button>
      {!!picked.length && <Button size="sm" disabled={action.busy} onClick={() => void run("accept", picked.map(row => row.id), undefined,
        Object.fromEntries(picked.map(row => [row.id, row.revision])))}>接纳所选 {picked.length} 项</Button>}
    </div>
    {receipt && <div role="status"><Notice>{receipt}</Notice></div>}
    {(load.error || action.error) && <Notice error>{load.error || action.error}</Notice>}
    {!visible.length && <Notice>{!rows ? "正在读取候选卡…" : tab === "pending" ? "暂无待审候选卡。" : "暂无处理记录。"}</Notice>}
    {groups.filter(group => group.rows.length).map(group => <section key={group.label} className="grid gap-2">
      {group.label && <h3 className="text-sm font-semibold">{group.label}</h3>}
      {group.rows.map(row => {
        const type = candidateType(row);
        const timeZone = overview?.time_zone;
        const allDay = row.date_type ? row.date_type === "all" : !!row.start_at && row.start_at.length === 10;
        const target = type === "append" ? projects.find(project => project.id === row.target_project_id) : undefined;
        const sourceTarget = type === "append" ? progressSources.find(source => source.key === row.target_source_id) : undefined;
        const category = categories.find(value => value.id === (type === "append" ? target?.category : row.category));
        const save = (edits: object) => void run("edit", [row.id], { ...candidateDraft(row), ...edits }, row.revision);
        function draftField(field: "summary" | "location" | "background" | "goal") {
          return {
            defaultValue: row[field],
            onChange: (event: { target: { value: string } }) => {
              const fields = { ...candidateDraft(row), [field]: event.target.value };
              localStorage.setItem(draftKey(row.id), JSON.stringify({ revision: row.revision, fields }));
            },
            onBlur: (event: { target: { value: string } }) => {
              if (field in candidateDraft(row)) save({ [field]: event.target.value });
            },
          };
        }
        return <article key={row.id} className="grid gap-2 rounded-node border border-[var(--border-hairline)] bg-secondary/55 p-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0 break-words font-semibold">
              {batchable(row) ? <Checkbox checked={selected.includes(row.id)}
                onChange={checked => setSelected(current => checked ? [...current, row.id] : current.filter(id => id !== row.id))}
                label={row.summary} /> : row.summary || "未命名候选"}
            </div>
            <div className="flex flex-wrap gap-1"><Badge>{typeNames[type] || typeNames.unknown}</Badge>
              {(type !== "append" || category) && <Badge>{category?.name || "分类待确认"}</Badge>}<Badge>{row.source}</Badge></div>
          </div>
          {target && <p className="text-sm">目标卡片 · {target.name}</p>}
          {sourceTarget && <p className="text-sm">目标{sourceTarget.kind === "event" ? "活动" : "待办"} · {sourceTarget.summary}</p>}
          {row.state === "pending" && row.review_reason && <p className="text-xs text-slate">{row.review_reason}</p>}
          {row.goal && <p className="break-words text-sm text-slate">{row.goal}</p>}
          {(type === "event" || type === "task") && <p className="text-xs text-slate">
            {type === "event" ? [row.start_at, row.end_at].filter(Boolean).map(value => scheduleDateTime(value, timeZone).replace("T", " ")).join(" — ") || "活动时间待补充"
              : row.due_at ? `${scheduleDateTime(row.due_at, timeZone).replace("T", " ")}${row.date_from_message ? " · 来自聊天日期" : ""}`
                : row.needs_due_confirmation ? "截止日期待确认" : "无截止日期"}
          </p>}
          {row.evidence && <details className="text-xs text-slate"><summary className="cursor-pointer">来源消息{row.source_day && ` · ${row.source_day}`}</summary><p className="mt-1 whitespace-pre-wrap break-words">{row.evidence}</p></details>}
          {row.result && <p className="text-sm">{resultNames[row.result.kind]}{row.result.sync_state ? ` · ${syncNames[row.result.sync_state] || ""}` : ""}</p>}
          {row.withdraw_pending && <Notice error>撤回待核对。请先检查原来的 Google 事项，再确认是否继续撤回。</Notice>}
          {row.state === "historical" && <p className="text-sm">已有历史处理记录</p>}
          {row.state === "pending" && row.legacy_review && <p className="text-xs text-slate">旧归档缺少逐条处理记录，请先核对是否已接纳。</p>}
          {errors[row.id] && <Notice error>{errors[row.id]}</Notice>}
          {row.state === "pending" && !row.applying && !!row.matches?.length && <div className="grid gap-2 rounded-input bg-card p-2 text-sm">
            <label className="grid gap-1">疑似重复事项<Select value={matches[row.id] || ""} onChange={event => setMatches(current => ({ ...current, [row.id]: event.target.value }))}>
              <option value="">选择已有事项</option>{row.matches.map(match => {
                const timing = match.start_at
                  ? `${match.start_at}${match.end_at ? ` — ${match.end_at}` : ""}`
                  : match.due_at || "无日期";
                return <option key={match.id} value={match.id}>
                  {[match.summary, timing, match.location].filter(Boolean).join(" · ")}
                </option>;
              })}
            </Select></label>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="secondary" disabled={action.busy || !matches[row.id]} onClick={() => void run("accept", [row.id], { duplicate_choice: "associate", match_id: matches[row.id] }, row.revision)}>关联已有事项</Button>
              <Button size="sm" variant="secondary" disabled={action.busy || !matches[row.id]} onClick={() => void run("accept", [row.id], { duplicate_choice: "update", match_id: matches[row.id] }, row.revision)}>应用候选的时间与地点</Button>
              <Button size="sm" variant="ghost" disabled={action.busy} onClick={() => void run("accept", [row.id], { duplicate_choice: "create" }, row.revision)}>仍然另建</Button>
            </div>
          </div>}
          {row.state === "pending" && editing === row.id && <fieldset disabled={action.busy} className="grid gap-3 border-t border-[var(--border-hairline)] pt-3 sm:grid-cols-2">
            <label className="grid gap-1 text-sm">标题<Input key={row.revision} {...draftField("summary")} /></label>
            <label className="grid gap-1 text-sm">类型<Select aria-label="候选类型" value={type} onChange={event => {
              const value = event.target.value;
              save(value === "append" || value === "ongoing" ? { mode: value } : { mode: "create", kind: value });
            }}>
              {type === "unknown" && <option value="unknown" disabled>类型待确认</option>}
              <option value="append">追加进展</option>
              <optgroup label="新卡">
                <option value="event">新建活动</option>
                <option value="task">新建待办</option>
                <option value="ongoing">持续推进</option>
              </optgroup>
            </Select></label>
            {type === "append" ? <label className="grid gap-1 text-sm">进展目标<Select value={target ? `card:${target.id}` : sourceTarget ? `source:${sourceTarget.key}` : ""} onChange={event => {
              const value = event.target.value;
              save({
                target_project_id: value.startsWith("card:") ? value.slice(5) : "",
                target_source_id: value.startsWith("source:") ? value.slice(7) : "",
              });
            }}>
              <option value="">选择行动卡、活动或待办</option>
              {!!projects.length && <optgroup label="行动卡">{projects.map(project => <option key={project.id} value={`card:${project.id}`}>{project.name}</option>)}</optgroup>}
              {!!progressSources.length && <optgroup label="未上板的活动和待办">{progressSources.map(source =>
                <option key={source.key} value={`source:${source.key}`}>
                  {[source.kind === "event" ? "活动" : "待办", source.summary, scheduleDateTime(source.date, timeZone).replace("T", " ")].filter(Boolean).join(" · ")}
                </option>)}</optgroup>}
            </Select></label> : <label className="grid gap-1 text-sm">工作台分类<Select value={row.category} onChange={event => save({ category: event.target.value })}>
              <option value="">选择分类</option>{categories.map(value => <option key={value.id} value={value.id}>{value.name}</option>)}
            </Select></label>}
            {type === "task" && <div className="grid gap-1 text-sm">
              <DateTimeField label="截止日期" value={scheduleDateTime(row.due_at, timeZone)} dateOnly={false} optionalTime timeZone={timeZone}
                onChange={value => save({ due_at: value })} />
              {row.needs_due_confirmation && <Button size="sm" variant="ghost" onClick={() => save({ due_at: "" })}>确认无截止日期</Button>}</div>}
            {type === "event" && <>
              <label className="grid gap-1 text-sm">日期类型<Select value={allDay ? "all" : "timed"}
                onChange={event => save({ date_type: event.target.value, start_at: "", end_at: "" })}>
                <option value="timed">指定时间</option><option value="all">全天</option>
              </Select></label>
              <DateTimeField label="开始时间" value={scheduleDateTime(row.start_at, timeZone)} dateOnly={allDay} timeZone={timeZone}
                onChange={value => save({ start_at: value })} />
              <DateTimeField label="结束时间" value={scheduleDateTime(row.end_at, timeZone)} dateOnly={allDay} timeZone={timeZone}
                onChange={value => save({ end_at: value })} />
              <label className="grid gap-1 text-sm">地点<Input {...draftField("location")} /></label></>}
            {type !== "append" && <label className="grid gap-1 text-sm">背景<Textarea rows={2} {...draftField("background")} /></label>}
            <label className="grid gap-1 text-sm">{type === "append" ? "拟追加进展" : "目标"}<Textarea rows={2} {...draftField("goal")} /></label>
          </fieldset>}
          <div className="flex flex-wrap gap-2">
            {row.state === "pending" && row.applying && <Button size="sm" disabled={action.busy || !row.applying_action}
              onClick={() => void run(row.applying_action!, [row.id], {}, row.revision)}>查询或继续原操作</Button>}
            {row.state === "pending" && !row.applying && <>
              <Button size="sm" variant="ghost" onClick={() => setEditing(current => current === row.id ? "" : row.id)}>{editing === row.id ? "收起" : "编辑"}</Button>
              <Button size="sm" variant="ghost" disabled={action.busy} onClick={() => void run("ignore", [row.id], {}, row.revision)}>忽略</Button>
              {type === "append" ? <Button size="sm" disabled={action.busy || !(target || sourceTarget) || !row.goal} onClick={() => void run("append", [row.id], candidateDraft(row), row.revision)}>追加进展</Button>
                : type === "ongoing" ? <Button size="sm" disabled={action.busy || !row.category || !row.summary} onClick={() => void run("ongoing", [row.id], candidateDraft(row), row.revision)}>创建并上板</Button>
                : <Button size="sm" disabled={action.busy || !selectable(row)} onClick={() => void run("accept", [row.id], candidateDraft(row), row.revision)}>接纳到待处理</Button>}
            </>}
            {row.state === "ignored" && <Button size="sm" disabled={action.busy} onClick={() => void run("restore", [row.id], {}, row.revision)}>恢复待审</Button>}
            {row.result && <>
              <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => {
                const result = row.result!;
                if (result.source_kind) {
                  const bound = overview?.projects.find(project => project.linked_source?.kind === result.source_kind &&
                    project.linked_source?.item_id === result.id && !["archived", "deprecated"].includes(project.status));
                  if (bound) openCard(bound.id);
                  else locateSource(result.id, result.source_kind);
                }
                else if (result.kind === "append" || result.kind === "ongoing") openCard(result.id);
                else locateSource(result.id);
              }}>查看结果</Button>
              {row.result.sync_state === "target_required" && <>
                <label className="grid min-w-48 gap-1 text-sm">Google 目标<Select value={retryTargets[row.id] || ""}
                  onChange={event => setRetryTargets(current => ({ ...current, [row.id]: event.target.value }))}>
                  <option value="">选择可写目标</option>
                  {(remoteTargets[row.kind as "event" | "task"] || []).filter(target => target.writable !== false).map(target =>
                    <option key={target.id} value={target.id}>{target.name || target.title || target.id}</option>)}
                </Select></label>
                <Button size="sm" variant="secondary" disabled={action.busy || !retryTargets[row.id]}
                  onClick={() => void run("retry_sync", [row.id], { container_id: retryTargets[row.id] }, row.revision)}>选择目标并重试</Button>
              </>}
              {row.result.sync_state === "pending_remote" &&
                <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => void run("retry_sync", [row.id], {}, row.revision)}>重试 Google 同步</Button>}
              {row.result.sync_state === "remote_unknown" &&
                <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => void run("reconcile_sync", [row.id], {}, row.revision)}>核对 Google 结果</Button>}
              <Button size="sm" variant="ghost" onClick={() => setWithdraw(row.id)}>撤回</Button>
            </>}
          </div>
          {withdraw === row.id && <div className="flex flex-wrap items-center gap-2 text-sm">
            <span>{row.result?.kind === "ongoing" ? "将移除本次创建的卡片，包括卡片上的修改。" : row.result?.kind === "append" ? "将移除本次追加的进展。" : row.result?.existing ? "将撤回本次关联或更新，保留已有事项。" : "将移除本次创建的日程或待办，包含已同步的 Google 事项。"}</span>
            <Button size="sm" disabled={action.busy} onClick={() => void run("withdraw", [row.id], { confirmed: true }, row.revision)}>确认撤回</Button>
            <Button size="sm" variant="ghost" onClick={() => setWithdraw("")}>保留</Button>
          </div>}
        </article>;
      })}
    </section>)}
  </div>;
}
