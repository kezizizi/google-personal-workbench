import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  BadgeCheck,
  Brain,
  CircleHelp,
  FileEdit,
  FlaskConical,
  GitBranch,
  MessageSquare,
  Play,
  RotateCcw,
  Send,
  Square,
  User,
  Wrench,
} from "lucide-react";
import { api } from "@/lib/api";
import type { AgentEvent, AgentRun } from "@/lib/apiTypes";
import {
  disabledSendReason,
  isDuplicateAssignmentPrompt,
  runStateLabels,
  type PendingRunAction,
} from "@/lib/dispatchDeskHelpers";
import type { Project } from "@/lib/model";
import { matchAssistantIcon } from "./NextBoardStatus";
import { Notice, useAction } from "./shared";

const fileActions: Record<string, string> = {
  write: "新建/覆盖",
  edit: "修改",
  add: "新增",
  update: "修改",
  delete: "删除",
};

const assignmentStates: Record<string, string> = {
  queued: "排队中",
  done: "已完成",
  failed: "失败",
  interrupted: "已中断",
  running: "运行中",
};

function ToggleDetails({
  closedLabel,
  openLabel,
  className,
  summaryClassName,
  children,
}: {
  closedLabel: string;
  openLabel: string;
  className?: string;
  summaryClassName?: string;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <details
      className={className}
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary className={summaryClassName}>{open ? openLabel : closedLabel}</summary>
      {children}
    </details>
  );
}

function EventRow({
  icon,
  label,
  tone,
  isQuestion,
  children,
  event,
}: {
  icon: ReactNode;
  label: string;
  tone?: "success" | "danger" | "attention" | "question";
  isQuestion?: boolean;
  children?: ReactNode;
  event: AgentEvent;
}) {
  return (
    <li
      data-kind={event.kind}
      className={`next-dispatch-event-row${isQuestion ? " is-question" : ""}`}
    >
      <span
        className={`next-dispatch-event-icon${tone ? ` is-${tone}` : ""}`}
        aria-hidden="true"
      >
        {icon}
      </span>
      <div className="min-w-0">
        <span className="next-dispatch-event-label">{label}</span>
        {children}
      </div>
    </li>
  );
}

