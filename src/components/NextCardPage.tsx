import { useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown, ChevronLeft, Copy, FolderOpen, Paperclip, Plus, Trash2, X } from "lucide-react";
import { api } from "@/lib/api";
import type { ActivityEntry, AttachmentCandidate } from "@/lib/apiTypes";
import { describeActivity } from "@/lib/cardActivity";
import { formatEntrySchedule } from "@/lib/calendarCardLinks";
import type { CalendarEntry } from "@/lib/calendarWeek";
import { updateDispatchDraft, useDispatchDraft } from "@/lib/dispatchDrafts";
import { useLeaveGuard } from "@/lib/leaveGuard";
import { cardStates, closedCardStates, lines, type Project } from "@/lib/model";
import type { CardPageProps } from "@/lib/pageRegistry";
import { registerNextPage } from "@/lib/pageSwitch";
import { routeHash } from "@/lib/routes";
import { useCardGraph } from "@/hooks/useCardGraph";
import { cn } from "@/lib/utils";
import { NextDispatchPanel } from "./NextDispatchPanel";
import { NextActionGraph } from "./NextActionGraph";
import { AssistantAvatarStack, NextStatusBadge } from "./NextBoardStatus";
import { NextSelect } from "./NextSelect";
import { Notice, useAction } from "./shared";
import "@/styles/next-card.css";
import "@/styles/next-dispatch-panel.css";

const RIGHT_COLLAPSE_KEY = "pw_card_right_collapsed";

function readInitialRightCollapsed(): boolean {
  try {
    const saved = localStorage.getItem(RIGHT_COLLAPSE_KEY);
    if (saved === "1") return true;
    if (saved === "0") return false;
  } catch {
    // 隐私模式或禁用存储时静默回退
  }
  if (typeof window !== "undefined") {
    return window.innerWidth >= 960 && window.innerWidth < 1440;
  }
  return false;
}

function persistRightCollapsed(collapsed: boolean): void {
  try {
    localStorage.setItem(RIGHT_COLLAPSE_KEY, collapsed ? "1" : "0");
  } catch {
    // 隐私模式或禁用存储时静默回退
  }
}

function uploadData(file: File): Promise<string> {
  if (file.size > 8 * 1024 * 1024) return Promise.reject(new Error("附件须在 8 MiB 以内。"));
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(new Error("无法读取附件。"));
    reader.readAsDataURL(file);
  });
}

type Draft = {
  name: string;
  category: string;
  status: string;
  background: string;
  goal: string;
  completed: string;
  completion_criteria: string;
  workspace_dir: string;
};

function draftFrom(card: Project): Draft {
  return {
    name: card.name,
    category: card.category,
    status: card.status,
    background: card.background || "",
    goal: card.goal || "",
    completed: (card.completed || []).join("\n"),
    completion_criteria: card.completion_criteria || "",
    workspace_dir: card.workspace_dir || "",
  };
}

