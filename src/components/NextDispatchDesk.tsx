import { useEffect, useState } from "react";
import { Archive, ArrowUpRight, ChevronDown, ChevronRight, Folder, Send } from "lucide-react";
import { useRuns } from "@/hooks/useRuns";
import {
  filterDispatchedWorkspaces,
  groupWorkspaces,
  orderRuns,
  runStateLabels,
} from "@/lib/dispatchDeskHelpers";
import { cardStates, closedCardStates } from "@/lib/model";
import type { DispatchPageProps } from "@/lib/pageRegistry";
import { registerNextPage } from "@/lib/pageSwitch";
import { matchAssistantIcon } from "./NextBoardStatus";
import { NextRunTimeline } from "./NextRunTimeline";
import { NextButton, NextEmpty } from "./next-ui";

export function NextDispatchDesk({
  projects,
  cardId,
  runId,
  open,
  openCard,
}: DispatchPageProps) {
  const [showArchive, setShowArchive] = useState(false);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [selectedRunId, setSelectedRunId] = useState(runId);

  const { runs, events, error, loaded, reload: reloadRuns } = useRuns(selectedRunId);
  const workspaces = groupWorkspaces(projects, runs);
  const requested = workspaces.get(cardId);
  // 地址带了卡片编号：该卡没有运行时要明说，不能回落到别的卡的运行上。
  // 运行列表读完且没出错才下结论，否则加载中会先闪一下错误的空状态。
  const settled = loaded && !error;
  const neverDispatched = settled && Boolean(cardId) && !!requested && requested.runs.length === 0;
  const unknownCard = settled && Boolean(cardId) && !requested;
  const archive = showArchive || (!!requested?.archived && requested.runs.length > 0);
  const visible = filterDispatchedWorkspaces(workspaces, archive);
  const requestedInView = requested?.archived === archive;
  const workspace = cardId && !requested?.runs.length
    ? undefined
    : (requestedInView && requested.runs.length > 0 ? requested : undefined) || visible[0];
  const currentRun =
    (runId ? workspace?.runs.find((run) => run.id === runId) : undefined) ||
    (!runId || !requestedInView ? orderRuns(workspace?.runs || [])[0] : undefined);
  const card = workspace?.card;
  const resolvedRunId = currentRun?.id || "";

  useEffect(() => {
    setSelectedRunId(resolvedRunId);
  }, [resolvedRunId]);

  function toggleArchive() {
    setShowArchive(!archive);
    if (archive && requested?.archived) open("");
  }

  const requestedCard = requested?.card;
  const requestedActiveCard =
    requestedCard && !closedCardStates.includes(requestedCard.status) ? requestedCard : undefined;
  const mismatchedRun = Boolean(runId && requestedInView && !currentRun);

  return (
    <section className="ui-dispatch-next" aria-label="派单工作台">
      <div className="next-dispatch-layout">
        <aside
          data-feature="DISPATCH-05.02"
          className="next-dispatch-sidebar"
          aria-label="工作区列表"
        >
          <div className="next-dispatch-sidebar-head">
            <h2 className="next-dispatch-pane-title">
              {archive ? "已归档工作区" : "已派单工作区"}
            </h2>
          </div>

          <div className="next-dispatch-workspace-list">
            {visible.map((item) => {
              const selected = workspace?.id === item.id;
              const isOpen = expanded[item.id] ?? selected;
              return (
                <div key={item.id} className="next-dispatch-workspace-item">
                  <div className="next-dispatch-ws-row">
                    <button
                      type="button"
                      aria-expanded={isOpen}
                      aria-current={selected ? "true" : undefined}
                      className={`next-dispatch-ws-trigger${selected ? " is-selected" : ""}`}
                      onClick={() => {
                        if (!selected || !isOpen) open(item.id);
                        setExpanded((previous) => ({
                          ...previous,
                          [item.id]: !selected || !isOpen,
                        }));
                      }}
                    >
                      {isOpen ? (
                        <ChevronDown className="size-4 shrink-0" aria-hidden="true" />
                      ) : (
                        <ChevronRight className="size-4 shrink-0" aria-hidden="true" />
                      )}
                      <Folder className="size-4 shrink-0" aria-hidden="true" />
                      <span
                        className="next-dispatch-ws-name"
                        title={item.card ? item.name : `${item.name}（${item.id}）`}
                      >
                        {item.name}
                      </span>
                      {archive && (
                        <span className="next-dispatch-ws-status">
                          {item.card ? cardStates[item.card.status] : "原卡已删除"}
                        </span>
                      )}
                    </button>
                  </div>

                  {archive && item.card && (
                    <div className="next-dispatch-archive-action">
                      <NextButton
                        data-feature="DISPATCH-05.01"
                        variant="secondary" size="sm"
                        onClick={() => openCard(item.card!.id, false)}
                      >
                        <span>打开行动卡</span>
                        <ArrowUpRight className="size-3.5" aria-hidden="true" />
                      </NextButton>
                    </div>
                  )}

                  {isOpen && (
                    <div
                      className="next-dispatch-runs"
                      aria-label={`${item.name}的运行`}
                    >
                      {orderRuns(item.runs).map((run) => {
                        const runSelected = currentRun?.id === run.id;
                        const avatar = matchAssistantIcon(run.agent);
                        const stateLabel = runStateLabels[run.state] || "状态未知";
                        return (
                          <button
                            key={run.id}
                            type="button"
                            aria-pressed={runSelected}
                            className={`next-dispatch-run-btn${run.role === "assignment" ? " is-assignment" : ""}${runSelected ? " is-selected" : ""}`}
                            onClick={() => open(item.id, run.id)}
                          >
                            <span className="next-dispatch-run-agent">
                              {avatar && (
                                <span className="next-dispatch-avatar" aria-hidden="true">
                                  <img
                                    src={avatar.src}
                                    alt=""
                                    className={avatar.boosted ? "is-boosted" : undefined}
                                  />
                                </span>
                              )}
                              <span>{run.agent}</span>
                              <span className="next-dispatch-run-role">
                                {run.role === "lead"
                                  ? "本机运行 · 主导"
                                  : run.role === "assignment"
                                    ? "分工"
                                    : "本机运行"}
                              </span>
                            </span>
                            <span className={`next-run-pill is-${run.state}`}>
                              {stateLabel}
                              {run.state === "queued" && run.queue_position
                                ? ` · 第 ${run.queue_position} 位`
                                : ""}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>
              );
            })}

            {!visible.length && (
              <NextEmpty variant="plain">
                {archive ? "暂无已归档的派单记录" : "暂无已派单的行动卡"}
              </NextEmpty>
            )}
          </div>

          <footer className="next-dispatch-sidebar-footer">
            <NextButton
              data-feature="DISPATCH-05.03"
              aria-pressed={archive}
              variant="secondary" size="sm"
              onClick={toggleArchive}
            >
              <Archive className="size-4" aria-hidden="true" />
              <span>{archive ? "返回工作区" : "已归档工作区"}</span>
            </NextButton>
          </footer>
        </aside>

        {currentRun ? (
          <NextRunTimeline
            key={currentRun.id}
            run={currentRun}
            card={card}
            archive={archive}
            events={events}
            reload={reloadRuns}
            openRun={(id) => open(currentRun.card_id, id)}
            openCard={openCard}
          />
        ) : (
          <NextEmpty
            variant="panel"
            aria-label="运行时间线空状态"
            title={!loaded
              ? "正在读取派单记录…"
              : error
                ? "读取运行记录失败"
                : neverDispatched
                  ? "这张卡还没有派单"
                  : unknownCard
                    ? "没有找到这张行动卡"
                : mismatchedRun
                  ? "未找到对应的运行记录"
                  : archive
                    ? "没有可查看的已归档运行"
                    : "还没有运行中的派单"}
            description={!loaded
              ? ""
              : error
                ? error
                : neverDispatched
                  ? "在行动卡里写好任务并选择助手后派单，运行记录会出现在这里。"
                  : unknownCard
                    ? "这张行动卡可能已被删除，请回看板重新选择。"
                : mismatchedRun
                  ? "当前行动卡下不存在该运行记录，请从左侧工作区列表重新选择。"
                  : archive
                    ? "已归档行动卡的派单记录会保留在这里，方便随时回看。"
                    : "左侧只列出已经派过单的行动卡。从行动卡发起派单后，助手的实时进度与对话时间线会显示在这里。"}
            action={
              loaded && !error && (neverDispatched || (!archive && !mismatchedRun)) &&
              (requestedActiveCard ? (
                <NextButton
                  data-feature="DISPATCH-05.01"
                  variant="primary"
                  onClick={() => openCard(requestedActiveCard.id, true)}
                >
                  <Send className="size-4" aria-hidden="true" />
                  <span>去行动卡派单</span>
                </NextButton>
              ) : neverDispatched && requestedCard ? (
                <NextButton
                  data-feature="DISPATCH-05.01"
                  variant="primary"
                  onClick={() => openCard(requestedCard.id, false)}
                >
                  <ArrowUpRight className="size-4" aria-hidden="true" />
                  <span>打开行动卡</span>
                </NextButton>
              ) : (
                <NextButton
                  data-feature="DISPATCH-05.01"
                  variant="primary"
                  onClick={() => {
                    location.hash = "#/";
                  }}
                >
                  <Send className="size-4" aria-hidden="true" />
                  <span>去看板选择行动卡</span>
                </NextButton>
              ))
            }
          />
        )}
      </div>
    </section>
  );
}

registerNextPage("dispatch", NextDispatchDesk);
