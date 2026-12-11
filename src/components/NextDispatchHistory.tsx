import type { DispatchRecord, DispatchStatus } from "@/lib/apiTypes";
import { useEffect, useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { api } from "@/lib/api";
import { dateLabel, outcomeStates } from "@/lib/model";
import { useAction } from "./shared";

const CHANNEL_LABELS: Record<string, string> = {
  orca: "交给 Orca",
  local_cli: "本机运行",
  pachat: "Pachat",
  direct_chat: "直接对话",
  deeplink: "快捷链接",
  copy_pack: "任务包",
};

const DISPATCH_STATE_LABELS: Record<string, string> = {
  ...outcomeStates,
  launched: "已启动",
  manual: "手动派单",
  unknown: "待确认",
  working: "运行中",
  blocked: "受阻",
  waiting: "等待输入",
  expired: "授权已到期",
  coordinating: "协调中",
  awaiting_plan: "待确认方案",
  awaiting_review: "待验收",
};

function LogPre({ label, children }: { label: string; children: ReactNode }) {
  return (
    <pre tabIndex={0} aria-label={label} className="next-dp-log-pre">
      {children}
    </pre>
  );
}

function NextDispatchLog({ projectId, item }: { projectId: string; item: DispatchRecord }) {
  const [status, setStatus] = useState<DispatchStatus>();
  const action = useAction<"end">();

  function refresh() {
    void action.run(async () => {
      setStatus(undefined);
      setStatus(await api.dispatchStatus({ project_id: projectId, dispatch_id: item.id }));
    });
  }

  useEffect(refresh, [projectId, item.id, item.outcome?.state]);

  function endOrca() {
    void action.run(async () => {
      const result = await api.endOrcaDispatch({ project_id: projectId, dispatch_id: item.id });
      setStatus((previous) => ({ ...previous, state: result.state }));
    }, "end");
  }

  const stateText = action.busy
    ? "读取中…"
    : status
      ? DISPATCH_STATE_LABELS[status.state] || status.state
      : "未读取";

  return (
    <div data-feature="DISPATCH-04.02" className="next-dp-log-panel">
      <div className="flex flex-wrap items-center gap-2">
        <span className="next-dp-label">派单状态</span>
        <span role="status" className="next-muted-xs">
          {stateText}
        </span>
        <button
          type="button"
          className="next-btn next-btn-secondary next-btn-sm"
          disabled={action.busy}
          onClick={refresh}
        >
          刷新状态
        </button>
        {item.channel === "orca" && (status?.state === "launched" || status?.state === "unknown") && (
          <button
            type="button"
            className="next-btn next-btn-secondary next-btn-sm"
            disabled={action.busy}
            onClick={endOrca}
          >
            结束 Orca 派单
          </button>
        )}
      </div>

      {action.error && <div className="next-dp-notice-error">{action.error}</div>}
      {status?.warning && <div className="next-dp-notice-info">{status.warning}</div>}

      {item.outcome?.last_summary && (
        <div className="grid gap-1">
          <div className="next-dp-log-label">派单结论</div>
          <LogPre label="派单结论">{item.outcome.last_summary}</LogPre>
        </div>
      )}

      <div className="grid gap-1">
        <div className="next-dp-log-label">派单终稿</div>
        <LogPre label="派单终稿">{item.final_prompt || "暂无终稿"}</LogPre>
      </div>

      {item.generated_prompt && (
        <details className="next-disclosure">
          <summary className="next-disclosure-summary">
            <span>生成原稿</span>
            <ChevronDown className="next-disclosure-chevron size-4" aria-hidden="true" />
          </summary>
          <div className="next-disclosure-body">
            <LogPre label="派单生成稿">{item.generated_prompt}</LogPre>
          </div>
        </details>
      )}

      <details className="next-disclosure">
        <summary className="next-disclosure-summary">
          <span>详情</span>
          <ChevronDown className="next-disclosure-chevron size-4" aria-hidden="true" />
        </summary>
        <div className="next-disclosure-body">
          <p className="next-muted-xs tabular-nums [overflow-wrap:anywhere]">派单编号：{item.id}</p>
          {status?.orca_launch?.outcome?.handle && (
            <p className="next-muted-xs tabular-nums [overflow-wrap:anywhere]">
              Orca 会话：{status.orca_launch.outcome.handle}
            </p>
          )}
          {status?.orca_launch?.receipt?.detail && (
            <p className="next-muted-xs [overflow-wrap:anywhere]">{status.orca_launch.receipt.detail}</p>
          )}
          {!!item.recommended_agents?.length && (
            <p className="next-muted-xs">建议助手：{item.recommended_agents.join("、")}</p>
          )}
        </div>
      </details>
    </div>
  );
}

export function NextDispatchHistoryList({
  projectId,
  revision,
  onOpenDesk,
}: {
  projectId: string;
  revision: number;
  onOpenDesk: () => void;
}) {
  const [items, setItems] = useState<DispatchRecord[]>();
  const [selected, setSelected] = useState<string>();
  const [refreshCount, setRefreshCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    api
      .dispatchHistory({ project_id: projectId }, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) setItems(result.items);
      })
      .catch((reason) => {
        if (!controller.signal.aborted) setError(String(reason));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [projectId, revision, refreshCount]);

  return (
    <div className="next-dp-history-box">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="next-dp-label">派单记录</span>
        <button
          type="button"
          data-feature="DISPATCH-04.01"
          className="next-btn next-btn-secondary next-btn-sm"
          disabled={loading}
          onClick={() => setRefreshCount((value) => value + 1)}
        >
          {loading ? "读取中…" : "刷新历史"}
        </button>
      </div>

      {error && <div className="next-dp-notice-error">{`读取历史失败：${error}`}</div>}
      {loading && !items && <div className="next-dp-notice-info">正在读取派单历史…</div>}
      {!loading && items?.length === 0 && <div className="next-dp-notice-info">暂无派单记录</div>}

      {items?.map((item) => {
        const isOpen = selected === item.id;
        return (
          <article key={item.id} className="next-dp-history-item">
            <div className="next-dp-history-item-head">
              <div className="min-w-0">
                <div className="text-sm font-bold">
                  {CHANNEL_LABELS[item.channel] || item.channel || "未知渠道"}
                </div>
                <p className="next-muted-xs [overflow-wrap:anywhere]">
                  {[
                    dateLabel(item.timestamp),
                    item.group_name,
                    item.agents?.join("、"),
                    item.user_edited && "终稿已编辑",
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
              </div>
              <div className="next-dp-history-actions">
                {item.channel === "local_cli" && (
                  <button
                    type="button"
                    className="next-btn next-btn-secondary next-btn-sm"
                    onClick={onOpenDesk}
                  >
                    在工作台查看
                  </button>
                )}
                <button
                  type="button"
                  data-feature="DISPATCH-04.02"
                  className="next-btn next-btn-secondary next-btn-sm"
                  aria-expanded={isOpen}
                  onClick={() => setSelected(isOpen ? undefined : item.id)}
                >
                  {isOpen ? "收起派单日志" : "查看派单日志"}
                </button>
              </div>
            </div>
            {isOpen && <NextDispatchLog projectId={projectId} item={item} />}
          </article>
        );
      })}
    </div>
  );
}