function NextEventItem({
  event,
  openRun,
}: {
  event: AgentEvent;
  openRun?: (runId: string) => void;
}) {
  const size = 16;
  const openAssignment =
    event.run_id && openRun ? (
      <div className="next-dispatch-event-action">
        <button
          type="button"
          className="next-btn next-btn-secondary next-btn-sm"
          onClick={() => openRun(event.run_id!)}
        >
          查看分工时间线
        </button>
      </div>
    ) : null;

  switch (event.kind) {
    case "assignment_started":
      return (
        <EventRow
          event={event}
          icon={<GitBranch size={size} />}
          label={`启动分工 · ${event.agent || "助手"}`}
        >
          <p className="next-dispatch-event-text">{event.instruction}</p>
          {!!event.step_ids?.length && (
            <p className="next-dispatch-event-code">
              相关步骤：{event.step_ids.join("、")}
            </p>
          )}
          {openAssignment}
        </EventRow>
      );
    case "assignment_ended":
      return (
        <EventRow
          event={event}
          icon={<GitBranch size={size} />}
          tone={
            event.state === "done"
              ? "success"
              : event.state === "failed"
                ? "danger"
                : "attention"
          }
          label={`分工${assignmentStates[event.state || ""] || "结束"} · ${event.agent || "助手"}`}
        >
          {event.text && <p className="next-dispatch-event-text">{event.text}</p>}
          {openAssignment}
        </EventRow>
      );
    case "assignments_stopped":
      return (
        <EventRow
          event={event}
          icon={<Square size={size} />}
          tone="attention"
          label="分工已自动停止"
        >
          <p className="next-dispatch-event-text">{event.text}</p>
        </EventRow>
      );
    case "user_message":
      return (
        <EventRow
          event={event}
          icon={<User size={size} />}
          label={
            event.prompt
              ? "派单提示词"
              : event.queued
                ? "你追加的话 · 排队中"
                : "你"
          }
        >
          {event.prompt ? (
            <ToggleDetails
              closedLabel="展开提示词"
              openLabel="收起提示词"
              className="next-dispatch-event-details"
              summaryClassName="next-dispatch-event-summary"
            >
              <p className="next-dispatch-event-text">{event.text}</p>
            </ToggleDetails>
          ) : (
            <p className="next-dispatch-event-text">{event.text}</p>
          )}
        </EventRow>
      );
    case "thinking": {
      const preview = (event.text || "").trim().slice(0, 48);
      return (
        <EventRow event={event} icon={<Brain size={size} />} label="思考">
          <ToggleDetails
            closedLabel={preview ? `展开思考 · ${preview}` : "展开思考"}
            openLabel="收起思考"
            className="next-dispatch-event-details"
            summaryClassName="next-dispatch-event-summary"
          >
            <p className="next-dispatch-event-text">{event.text}</p>
          </ToggleDetails>
        </EventRow>
      );
    }
    case "message":
      return (
        <EventRow event={event} icon={<MessageSquare size={size} />} label="助手">
          <p className="next-dispatch-event-text">{event.text}</p>
        </EventRow>
      );
    case "tool_call":
      return event.summary || event.tool ? (
        <EventRow
          event={event}
          icon={<Wrench size={size} />}
          label={`调用工具 · ${event.tool || ""}`}
        >
          {event.summary && (
            <code className="next-dispatch-event-code" title={event.summary}>
              {event.summary}
            </code>
          )}
        </EventRow>
      ) : null;
    case "tool_result":
      return event.ok === false ? (
        <EventRow
          event={event}
          icon={<AlertTriangle size={size} />}
          tone="danger"
          label="工具返回失败"
        >
          <p className="next-dispatch-event-text">{event.text}</p>
        </EventRow>
      ) : null;
    case "file_change":
      return (
        <EventRow
          event={event}
          icon={<FileEdit size={size} />}
          label={`改动文件 · ${fileActions[event.action || ""] || event.action || "修改"}`}
        >
          <ul className="m-0 grid list-none gap-0.5 p-0">
            {(event.paths || []).map((path) => (
              <li key={path}>
                <code className="next-dispatch-event-code" title={path}>
                  {path}
                </code>
              </li>
            ))}
          </ul>
        </EventRow>
      );
    case "test":
      return (
        <EventRow
          event={event}
          icon={<FlaskConical size={size} />}
          tone={event.ok ? "success" : "danger"}
          label={`测试${event.ok ? "通过" : "未通过"}`}
        >
          {event.command && (
            <code className="next-dispatch-event-code" title={event.command}>
              {event.command}
            </code>
          )}
          {event.text && (
            <ToggleDetails
              closedLabel="展开输出"
              openLabel="收起输出"
              className="next-dispatch-event-details"
              summaryClassName="next-dispatch-event-summary"
            >
              <pre className="next-dispatch-event-pre">{event.text}</pre>
            </ToggleDetails>
          )}
        </EventRow>
      );
    case "question":
      return (
        <EventRow
          event={event}
          icon={<CircleHelp size={size} />}
          tone="question"
          isQuestion
          label="助手向你提问"
        >
          <p className="next-dispatch-event-text">{event.text}</p>
        </EventRow>
      );
    case "turn_ended":
      return (
        <EventRow
          event={event}
          icon={<BadgeCheck size={size} />}
          tone={event.interrupted ? "attention" : event.ok ? "success" : "danger"}
          label={event.interrupted ? "已中断" : event.ok ? "结论" : "本轮失败"}
        >
          {event.text && <p className="next-dispatch-event-text">{event.text}</p>}
        </EventRow>
      );
    case "queued":
      return (
        <EventRow
          event={event}
          icon={<AlertTriangle size={size} />}
          tone="attention"
          label="排队中"
        >
          <p className="next-dispatch-event-text">{event.text}</p>
        </EventRow>
      );
    case "error":
      return (
        <EventRow
          event={event}
          icon={<AlertTriangle size={size} />}
          tone="danger"
          label="错误"
        >
          <p className="next-dispatch-event-text">{event.text}</p>
        </EventRow>
      );
    default:
      return null;
  }
}

