import { useCallback, useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { ArrowDown, ArrowUp, Check, ChevronDown, CircleAlert, Pin, PinOff, Plus, User } from "lucide-react";
import type { BoardPageProps } from "@/lib/pageRegistry";
import { registerNextPage } from "@/lib/pageSwitch";
import type { Project } from "@/lib/model";
import {
  filterAndGroupBoardCards,
  isClosedCard,
  nextCategoryColorVar,
  nextGreeting,
  pendingSummaryData,
} from "@/lib/nextBoardHelpers";
import { NextBoardToast, type NextToastMessage } from "./NextBoardDialogs";
import { AssistantAvatarStack, matchAssistantIcon, NextStatusBadge } from "./NextBoardStatus";
import type { SectionKind } from "./BoardDrag";

function StepOwnerBadge({ owner, agents }: { owner?: "human" | "agent"; agents?: string[] }) {
  if (owner === "agent" && agents?.length) {
    const matched = agents.map((a) => matchAssistantIcon(a)).find(Boolean);
    if (matched) {
      return (
        <span className="next-avatar-circle" title={matched.label}>
          <img src={matched.src} alt={matched.label} className={matched.boosted ? "is-boosted" : undefined} />
        </span>
      );
    }
  }
  return <User className="size-3.5 shrink-0" aria-hidden="true" />;
}

export function NextBoardPage({
  overview,
  pins,
  ongoingOrdering,
  category,
  setCategory,
  status,
  search,
  openCard,
  pinCard,
  unpinCard,
  completeCard,
  openCreate,
  openCategoryOverlay,
  activeDrag,
  beginDrag,
  onMoveCard,
}: BoardPageProps) {
  const [toast, setToast] = useState<NextToastMessage>();
  const [moreOpen, setMoreOpen] = useState(false);
  const [hasOverflowRight, setHasOverflowRight] = useState(false);
  const scrollRef = useRef<HTMLElement>(null);
  const moreWrapRef = useRef<HTMLDivElement>(null);

  const showToast = useCallback((text: string, tone: "default" | "danger" = "default") => {
    setToast({ id: Date.now() + Math.random(), text, tone });
  }, []);

  const updateScrollFade = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    setHasOverflowRight(el.scrollWidth - el.clientWidth - el.scrollLeft > 4);
  }, []);

  useEffect(() => {
    updateScrollFade();
    const el = scrollRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(updateScrollFade);
    ro.observe(el);
    return () => ro.disconnect();
  }, [overview.categories.length, updateScrollFade]);

  useEffect(() => {
    if (!moreOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      if (moreWrapRef.current && !moreWrapRef.current.contains(event.target as Node)) {
        setMoreOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMoreOpen(false);
    };
    window.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [moreOpen]);

  const { activePins, ongoingList } = filterAndGroupBoardCards({
    projects: overview.projects,
    categories: overview.categories,
    pins,
    ongoingOrdering,
    category,
    status,
    query: search,
  });

  const pinIds = activePins.map((card) => card.id);
  const ongoingIds = ongoingList.map((card) => card.id);
  const canDropToPins = !!activeDrag && activeDrag.payload.kind !== "pins";
  const isPinsHot = canDropToPins && activeDrag?.overPins;

  const greeting = nextGreeting(new Date().getHours());
  const pending = pendingSummaryData(overview.projects, overview.candidate_count);

  const dragCardProps = (kind: SectionKind, ids: string[], card: Project, index: number) => ({
    "data-drop-card": `${kind}:${index}`,
    onPointerDown: (event: ReactPointerEvent<HTMLElement>) => beginDrag({ kind, index, card, ids }, event),
  });

  const handlePin = (card: Project) => {
    if (pins.includes(card.id)) {
      showToast("该行动卡已在此刻聚焦");
      return;
    }
    if (pins.length >= 3) {
      showToast("此刻聚焦最多置顶 3 张卡片，请先取消一张", "danger");
      return;
    }
    pinCard(card.id);
    showToast("已置顶到此刻聚焦");
  };

  const handleUnpin = (card: Project) => {
    unpinCard(card.id);
    showToast("已取消置顶");
  };

  const handleComplete = (card: Project) => {
    completeCard(card);
    showToast("已标记完成");
  };

  const categoryById = new Map(overview.categories.map((item, idx) => [item.id, { item, idx }]));

  const renderCategoryOptions = (closeMenu?: () => void) => (
    <>
      <button
        type="button"
        className={closeMenu ? "next-cat-more-item" : "next-cat-pill"}
        aria-pressed={category === "@all"}
        onClick={() => {
          setCategory("@all");
          closeMenu?.();
        }}
      >
        全部
      </button>
      {overview.categories.map((item, idx) => (
        <button
          key={item.id}
          type="button"
          className={closeMenu ? "next-cat-more-item" : "next-cat-pill"}
          aria-pressed={category === item.id}
          onClick={() => {
            setCategory(item.id);
            closeMenu?.();
          }}
        >
          <span
            className="next-cat-dot"
            style={{ backgroundColor: nextCategoryColorVar(item.color, idx) }}
            aria-hidden="true"
          />
          <span>{item.name}</span>
        </button>
      ))}
      <button
        type="button"
        className={closeMenu ? "next-cat-more-item" : "next-cat-pill"}
        aria-pressed={category === "@none"}
        onClick={() => {
          setCategory("@none");
          closeMenu?.();
        }}
      >
        未分类
      </button>
      <button
        type="button"
        className={closeMenu ? "next-cat-more-item" : "next-cat-pill"}
        aria-pressed={category === "@done"}
        onClick={() => {
          setCategory("@done");
          closeMenu?.();
        }}
      >
        已完成
      </button>
    </>
  );

  return (
    <div className="ui-board-next">
      <section className="next-pending-summary" aria-label="待处理摘要">
        {pending.total > 0 ? (
          <span>
            {greeting}有{" "}
            <a href="#/inbox" className="next-pending-count-link tabular-nums">
              {pending.total} 件事
            </a>{" "}
            等你：{pending.parts.join("，")}。
          </span>
        ) : (
          <span>{greeting}今天没有等你的事。</span>
        )}
      </section>

      <div className="next-cat-bar-wrap">
        <div className={`next-cat-bar-scroll-wrap ${hasOverflowRight ? "has-overflow-right" : ""}`}>
          <nav
            ref={scrollRef}
            className="next-cat-bar-scroll"
            aria-label="卡片分类"
            data-feature="BOARD-01.01"
            onScroll={updateScrollFade}
          >
            {renderCategoryOptions()}
          </nav>
        </div>

        {hasOverflowRight && (
          <div ref={moreWrapRef} className="next-cat-more-wrap">
            <button
              type="button"
              className="next-btn next-btn-secondary next-btn-sm"
              aria-expanded={moreOpen}
              aria-haspopup="true"
              onClick={() => setMoreOpen((open) => !open)}
            >
              <span>更多</span>
              <ChevronDown className="size-3.5" aria-hidden="true" />
            </button>
            {moreOpen && (
              <div className="next-cat-more-popover" role="group" aria-label="全部分类">
                {renderCategoryOptions(() => setMoreOpen(false))}
              </div>
            )}
          </div>
        )}

        <button
          type="button"
          data-feature="BOARD-04.01"
          className="next-btn next-btn-ghost next-btn-sm"
          onClick={openCategoryOverlay}
        >
          <Plus className="size-3.5" aria-hidden="true" />
          <span>管理分类</span>
        </button>
      </div>

      {category !== "@done" && (
        <section
          data-drop-zone="pins"
          data-feature="BOARD-05.01"
          aria-labelledby="next-focus-heading"
          className={`next-board-section ${canDropToPins ? "is-drop-ready" : ""} ${isPinsHot ? "is-drop-hot" : ""}`}
        >
          <div className="next-section-head">
            <h2 id="next-focus-heading" className="next-section-heading">
              此刻聚焦
            </h2>
            {canDropToPins ? (
              <span className="next-count-meta">松手置顶到此刻聚焦</span>
            ) : (
              activePins.length > 0 && (
                <span className="next-count-meta tabular-nums">已置顶 {activePins.length} / 3</span>
              )
            )}
          </div>

          {activePins.length > 0 ? (
            <div className="next-focus-grid">
              {activePins.map((card, index) => {
                const catEntry = categoryById.get(card.category);
                const nodes = card.action_graph?.nodes || [];
                const step =
                  nodes.find((node) => node.status === "in_progress") ||
                  nodes.find((node) => node.status !== "done");
                const blocker = step?.blocker || card.blockers?.[0];
                const agents = nodes.flatMap((node) => node.agents || []);
                const isDragging = activeDrag?.payload.card.id === card.id;
                const isOver =
                  activeDrag?.overCard?.kind === "pins" &&
                  activeDrag.overCard.index === index &&
                  !isDragging;

                return (
                  <article
                    key={card.id}
                    data-feature="BOARD-05.03"
                    {...dragCardProps("pins", pinIds, card, index)}
                    className={`next-surface-card ${isDragging ? "is-dragging" : ""} ${isOver ? "is-drop-over" : ""}`}
                  >
                    <div className="next-card-top-row">
                      <span className="next-cat-tag">
                        <span
                          className="next-cat-dot"
                          style={{
                            backgroundColor: nextCategoryColorVar(
                              catEntry?.item.color,
                              catEntry?.idx ?? 0,
                            ),
                          }}
                          aria-hidden="true"
                        />
                        <span>{catEntry?.item.name || "未分类"}</span>
                      </span>

                      <div className="next-card-top-actions">
                        <NextStatusBadge value={card.status} />
                        <button
                          type="button"
                          data-feature="BOARD-06.01"
                          className="next-btn next-btn-ghost next-btn-icon"
                          aria-label={`标记完成 ${card.name}`}
                          title="标记完成"
                          onClick={() => handleComplete(card)}
                        >
                          <Check className="size-4" aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          data-feature="BOARD-05.02"
                          className="next-btn next-btn-secondary next-btn-sm"
                          aria-label={`取消置顶 ${card.name}`}
                          onClick={() => handleUnpin(card)}
                        >
                          <PinOff className="size-3.5" aria-hidden="true" />
                          <span>取消置顶</span>
                        </button>
                        {onMoveCard && activePins.length > 1 && (
                          <>
                            <button
                              type="button"
                              className="next-btn next-btn-ghost next-btn-icon"
                              aria-label={`上移 ${card.name}`}
                              title="上移"
                              disabled={index === 0}
                              onClick={() => onMoveCard("pins", pinIds, index, index - 1)}
                            >
                              <ArrowUp className="size-3.5" aria-hidden="true" />
                            </button>
                            <button
                              type="button"
                              className="next-btn next-btn-ghost next-btn-icon"
                              aria-label={`下移 ${card.name}`}
                              title="下移"
                              disabled={index === activePins.length - 1}
                              onClick={() => onMoveCard("pins", pinIds, index, index + 1)}
                            >
                              <ArrowDown className="size-3.5" aria-hidden="true" />
                            </button>
                          </>
                        )}
                      </div>
                    </div>

                    <h3 className="next-card-title">{card.name}</h3>

                    <div className="next-card-step-box">
                      <span className="next-card-step-main">
                        <StepOwnerBadge owner={step?.owner} agents={step?.agents} />
                        <span className="next-card-step-text">
                          {step
                            ? `${step.owner === "human" ? "人" : step.agents?.join("、") || "助手"} · ${step.text}`
                            : card.next_actions?.[0] || "尚未安排下一步"}
                        </span>
                      </span>
                      {step && (
                        <span className="next-count-meta tabular-nums">
                          第 {nodes.indexOf(step) + 1}/{nodes.length} 步
                        </span>
                      )}
                    </div>

                    {blocker && (
                      <div className="next-card-blocker-box">
                        <CircleAlert className="size-4 shrink-0" aria-hidden="true" />
                        <span>卡点 · {blocker}</span>
                      </div>
                    )}

                    <div className="next-card-footer-row">
                      <AssistantAvatarStack agents={agents} />
                      <button
                        type="button"
                        data-feature="BOARD-05.04"
                        className="next-btn next-btn-primary next-btn-sm"
                        style={{ marginLeft: "auto" }}
                        onClick={() => openCard(card.id)}
                      >
                        打开
                      </button>
                    </div>
                  </article>
                );
              })}
            </div>
          ) : (
            <div className="next-empty-card">
              <p className="next-empty-text">
                {status || search
                  ? "没有符合筛选条件的置顶卡。"
                  : "暂无置顶卡片，可点击下方卡片的置顶按钮或拖入此处。"}
              </p>
              {!overview.projects.length && (
                <button
                  type="button"
                  data-feature="BOARD-03.01"
                  className="next-btn next-btn-primary next-btn-sm"
                  onClick={() => openCreate("card")}
                >
                  <Plus className="size-4" aria-hidden="true" />
                  <span>新建</span>
                </button>
              )}
            </div>
          )}
        </section>
      )}

      <section className="next-board-section" aria-labelledby="next-ongoing-heading">
        <div className="next-section-head">
          <h2 id="next-ongoing-heading" className="next-section-heading">
            {category === "@done" ? "已完成及归档" : "持续推进"}
          </h2>
          {ongoingList.length > 0 && (
            <span className="next-count-meta tabular-nums">{ongoingList.length} 张</span>
          )}
        </div>

        {!ongoingList.length ? (
          <p className="next-empty-text">
            {search || status ? "没有符合筛选条件的行动卡。" : "暂无行动卡。"}
          </p>
        ) : (
          <div className="next-ongoing-grid">
            {ongoingList.map((card, index) => {
              const catEntry = categoryById.get(card.category);
              const closed = isClosedCard(card);
              const nodes = card.action_graph?.nodes || [];
              const doneNodes = nodes.filter((node) => node.status === "done").length;
              const isDragging = activeDrag?.payload.card.id === card.id;
              const isOver =
                activeDrag?.overCard?.kind === "ongoing" &&
                activeDrag.overCard.index === index &&
                !isDragging;

              return (
                <article
                  key={card.id}
                  data-feature="BOARD-06.02"
                  {...dragCardProps("ongoing", ongoingIds, card, index)}
                  className={`next-surface-card ${isDragging ? "is-dragging" : ""} ${isOver ? "is-drop-over" : ""}`}
                >
                  <div className="next-card-top-row">
                    <span className="next-cat-tag">
                      <span
                        className="next-cat-dot"
                        style={{
                          backgroundColor: nextCategoryColorVar(
                            catEntry?.item.color,
                            catEntry?.idx ?? 0,
                          ),
                        }}
                        aria-hidden="true"
                      />
                      <span>{catEntry?.item.name || "未分类"}</span>
                    </span>

                    <div className="next-card-top-actions">
                      <NextStatusBadge value={card.status} />
                      {!closed && (
                        <>
                          <button
                            type="button"
                            data-feature="BOARD-06.01"
                            className="next-btn next-btn-ghost next-btn-icon"
                            aria-label={`标记完成 ${card.name}`}
                            title="标记完成"
                            onClick={() => handleComplete(card)}
                          >
                            <Check className="size-4" aria-hidden="true" />
                          </button>
                          <button
                            type="button"
                            data-feature="BOARD-05.01"
                            className="next-btn next-btn-ghost next-btn-icon"
                            aria-label={`置顶 ${card.name}`}
                            title="置顶到此聚焦"
                            onClick={() => handlePin(card)}
                          >
                            <Pin className="size-4" aria-hidden="true" />
                          </button>
                          {onMoveCard && ongoingList.length > 1 && (
                            <>
                              <button
                                type="button"
                                className="next-btn next-btn-ghost next-btn-icon"
                                aria-label={`上移 ${card.name}`}
                                title="上移"
                                disabled={index === 0}
                                onClick={() => onMoveCard("ongoing", ongoingIds, index, index - 1)}
                              >
                                <ArrowUp className="size-3.5" aria-hidden="true" />
                              </button>
                              <button
                                type="button"
                                className="next-btn next-btn-ghost next-btn-icon"
                                aria-label={`下移 ${card.name}`}
                                title="下移"
                                disabled={index === ongoingList.length - 1}
                                onClick={() => onMoveCard("ongoing", ongoingIds, index, index + 1)}
                              >
                                <ArrowDown className="size-3.5" aria-hidden="true" />
                              </button>
                            </>
                          )}
                        </>
                      )}
                    </div>
                  </div>

                  <h3 className="next-card-title">{card.name}</h3>

                  {card.goal && <p className="next-card-goal">{card.goal}</p>}

                  <div className="next-card-footer-row">
                    <span className="next-card-signal tabular-nums">
                      {card.blockers?.length ? (
                        <span className="next-card-signal-danger">{card.blockers.length} 卡点</span>
                      ) : nodes.length > 0 ? (
                        `${doneNodes}/${nodes.length} 步`
                      ) : null}
                    </span>
                    <button
                      type="button"
                      data-feature="BOARD-06.03"
                      className="next-btn next-btn-secondary next-btn-sm"
                      onClick={() => openCard(card.id)}
                    >
                      打开
                    </button>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      <NextBoardToast toast={toast} onDismiss={() => setToast(undefined)} />
    </div>
  );
}

registerNextPage("board", NextBoardPage);