function NativeCardDialog({
  open,
  title,
  onClose,
  wide,
  dataFeature,
  children,
}: {
  open: boolean;
  title: string;
  onClose: () => void;
  wide?: boolean;
  dataFeature?: string;
  children: ReactNode;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const titleId = useId();

  useEffect(() => {
    const el = dialogRef.current;
    if (!el) return;
    if (open && !el.open) {
      el.showModal();
    } else if (!open && el.open) {
      el.close();
    }
  }, [open]);

  if (!open) return null;

  return (
    <dialog
      ref={dialogRef}
      data-feature={dataFeature}
      className={cn("next-modal-dialog", wide && "next-modal-dialog-wide")}
      aria-labelledby={titleId}
      onClose={() => {
        if (dialogRef.current) dialogRef.current.returnValue = "";
        onClose();
      }}
    >
      <div className="next-dialog-header">
        <h1 id={titleId} className="next-dialog-title">
          {title}
        </h1>
        <button
          type="button"
          className="next-btn next-btn-ghost next-btn-icon"
          aria-label="关闭"
          onClick={onClose}
        >
          <X className="size-4" aria-hidden="true" />
        </button>
      </div>
      <div className="next-dialog-body">{children}</div>
    </dialog>
  );
}

function NextCardLinkedSchedules({
  cardId,
  revision,
  zone,
  onOpenEntry,
}: {
  cardId: string;
  revision: number;
  zone?: string;
  onOpenEntry: (entryId: string) => void;
}) {
  const [entries, setEntries] = useState<CalendarEntry[]>();
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    api
      .cardCalendarEntries(cardId, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        setEntries(result.items);
        setError("");
      })
      .catch((reason) => {
        if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : String(reason));
      });
    return () => controller.abort();
  }, [cardId, revision]);

  return (
    <div data-feature="CARD-03.01 CAL-06.01" className="grid gap-2">
      <div className="next-zone-card-head">
        <h2 className="next-section-heading">关联日程</h2>
        <span className="next-muted-xs tabular-nums">
          {entries ? `${entries.length} 条 · 点击跳转日历` : "点击跳转日历"}
        </span>
      </div>
      {error && <Notice error>{error}</Notice>}
      {!entries && !error && <p className="next-muted-xs">正在读取关联日程…</p>}
      {entries && !entries.length && <p className="next-muted-xs">暂无关联日程，可在日历中关联此行动卡。</p>}
      {entries && entries.length > 0 && (
        <ul className="grid gap-2">
          {entries.map((entry) => {
            const done = entry.status === "done";
            return (
              <li key={entry.id}>
                <button type="button" className="next-list-row" onClick={() => onOpenEntry(entry.id)}>
                  <span className="min-w-0 flex-1">
                    <span className={cn("block truncate font-bold", done && "next-schedule-row-done")}>
                      {entry.title}
                    </span>
                    <span className="next-muted-xs block tabular-nums">{formatEntrySchedule(entry, zone)}</span>
                  </span>
                  <NextStatusBadge value={done ? "done" : "in_progress"} label={done ? "已完成" : entry.kind === "todo" ? "待办" : "已排期"} />
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function NextCardActivityList({
  cardId,
  revision,
  onCountChange,
}: {
  cardId: string;
  revision: number;
  onCountChange?: (count: number) => void;
}) {
  const [entries, setEntries] = useState<ActivityEntry[]>();
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    api
      .cardActivity(cardId, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        setEntries(result.items);
        onCountChange?.(result.items.length);
        setError("");
      })
      .catch((reason) => {
        if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : String(reason));
      });
    return () => controller.abort();
  }, [cardId, revision]);

  return (
    <div className="next-disclosure-body">
      {error && <Notice error>{error}</Notice>}
      {!entries && !error && <p className="next-muted-xs">正在读取动态…</p>}
      {entries && !entries.length && <p className="next-muted-xs">还没有动态。</p>}
      {!!entries?.length && (
        <ol className="grid gap-2">
          {entries.map((entry) => {
            const view = describeActivity(entry);
            return (
              <li key={entry.id} data-activity-kind={entry.actor.kind} className="next-list-row">
                <div className="min-w-0 flex-1 grid gap-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-bold text-xs">{view.who}</span>
                    {view.reason && <span className="next-muted-xs">{view.reason}</span>}
                  </div>
                  <p className="break-words text-sm">{view.what}</p>
                  {view.source && <p className="next-muted-xs">来源：{view.source}</p>}
                </div>
                <time className="next-muted-xs shrink-0 tabular-nums" dateTime={entry.at}>
                  {entry.at.slice(0, 16).replace("T", " ")}
                </time>
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}

export function NextCardPage({
  card,
  overview,
  openDesk,
  selectedAssistantKeys,
  dispatchFirst,
  calendarRevision,
  dispatchRevision,
  openCalendarEntry,
  refresh,
  refreshDispatch,
  close,
  pinned,
  pinDisabled,
  onPin,
  headerSlot,
}: CardPageProps) {
  if (!card) {
    return (
      <div className="ui-card-next">
        <Notice error>找不到这张行动卡，可能已被删除。</Notice>
      </div>
    );
  }

  return (
    <NextCardWorkspace
      key={card.id}
      card={card}
      overview={overview}
      openDesk={openDesk}
      selectedAssistantKeys={selectedAssistantKeys}
      dispatchFirst={dispatchFirst}
      calendarRevision={calendarRevision}
      dispatchRevision={dispatchRevision}
      openCalendarEntry={openCalendarEntry}
      refresh={refresh}
      refreshDispatch={refreshDispatch}
      close={close}
      pinned={pinned}
      pinDisabled={pinDisabled}
      onPin={onPin}
      headerSlot={headerSlot}
    />
  );
}

function NextCardWorkspace({
  card,
  overview,
  openDesk,
  selectedAssistantKeys,
  dispatchFirst,
  calendarRevision,
  dispatchRevision,
  openCalendarEntry,
  refresh,
  refreshDispatch,
  close,
  pinned,
  pinDisabled,
  onPin,
  headerSlot,
}: Omit<CardPageProps, "card"> & { card: Project }) {
  const action = useAction<"save" | "complete" | "reopen" | "delete" | "workspace" | "progress">();
  const { setGuard, requestNavigate } = useLeaveGuard();
  const [draft, setDraft] = useState(() => draftFrom(card));
  const [edited, setEdited] = useState<Partial<Draft>>({});
  const dispatchDraft = useDispatchDraft(card.id);
  const { selected, controller, promptScope, objective, prompt, manualSkills } = dispatchDraft;
  const hasDispatchDraft = Boolean(
    controller || promptScope || objective.trim() || prompt.trim() || manualSkills.length > 0,
  );
  const [view, setView] = useState<"graph" | "workspace">(dispatchFirst || hasDispatchDraft ? "workspace" : "graph");
  const [fullscreen, setFullscreen] = useState(false);
  const [rightCollapsed, setRightCollapsed] = useState<boolean>(readInitialRightCollapsed);

  const selectedAssistants = overview.agent_catalog.filter(
    (agent) => agent.settings_key && selectedAssistantKeys?.includes(agent.settings_key),
  );
  const { graph, saving, graphError, saveGraph, waitForSave, ensureSaved } = useCardGraph(card, refresh);

  const [progress, setProgress] = useState("");
  const [editingProgress, setEditingProgress] = useState(false);
  const [activityOpen, setActivityOpen] = useState(false);
  const [activityCount, setActivityCount] = useState<number | null>(null);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [candidates, setCandidates] = useState<AttachmentCandidate[] | null>(null);
  const [pickerQuery, setPickerQuery] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [localPath, setLocalPath] = useState("");
  const [deleteConfirm, setDeleteConfirm] = useState(false);
  const [workspaceNotice, setWorkspaceNotice] = useState("");
  const [workspaceError, setWorkspaceError] = useState("");
  const [saveNotice, setSaveNotice] = useState("");
  const [briefHighlighted, setBriefHighlighted] = useState<{ goal?: boolean; completion_criteria?: boolean }>({});
  const [copiedDir, setCopiedDir] = useState(false);
  const [toastMessage, setToastMessage] = useState("");
  const fileInputRef = useRef<HTMLInputElement>(null);
  const toastRef = useRef<HTMLDivElement>(null);
  const toastTimerRef = useRef<number | undefined>(undefined);

  const quickReasonId = useId();
  const saveReasonId = useId();
  const openDirReasonId = useId();
  const bindFileReasonId = useId();
  const pickerJoinReasonId = useId();
  const pinReasonId = useId();
  const titleInputId = useId();
  const statusSelectId = useId();
  const catSelectId = useId();
  const goalInputId = useId();
  const bgInputId = useId();
  const criteriaInputId = useId();
  const workdirInputId = useId();

  const values = { ...draft, ...edited };
  const isDirty = Object.keys(edited).length > 0;
  const isClosed = closedCardStates.includes(card.status);

  useEffect(() => {
    setDraft(draftFrom(card));
  }, [card]);

  useEffect(() => {
    if (dispatchFirst) setView("workspace");
  }, [dispatchFirst]);

  useEffect(() => {
    if (!fullscreen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setFullscreen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [fullscreen]);

  const showTopToast = useCallback((msg: string) => {
    setToastMessage(msg);
    const el = toastRef.current;
    if (el && typeof el.showPopover === "function") {
      try {
        if (!el.matches(":popover-open")) el.showPopover();
      } catch {
        // ignore if unsupported
      }
      window.clearTimeout(toastTimerRef.current);
      toastTimerRef.current = window.setTimeout(() => {
        try {
          if (el.matches(":popover-open")) el.hidePopover();
        } catch {
          // ignore
        }
      }, 3200);
    }
  }, []);

  useEffect(() => () => window.clearTimeout(toastTimerRef.current), []);

  const setField = (key: keyof Draft, value: string) => {
    setSaveNotice("");
    if (key === "goal" || key === "completion_criteria") {
      setBriefHighlighted((prev) => ({ ...prev, [key]: false }));
    }
    setEdited((current) => {
      const next = { ...current, [key]: value };
      if (next[key] === draft[key]) {
        delete next[key];
      }
      return next;
    });
  };

  // 生成结果写回卡片字段：与最新已保存值比较（生成前会先保存并刷新，闭包里的 draft 已过期），
  // 用户在生成期间新改过的字段不覆盖。
  const latestDraftRef = useRef(draft);
  latestDraftRef.current = draft;
  const applyGeneratedBrief = (fields: { goal: string; completion_criteria: string }) => {
    setSaveNotice("");
    const saved = latestDraftRef.current;
    setEdited((current) => {
      const next = { ...current };
      for (const key of ["goal", "completion_criteria"] as const) {
        if (key in current) continue;
        const val = fields[key];
        if (val !== saved[key] && val.trim()) {
          next[key] = val;
        }
      }
      return next;
    });
    setBriefHighlighted({
      goal: fields.goal !== saved.goal && Boolean(fields.goal.trim()),
      completion_criteria: fields.completion_criteria !== saved.completion_criteria && Boolean(fields.completion_criteria.trim()),
    });
    if (fields.completion_criteria.trim() && fields.completion_criteria !== saved.completion_criteria) {
      // 只为本次展示展开右栏，不改写用户记住的收起偏好。
      setRightCollapsed(false);
    }
  };

  const save = useCallback(
    async (changes: Partial<Draft> = {}): Promise<boolean> => {
      await waitForSave();
      const delta = { ...edited, ...changes };
      if (!Object.keys(delta).length) return true;
      if (delta.name !== undefined && !delta.name.trim()) {
        throw new Error("请输入行动卡标题。");
      }
      const { completed, ...fields } = delta;
      await api.saveProject({
        action: "update",
        id: card.id,
        ...fields,
        ...(completed !== undefined && { completed: lines(completed) }),
      });
      await refresh();
      setEdited((current) =>
        Object.fromEntries(
          Object.entries(current).filter(([key, value]) => delta[key as keyof Draft] !== value),
        ),
      );
      setBriefHighlighted({});
      setSaveNotice("已保存");
      return true;
    },
    [card.id, edited, refresh, waitForSave],
  );

  // CARD-01.03: 注册未保存离开提醒 + beforeunload
  useEffect(() => {
    setGuard({
      isDirty,
      onSaveAndLeave: async () => {
        try {
          return await save();
        } catch {
          return false;
        }
      },
      onDiscard: () => {
        setEdited({});
        setDraft(draftFrom(card));
        setBriefHighlighted({});
      },
    });
    return () => setGuard(null);
  }, [isDirty, save, setGuard, card]);

  useEffect(() => {
    if (!isDirty) return;
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
    };
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => window.removeEventListener("beforeunload", handleBeforeUnload);
  }, [isDirty]);

  const beforeDispatch = async () => {
    await ensureSaved();
    await save();
  };

  const linkFiles = async (files: { local_path: string; filename?: string }[]) => {
    if (!files.length) return;
    await api.linkAttachments({ project_id: card.id, files });
    setLocalPath("");
    await refresh();
  };

  const reloadDispatch = async () => {
    await Promise.all([refresh(), refreshDispatch()]);
  };

  const toggleRightCollapsed = (next: boolean) => {
    setRightCollapsed(next);
    persistRightCollapsed(next);
  };

  const handlePinToggle = () => {
    if (isClosed) return;
    if (!pinned && pinDisabled) {
      showTopToast("最多置顶 3 张，请先取消一张");
      return;
    }
    onPin(!pinned);
  };

  const submitQuickProgress = () => {
    const trimmed = progress.trim();
    if (!trimmed || action.busy) return;
    void action.run(async () => {
      await waitForSave();
      await api.saveProject({ action: "update", id: card.id, add_progress: trimmed });
      setProgress("");
      await refresh();
      showTopToast("进展已记录");
    }, "progress");
  };

  const stepAgents = useMemo(() => {
    const names: string[] = [];
    for (const node of graph.nodes) {
      if (node.owner === "agent" && node.agents?.length) {
        names.push(...node.agents);
      }
    }
    return names;
  }, [graph.nodes]);

  const doneSteps = useMemo(() => graph.nodes.filter((n) => n.status === "done").length, [graph.nodes]);

  const visibleCandidates = (candidates || []).filter((row) => {
    const needle = pickerQuery.trim().toLowerCase();
    return !needle || `${row.filename} ${row.chat} ${row.sender}`.toLowerCase().includes(needle);
  });

  const quickProgressForm = (
    <form
      data-feature="CARD-02.01"
      className="ui-card-next-header"
      onSubmit={(event) => {
        event.preventDefault();
        submitQuickProgress();
      }}
    >
      <label htmlFor="next-quick-progress-input" className="sr-only">
        快速记录进展
      </label>
      <input
        id="next-quick-progress-input"
        type="text"
        className="next-quick-progress-input"
        placeholder="记录进展，回车直接追加…"
        value={progress}
        onChange={(event) => setProgress(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && (event.nativeEvent.isComposing || event.keyCode === 229)) {
            event.preventDefault();
          }
        }}
      />
      <span className="next-quick-progress-wrap">
        <button
          type="submit"
          className="next-btn next-btn-secondary next-btn-sm"
          disabled={action.busy || !progress.trim()}
          aria-describedby={!progress.trim() ? quickReasonId : undefined}
        >
          {action.operation === "progress" ? "记录中…" : "记录"}
        </button>
        {!progress.trim() && (
          <span id={quickReasonId} className="next-quick-progress-tooltip" role="tooltip">
            输入进展内容后可记录
          </span>
        )}
      </span>
    </form>
  );

  const tabsBar = (
    <div className="next-tabs-bar" role="tablist" aria-label="行动卡工作区页签" data-feature="CARD-05.01">
      <button
        id="next-tab-graph"
        type="button"
        role="tab"
        aria-selected={view === "graph"}
        aria-controls="next-panel-graph"
        className="next-tab-btn"
        onClick={() => setView("graph")}
      >
        行动图
      </button>
      <button
        id="next-tab-dispatch"
        type="button"
        role="tab"
        aria-selected={view === "workspace"}
        aria-controls="next-panel-dispatch"
        className="next-tab-btn"
        onClick={() => setView("workspace")}
      >
        派单
      </button>
    </div>
  );

  return (
    <div className="ui-card-next" data-feature="CARD-01.03">
      {headerSlot ? createPortal(quickProgressForm, headerSlot) : quickProgressForm}

      <div className={cn("next-card-workspace-grid", rightCollapsed && "is-right-collapsed")}>
        {/* 左主栏 */}
        <div className="next-card-main-col">
          {/* 标题与目标面板 */}
          <section className="next-card-hero-panel" aria-label="行动卡标题与目标" data-feature="CARD-01.01">
            <div className="next-hero-meta-row">
              <div className="next-hero-meta-left">
                <label htmlFor={statusSelectId} className="sr-only">
                  状态
                </label>
                <NextSelect
                  id={statusSelectId}
                  variant="pill"
                  aria-label="行动卡状态"
                  value={values.status}
                  onChange={(event) => setField("status", event.target.value)}
                >
                  {!(values.status in cardStates) && <option value={values.status}>{values.status}</option>}
                  {Object.entries(cardStates).map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </NextSelect>

                <label htmlFor={catSelectId} className="sr-only">
                  分类
                </label>
                <NextSelect
                  id={catSelectId}
                  variant="pill"
                  aria-label="行动卡分类"
                  value={values.category}
                  onChange={(event) => setField("category", event.target.value)}
                >
                  <option value="">未分类</option>
                  {values.category && !overview.categories.some((c) => c.id === values.category) && (
                    <option value={values.category}>{values.category}</option>
                  )}
                  {overview.categories.map((category) => (
                    <option key={category.id} value={category.id}>
                      {category.name}
                    </option>
                  ))}
                </NextSelect>

                <span className="next-hero-step-count">
                  {graph.nodes.length} 个步骤（已完成 {doneSteps} 步）
                </span>
              </div>

              <div className="next-hero-meta-right">
                <AssistantAvatarStack agents={stepAgents} />
                <div className="next-pin-switch-row" data-feature="CARD-07.01">
                  <button
                    type="button"
                    role="switch"
                    aria-checked={pinned}
                    aria-label="置顶焦点"
                    aria-describedby={isClosed ? pinReasonId : undefined}
                    disabled={isClosed}
                    className="next-switch-track"
                    onClick={handlePinToggle}
                  >
                    <span className="next-switch-thumb" />
                  </button>
                  <span className="next-pin-switch-label" onClick={handlePinToggle}>
                    置顶焦点
                  </span>
                  {isClosed && (
                    <span id={pinReasonId} className="next-disabled-reason">
                      已关闭卡片不可置顶
                    </span>
                  )}
                </div>
              </div>
            </div>

            <div>
              <label htmlFor={titleInputId} className="sr-only">
                行动卡标题
              </label>
              <input
                id={titleInputId}
                type="text"
                aria-label="行动卡标题"
                className="next-hero-title-input"
                value={values.name}
                onChange={(event) => setField("name", event.target.value)}
              />
            </div>

            <div className="next-hero-goal-row">
              <label htmlFor={goalInputId} className="next-hero-goal-label">
                目标
                {briefHighlighted.goal && <span className="next-dp-brief-tag ml-1.5">未保存 · 生成填入</span>}
              </label>
              <textarea
                id={goalInputId}
                rows={1}
                className={cn("next-hero-goal-textarea", briefHighlighted.goal && "next-dp-brief-highlight")}
                placeholder="写下这张卡要达成的最终结果…"
                value={values.goal}
                onChange={(event) => setField("goal", event.target.value)}
              />
            </div>
          </section>

          {/* 行动图 / 派单 标签页 */}
          <section
            className={cn("next-graph-panel-card", fullscreen && "is-fullscreen")}
            aria-labelledby="next-graph-sec-title"
          >
            {view === "graph" ? (
              <>
                <NextActionGraph
                  graph={graph}
                  agents={selectedAssistants}
                  selected={selected}
                  select={(ids) => updateDispatchDraft(card.id, { selected: ids })}
                  save={saveGraph}
                  saving={saving}
                  dispatch={() => setView("workspace")}
                  fullscreen={fullscreen}
                  onToggleFullscreen={() => setFullscreen((f) => !f)}
                  tabsSlot={tabsBar}
                />
                {graphError && <Notice error>{graphError}</Notice>}
              </>
            ) : (
              <>
                <div className="next-graph-header-bar">{tabsBar}</div>
                <h2 id="next-graph-sec-title" className="sr-only">
                  派单工作区
                </h2>
                <div id="next-panel-dispatch" role="tabpanel" aria-labelledby="next-tab-dispatch" className="next-dispatch-tab-panel">
                  <NextDispatchPanel
                    card={{ ...card, ...values, completed: lines(values.completed) }}
                    categoryName={overview.categories.find((c) => c.id === values.category)?.name || values.category}
                    graph={graph}
                    selected={selected}
                    agents={selectedAssistants}
                    initialAdapters={overview.dispatch_adapters}
                    modelConfigured={overview.model_configured}
                    localSkills={overview.skills}
                    dispatchRevision={dispatchRevision}
                    beforeDispatch={beforeDispatch}
                    onApplyGeneratedBrief={applyGeneratedBrief}
                    openRun={(runId) => requestNavigate(() => openDesk(card.id, runId))}
                    openDesk={() => requestNavigate(() => openDesk(card.id))}
                    reload={reloadDispatch}
                    onToast={showTopToast}
                  />
                </div>
              </>
            )}
          </section>

          {/* 三个折叠区（置于行动图下方） */}
          <section className="next-card-disclosures" aria-label="次要记录与动态">
            {/* 进展记录 */}
            <details className="next-disclosure">
              <summary data-feature="CARD-06.01" className="next-disclosure-summary">
                <span>进展记录（{card.completed?.length || 0} 条）</span>
                <ChevronDown className="next-disclosure-chevron size-4" aria-hidden="true" />
              </summary>
              <div className="next-disclosure-body">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="next-muted-xs">按序号展示历史进展，可点「编辑全部」修改或删除旧记录</span>
                  <button
                    type="button"
                    className="next-btn next-btn-secondary next-btn-sm"
                    onClick={() => setEditingProgress((prev) => !prev)}
                  >
                    {editingProgress ? "完成编辑" : "编辑全部"}
                  </button>
                </div>
                {editingProgress ? (
                  <textarea
                    aria-label="编辑全部进展"
                    rows={3}
                    className="next-field-textarea next-zone-textarea"
                    placeholder="每行一条进展记录…"
                    value={values.completed}
                    onChange={(event) => setField("completed", event.target.value)}
                  />
                ) : !card.completed?.length ? (
                  <p className="next-muted-xs">暂无进展记录，可在页头输入框快速追加。</p>
                ) : (
                  <ol className="grid gap-2">
                    {card.completed.map((entry, idx) => (
                      <li key={idx} className="next-list-row">
                        <span className="next-muted-xs tabular-nums shrink-0">{idx + 1}.</span>
                        <span className="min-w-0 flex-1 break-words">{entry}</span>
                      </li>
                    ))}
                  </ol>
                )}
              </div>
            </details>

            {/* 参考原件 */}
            <details className="next-disclosure">
              <summary data-feature="CARD-06.03" className="next-disclosure-summary">
                <span>参考原件（{card.attachments?.length || 0} 份）</span>
                <ChevronDown className="next-disclosure-chevron size-4" aria-hidden="true" />
              </summary>
              <div className="next-disclosure-body">
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    className="next-btn next-btn-secondary next-btn-sm"
                    disabled={action.busy}
                    onClick={() => fileInputRef.current?.click()}
                  >
                    <Plus className="size-3.5" aria-hidden="true" />
                    <span>上传附件</span>
                  </button>
                  <button
                    type="button"
                    data-feature="CARD-06.04"
                    className="next-btn next-btn-secondary next-btn-sm"
                    disabled={action.busy}
                    onClick={() =>
                      void action.run(async () => {
                        const result = await api.pickFiles();
                        await linkFiles(result.files || []);
                      })
                    }
                  >
                    选择本地原件
                  </button>
                  <button
                    type="button"
                    data-feature="CARD-06.04"
                    className="next-btn next-btn-secondary next-btn-sm"
                    disabled={action.busy}
                    onClick={() =>
                      void action.run(async () => {
                        setPicked(new Set());
                        setPickerQuery("");
                        setPickerOpen(true);
                        if (!candidates) setCandidates((await api.attachmentCandidates()).candidates);
                      })
                    }
                  >
                    从微信原件中选择
                  </button>
                  <input
                    ref={fileInputRef}
                    type="file"
                    className="hidden"
                    aria-label="选择上传附件"
                    onChange={(event) => {
                      const file = event.target.files?.[0];
                      event.target.value = "";
                      if (file) {
                        void action.run(async () => {
                          await api.uploadAttachment({
                            project_id: card.id,
                            filename: file.name,
                            content_base64: await uploadData(file),
                          });
                          await refresh();
                        });
                      }
                    }}
                  />
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type="text"
                    className="next-field-input min-w-48 flex-1"
                    placeholder="输入原件的本地路径"
                    aria-label="本地附件路径"
                    value={localPath}
                    onChange={(event) => setLocalPath(event.target.value)}
                  />
                  <button
                    type="button"
                    className="next-btn next-btn-secondary next-btn-sm"
                    disabled={action.busy || !localPath.trim()}
                    aria-describedby={!localPath.trim() ? bindFileReasonId : undefined}
                    onClick={() => void action.run(() => linkFiles([{ local_path: localPath.trim() }]))}
                  >
                    绑定本地文件
                  </button>
                  {!localPath.trim() && (
                    <span id={bindFileReasonId} className="next-disabled-reason">
                      输入本地路径后可绑定
                    </span>
                  )}
                </div>

                {card.attachments?.length ? (
                  <div className="grid gap-2">
                    {card.attachments.map((path) => (
                      <button
                        key={path}
                        type="button"
                        className="next-list-row"
                        onClick={() => void action.run(async () => { await api.openPath({ path }); })}
                      >
                        <span className="flex min-w-0 items-center gap-2">
                          <Paperclip className="size-3.5 shrink-0" aria-hidden="true" />
                          <span className="truncate tabular-nums" title={path}>
                            {path}
                          </span>
                        </span>
                        <span className="next-muted-xs shrink-0">打开原件</span>
                      </button>
                    ))}
                  </div>
                ) : (
                  <p className="next-muted-xs">暂无绑定原件。</p>
                )}
              </div>
            </details>

            {/* 卡片动态 */}
            <details
              className="next-disclosure"
              onToggle={(event) => setActivityOpen(event.currentTarget.open)}
            >
              <summary data-feature="CARD-06.02" className="next-disclosure-summary">
                <span>{activityCount === null ? "卡片动态" : `卡片动态（${activityCount} 条）`}</span>
                <ChevronDown className="next-disclosure-chevron size-4" aria-hidden="true" />
              </summary>
              {activityOpen && (
                <NextCardActivityList
                  cardId={card.id}
                  revision={(calendarRevision ?? 0) + dispatchRevision + (card.completed?.length ?? 0)}
                  onCountChange={setActivityCount}
                />
              )}
            </details>
          </section>
        </div>

        {/* 右栏（可收起为窄边） */}
        <aside className="next-card-side-col" aria-label="行动卡属性与关联信息">
          <button
            type="button"
            className="next-side-collapsed-rail"
            aria-expanded={!rightCollapsed}
            aria-label="展开右侧属性栏"
            title="展开右侧属性栏"
            onClick={() => toggleRightCollapsed(false)}
          >
            <ChevronLeft className="size-4" aria-hidden="true" />
            <span className="next-rail-vertical-label">展开属性</span>
          </button>

          <div className="next-card-side-content">
            {/* 背景与完成标准 */}
            <section className="next-side-panel-card" aria-label="背景与完成标准">
              <div className="next-zone-card-head">
                <h2 className="next-section-heading">背景与完成标准</h2>
                <button
                  type="button"
                  className="next-btn next-btn-ghost next-btn-sm"
                  aria-expanded={!rightCollapsed}
                  aria-label="收起右栏"
                  onClick={() => toggleRightCollapsed(true)}
                >
                  收起
                </button>
              </div>
              <div className="grid gap-1.5">
                <label className="next-hero-goal-label" htmlFor={bgInputId}>
                  背景
                </label>
                <textarea
                  id={bgInputId}
                  rows={1}
                  className="next-field-textarea next-zone-textarea"
                  placeholder="补充背景说明…"
                  value={values.background}
                  onChange={(event) => setField("background", event.target.value)}
                />
              </div>
              <div className="grid gap-1.5">
                <label className="next-hero-goal-label" htmlFor={criteriaInputId}>
                  完成标准
                  {briefHighlighted.completion_criteria && <span className="next-dp-brief-tag ml-1.5">未保存 · 生成填入</span>}
                </label>
                <textarea
                  id={criteriaInputId}
                  rows={1}
                  className={cn("next-field-textarea next-zone-textarea", briefHighlighted.completion_criteria && "next-dp-brief-highlight")}
                  placeholder="写明做到什么程度算完成…"
                  value={values.completion_criteria}
                  onChange={(event) => setField("completion_criteria", event.target.value)}
                />
              </div>
            </section>

            {/* 关联日程与执行目录 */}
            <section className="next-side-panel-card" aria-label="关联日程与执行目录">
              <NextCardLinkedSchedules
                cardId={card.id}
                revision={calendarRevision ?? 0}
                zone={overview.time_zone}
                onOpenEntry={(entryId) => requestNavigate(() => openCalendarEntry(entryId))}
              />

              <div data-feature="CARD-05.02" className="grid gap-2 border-t pt-3" style={{ borderColor: "var(--next-border-subtle)" }}>
                <label className="next-hero-goal-label" htmlFor={workdirInputId}>
                  执行目录
                </label>
                <div className="next-copy-chip">
                  <input
                    id={workdirInputId}
                    type="text"
                    className="next-copy-chip-input"
                    placeholder="选择或输入工作目录，派给本机助手时必填"
                    value={values.workspace_dir}
                    onChange={(event) => {
                      setField("workspace_dir", event.target.value);
                      setWorkspaceNotice("");
                      setWorkspaceError("");
                    }}
                  />
                  <button
                    type="button"
                    className="next-btn next-btn-ghost next-btn-sm"
                    disabled={!values.workspace_dir.trim()}
                    onClick={() => {
                      navigator.clipboard?.writeText(values.workspace_dir.trim()).catch(() => {});
                      setCopiedDir(true);
                      window.setTimeout(() => setCopiedDir(false), 1800);
                    }}
                  >
                    <Copy className="size-3.5" aria-hidden="true" />
                    <span>{copiedDir ? "已复制" : "复制"}</span>
                  </button>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    className="next-btn next-btn-secondary next-btn-sm"
                    disabled={action.busy}
                    onClick={() =>
                      void action.run(async () => {
                        setWorkspaceNotice("");
                        setWorkspaceError("");
                        const result = await api.pickFolder();
                        if (!result.path) {
                          if (result.error) setWorkspaceError(result.error);
                          else setWorkspaceNotice("未选择目录");
                          return;
                        }
                        await api.saveProject({ action: "update", id: card.id, workspace_dir: result.path });
                        setEdited((current) => {
                          if (!("workspace_dir" in current)) return current;
                          const next = { ...current };
                          delete next.workspace_dir;
                          return next;
                        });
                        await refresh();
                        setWorkspaceNotice(`已绑定工作区：${result.path}`);
                      }, "workspace")
                    }
                  >
                    <FolderOpen className="size-3.5" aria-hidden="true" />
                    <span>{action.operation === "workspace" ? "选择中…" : "选择工作区"}</span>
                  </button>
                  <button
                    type="button"
                    className="next-btn next-btn-secondary next-btn-sm"
                    disabled={action.busy || !values.workspace_dir.trim()}
                    aria-describedby={!values.workspace_dir.trim() ? openDirReasonId : undefined}
                    onClick={() =>
                      void action.run(async () => {
                        setWorkspaceNotice("");
                        setWorkspaceError("");
                        await api.openPath({ path: values.workspace_dir.trim() });
                        showTopToast("已打开工作区目录");
                      }, "workspace")
                    }
                  >
                    打开工作区
                  </button>
                  {!values.workspace_dir.trim() && (
                    <span id={openDirReasonId} className="next-disabled-reason">
                      填写执行目录后可打开
                    </span>
                  )}
                </div>
                {workspaceError && <Notice error>{workspaceError}</Notice>}
                {workspaceNotice && <p className="next-muted-xs">{workspaceNotice}</p>}
              </div>
            </section>
          </div>
        </aside>
      </div>

      {(action.error || saveNotice) && <Notice error={!!action.error}>{action.error || saveNotice}</Notice>}

      {/* 固定在视口底部的操作栏 */}
      <footer className="next-card-bottom-dock" aria-label="行动卡操作栏">
        <div className="next-card-bottom-dock-inner">
          <button
            type="button"
            data-feature="CARD-07.03"
            className="next-btn next-btn-danger-outline"
            disabled={action.busy}
            onClick={() => setDeleteConfirm(true)}
          >
            <Trash2 className="size-4" aria-hidden="true" />
            <span>删除行动卡</span>
          </button>

          <div className="next-bottom-dock-actions">
            {isDirty && <span className="next-dirty-badge">有未保存的修改</span>}
            {!isDirty && (
              <span id={saveReasonId} className="next-disabled-reason">
                暂无未保存修改
              </span>
            )}
            <button
              type="button"
              data-feature="CARD-01.02"
              className="next-btn next-btn-secondary"
              disabled={action.busy || !isDirty}
              aria-describedby={!isDirty ? saveReasonId : undefined}
              onClick={() => void action.run(async () => { await save(); }, "save")}
            >
              {action.operation === "save" ? "保存中…" : "保存修改"}
            </button>
            <button
              type="button"
              data-feature="CARD-07.02"
              className="next-btn next-btn-primary"
              disabled={action.busy}
              onClick={() =>
                void action.run(
                  async () => {
                    await save({ status: card.status === "done" ? "in_progress" : "done" });
                  },
                  card.status === "done" ? "reopen" : "complete",
                )
              }
            >
              <Check className="size-4" aria-hidden="true" />
              <span>
                {action.operation === "complete"
                  ? "标记完成中…"
                  : action.operation === "reopen"
                    ? "恢复中…"
                    : card.status === "done"
                      ? "恢复进行中"
                      : "标记完成"}
              </span>
            </button>
          </div>
        </div>
      </footer>

      {/* Top Layer Toast（popover="manual"，与新版看板一致） */}
      <div ref={toastRef} popover="manual" className="next-top-toast" role="status" aria-live="polite">
        <span>{toastMessage}</span>
        <button
          type="button"
          className="next-btn next-btn-ghost next-btn-sm"
          style={{ color: "var(--next-text-on-anchor)" }}
          onClick={() => {
            try {
              toastRef.current?.hidePopover?.();
            } catch {
              // ignore
            }
          }}
        >
          关闭
        </button>
      </div>

      {/* 删除行动卡二次确认弹窗（原生 <dialog>.showModal()） */}
      <NativeCardDialog
        open={deleteConfirm}
        title={`确认删除「${card.name}」？`}
        onClose={() => setDeleteConfirm(false)}
        dataFeature="CARD-07.03"
      >
        <p className="next-muted-xs mb-4">删除后无法恢复，关联日程将解除绑定。</p>
        {action.error && <Notice error>{action.error}</Notice>}
        <div className="flex justify-end gap-2 mt-4">
          <button
            type="button"
            className="next-btn next-btn-secondary"
            autoFocus
            onClick={() => setDeleteConfirm(false)}
          >
            取消
          </button>
          <button
            type="button"
            className="next-btn next-btn-danger-solid"
            disabled={action.busy}
            onClick={() =>
              void action.run(async () => {
                await api.saveProject({ action: "delete", id: card.id });
                setEdited({});
                setGuard(null);
                await refresh();
                close();
              }, "delete")
            }
          >
            {action.operation === "delete" ? "删除中…" : "确认删除"}
          </button>
        </div>
      </NativeCardDialog>

      {/* 从微信原件中选择弹窗（原生 <dialog>.showModal()） */}
      <NativeCardDialog
        open={pickerOpen}
        title="从微信原件中选择"
        onClose={() => setPickerOpen(false)}
        wide
        dataFeature="CARD-06.04"
      >
        <p className="next-muted-xs mb-3">
          这些是微信采集时登记过的文件，仍留在微信自己的目录里，工作台只记住路径。勾选后加入本卡的「参考原件」。
        </p>
        <input
          type="search"
          className="next-field-input mb-3"
          placeholder="搜索文件名、会话或发送人"
          aria-label="搜索微信原件"
          value={pickerQuery}
          onChange={(event) => setPickerQuery(event.target.value)}
        />
        {!candidates ? (
          <p className="next-muted-xs">读取中…</p>
        ) : !visibleCandidates.length ? (
          <div className="grid gap-3 py-2">
            <p className="next-muted-xs">没有登记过的原件。先在「消息来源」里跑一次微信采集。</p>
            <div>
              <button
                type="button"
                className="next-btn next-btn-secondary next-btn-sm"
                onClick={() => {
                  setPickerOpen(false);
                  requestNavigate(() => {
                    window.location.hash = routeHash({ region: "settings", tab: "messages" });
                  });
                }}
              >
                前往设置「消息来源」
              </button>
            </div>
          </div>
        ) : (
          <div className="grid max-h-80 gap-2 overflow-auto">
            {visibleCandidates.map((row) => {
              const checked = picked.has(row.local_path);
              return (
                <label key={row.local_path} className="next-list-row cursor-pointer">
                  <input
                    type="checkbox"
                    checked={checked}
                    aria-label={row.filename}
                    onChange={(event) => {
                      const next = event.target.checked;
                      setPicked((previous) => {
                        const copy = new Set(previous);
                        if (next) copy.add(row.local_path);
                        else copy.delete(row.local_path);
                        return copy;
                      });
                    }}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-bold" title={row.filename}>
                      {row.filename}
                    </span>
                    <span className="next-muted-xs flex flex-wrap items-center gap-2 tabular-nums">
                      <span>
                        {row.chat}
                        {row.sender ? ` · ${row.sender}` : ""}
                        {row.time ? ` · ${row.time}` : ""}
                      </span>
                      {row.size_bytes != null && <span>{Math.max(1, Math.round(row.size_bytes / 1024))} KB</span>}
                      {!row.exists && <NextStatusBadge value="blocked" label="文件已不在本机" />}
                      {!!row.bound_cards.length && <NextStatusBadge value="done" label={`已挂 ${row.bound_cards.length} 张卡`} />}
                    </span>
                  </span>
                </label>
              );
            })}
          </div>
        )}
        {action.error && <Notice error>{action.error}</Notice>}
        <div className="mt-4 flex flex-wrap items-center justify-end gap-2">
          <span className="next-muted-xs mr-auto tabular-nums">已选 {picked.size} 份</span>
          {!picked.size && (
            <span id={pickerJoinReasonId} className="next-disabled-reason">
              勾选至少一份原件后可加入
            </span>
          )}
          <button type="button" className="next-btn next-btn-secondary" onClick={() => setPickerOpen(false)}>
            取消
          </button>
          <button
            type="button"
            className="next-btn next-btn-primary"
            disabled={action.busy || !picked.size}
            aria-describedby={!picked.size ? pickerJoinReasonId : undefined}
            onClick={() =>
              void action.run(async () => {
                await linkFiles(Array.from(picked).map((local_path) => ({ local_path })));
                setPicked(new Set());
                setPickerOpen(false);
              })
            }
          >
            加入本卡
          </button>
        </div>
      </NativeCardDialog>
    </div>
  );
}

registerNextPage("card", NextCardPage);