export function NextRunTimeline({
  run,
  card,
  archive,
  events,
  reload,
  openRun,
  openCard,
}: {
  run: AgentRun;
  card?: Project;
  archive: boolean;
  events: AgentEvent[];
  reload: () => Promise<void>;
  openRun?: (runId: string) => void;
  openCard: (cardId: string, dispatch?: boolean) => void;
}) {
  const [draft, setDraft] = useState("");
  const [pendingAction, setPendingAction] = useState<PendingRunAction>(null);
  const action = useAction();
  const endRef = useRef<HTMLDivElement>(null);
  const sendReasonId = useId();
  const busyReasonId = useId();

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [events.length]);

  const stateLabel = runStateLabels[run.state] || "状态未知";
  const canResume =
    run.state !== "running" &&
    run.state !== "queued" &&
    (!!run.native_session_id || !run.turn_index);
  const effectivePending = action.busy ? pendingAction || "send" : null;
  const sendReason = disabledSendReason(effectivePending, draft, run, canResume);
  const sendDisabled = Boolean(sendReason);
  const avatar = matchAssistantIcon(run.agent);

  const visibleEvents = events.filter(
    (event) => !isDuplicateAssignmentPrompt(run, event),
  );

  const runAction = (kind: Exclude<PendingRunAction, null>, task: () => Promise<void>) => {
    setPendingAction(kind);
    void action.run(async () => {
      try {
        await task();
      } finally {
        setPendingAction(null);
      }
    });
  };

  const send = () =>
    runAction("send", async () => {
      const text = draft.trim();
      if (!text) return;
      await api.messageRun(run.id, text);
      setDraft("");
      await reload();
    });

  return (
    <section
      className="next-dispatch-timeline-panel"
      aria-label={`${run.agent} 运行时间线`}
    >
      <header className="next-dispatch-timeline-head">
        <div className="next-dispatch-timeline-meta">
          {avatar && (
            <span className="next-dispatch-avatar" aria-hidden="true">
              <img
                src={avatar.src}
                alt=""
                className={avatar.boosted ? "is-boosted" : undefined}
              />
            </span>
          )}
          <h2 className="next-dispatch-run-title">{run.agent} · 本机运行</h2>
          <span className={`next-run-pill is-${run.state}`}>
            {stateLabel}
            {run.state === "queued" && run.queue_position
              ? ` · 第 ${run.queue_position} 位`
              : ""}
          </span>
          {run.isolated && <span className="next-dispatch-tag">隔离工作区</span>}
          {run.plan_mode && <span className="next-dispatch-tag">先出方案</span>}
          {run.role === "lead" && (
            <span className="next-dispatch-tag">
              主导 · {(run.team || []).join("、")}
            </span>
          )}
          {run.role === "assignment" && (
            <span className="next-dispatch-tag">分工</span>
          )}
        </div>

        <div className="next-dispatch-timeline-actions">
          {card && (
            <button
              type="button"
              data-feature="DISPATCH-05.01"
              className="next-btn next-btn-secondary next-btn-sm"
              onClick={() => openCard(card.id, !archive)}
            >
              <span>{archive ? "打开行动卡" : "回行动卡派单"}</span>
              <ArrowUpRight className="size-4" aria-hidden="true" />
            </button>
          )}
          {(run.state === "running" || run.state === "queued") && (
            <button
              type="button"
              data-feature="DISPATCH-05.04"
              className="next-btn next-btn-secondary next-btn-sm"
              disabled={action.busy}
              aria-describedby={action.busy ? busyReasonId : undefined}
              onClick={() =>
                runAction("interrupt", async () => {
                  await api.interruptRun(run.id);
                  await reload();
                })
              }
            >
              <Square className="size-3.5" aria-hidden="true" />
              <span>{run.state === "queued" ? "取消排队" : "中断"}</span>
            </button>
          )}
          {canResume && (
            <button
              type="button"
              data-feature="DISPATCH-05.04"
              className="next-btn next-btn-secondary next-btn-sm"
              disabled={action.busy}
              aria-describedby={action.busy ? busyReasonId : undefined}
              onClick={() =>
                runAction("resume", async () => {
                  await api.resumeRun(run.id);
                  await reload();
                })
              }
            >
              {run.state === "interrupted" ? (
                <Play className="size-3.5" aria-hidden="true" />
              ) : (
                <RotateCcw className="size-3.5" aria-hidden="true" />
              )}
              <span>
                {run.state === "interrupted"
                  ? run.restart_interrupted
                    ? "恢复会话"
                    : "继续"
                  : "再来一轮"}
              </span>
            </button>
          )}
          {action.busy && (
            <span id={busyReasonId} className="next-dispatch-disabled-reason">
              {pendingAction === "interrupt"
                ? "正在中断…"
                : pendingAction === "resume"
                  ? "正在恢复…"
                  : "正在发送…"}
            </span>
          )}
        </div>
      </header>

      {run.role === "assignment" && (
        <div className="next-dispatch-assignment-banner">
          <p className="next-dispatch-assignment-label">来自主导助手的分工指令</p>
          <p className="next-dispatch-event-text">{run.instruction}</p>
          {run.parent_run_id && openRun && (
            <button
              type="button"
              data-feature="DISPATCH-05.05"
              className="next-btn next-btn-secondary next-btn-sm"
              onClick={() => openRun(run.parent_run_id!)}
            >
              回到主导助手的时间线
            </button>
          )}
        </div>
      )}

      <ToggleDetails
        closedLabel="展开详情"
        openLabel="收起详情"
        className="next-dispatch-details"
        summaryClassName="next-dispatch-details-summary"
      >
        <div className="next-dispatch-details-grid">
          <div className="next-dispatch-details-row">
            <span className="next-dispatch-details-key">派单编号</span>
            <span className="next-dispatch-details-val">
              {run.dispatch_id || run.id}
            </span>
          </div>
          <div className="next-dispatch-details-row">
            <span className="next-dispatch-details-key">工作目录</span>
            <span className="next-dispatch-details-val" title={run.workspace_dir}>
              {run.workspace_dir}
            </span>
          </div>
          {run.native_session_id && (
            <div className="next-dispatch-details-row">
              <span className="next-dispatch-details-key">会话标识</span>
              <span className="next-dispatch-details-val">
                {run.native_session_id}
              </span>
            </div>
          )}
        </div>
      </ToggleDetails>

      {run.error && run.state !== "running" && <Notice error>{run.error}</Notice>}
      {action.error && <Notice error>{action.error}</Notice>}

      <ol
        data-feature="DISPATCH-05.05"
        aria-label="事件时间线"
        className="next-dispatch-events"
      >
        {visibleEvents.map((event) => (
          <NextEventItem key={event.seq} event={event} openRun={openRun} />
        ))}
        {!events.length && (
          <li className="py-3 text-sm text-ink-muted">等待助手的第一条事件…</li>
        )}
      </ol>
      <div ref={endRef} aria-hidden="true" />

      <form
        data-feature="DISPATCH-05.06"
        className="next-dispatch-composer"
        onSubmit={(event) => {
          event.preventDefault();
          void send();
        }}
      >
        {run.awaiting_answer && (
          <p className="next-dispatch-awaiting">
            助手在等你回答，回答后它会继续。
          </p>
        )}
        {run.pending_count > 0 && (
          <p className="next-dispatch-pending-note">
            有 {run.pending_count} 句话在排队，当前一轮结束后送达。
          </p>
        )}
        <textarea
          rows={2}
          aria-label="追加一句话"
          className="next-dispatch-textarea"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          placeholder={
            run.state === "running"
              ? run.awaiting_answer
                ? "回答助手的提问"
                : "给运行中的助手补一句话"
              : "发一句话让助手接着做"
          }
        />
        <div className="next-dispatch-composer-footer">
          {sendDisabled && (
            <span id={sendReasonId} className="next-dispatch-disabled-reason">
              {sendReason}
            </span>
          )}
          <button
            type="submit"
            className="next-btn next-btn-primary"
            disabled={sendDisabled}
            aria-describedby={sendDisabled ? sendReasonId : undefined}
          >
            <Send className="size-4" aria-hidden="true" />
            <span>{pendingAction === "send" && action.busy ? "发送中…" : "发送"}</span>
          </button>
        </div>
      </form>
    </section>
  );
}
