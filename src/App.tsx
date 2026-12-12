import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ArrowLeft, BookOpen, CalendarDays, CheckCircle2, Inbox as InboxIcon, Layers, LayoutGrid, Leaf, Plus, Search, Send, Settings, Sparkles } from "lucide-react";
import { api } from "@/lib/api";
import { CategoryIcon } from "@/lib/icons";
import { cardStates, closedCardStates as closedStates, type Project } from "@/lib/model";
import type { Overlay } from "@/lib/overlays";
import {
  resolvePageComponent,
  type BoardPageProps,
  type CalendarPageProps,
  type CardPageProps,
  type DispatchPageProps,
  type InboxPageProps,
  type SettingsPageProps,
  type ShellPageProps,
} from "@/lib/pageRegistry";
import { LeaveGuardContext, type LeaveGuardConfig } from "@/lib/leaveGuard";
import { readPageVersions, resolvePageVersion, subscribePageVersions } from "@/lib/pageSwitch";
import { parseRoute, routeHash, type Region } from "@/lib/routes";
import { cn } from "@/lib/utils";
import { WorkbenchOverlays } from "@/components/WorkbenchOverlays";
import { useWorkbench } from "@/hooks/useWorkbench";
import { Board } from "@/components/Board";
import { CalendarWeek } from "@/components/CalendarWeek";
import { DragOverlay, useBoardDrag } from "@/components/BoardDrag";
import { CardWorkspace } from "@/components/CardWorkspace";
import { DispatchDesk } from "@/components/DispatchDesk";
import { InboxQueue } from "@/components/InboxQueue";
import { ImportPanel } from "@/components/ImportPanel";
import { SettingsPanel } from "@/components/SettingsPanels";
import "@/components/NextShell";
import "@/components/NextBoard";
import "@/components/NextDispatchDesk";
import "@/components/NextCardPage";
import "@/components/NextSettings";
import "@/components/NextCalendar";
import "@/components/NextInbox";
import { NextButton } from "@/components/next-ui";
import { Button, Input, Select, Tooltip, useToast } from "@/components/ui";
import { Notice } from "@/components/shared";

const regionNav: { region: Region; label: string; icon: typeof LayoutGrid }[] = [
  { region: "board", label: "看板", icon: LayoutGrid }, { region: "calendar", label: "日历", icon: CalendarDays },
  { region: "inbox", label: "收件箱", icon: InboxIcon }, { region: "dispatch", label: "派单", icon: Send },
  { region: "settings", label: "设置", icon: Settings },
];
const regionTitles = Object.fromEntries(regionNav.map(item => [item.region, item.label])) as Record<Region, string>;
const filterPillClass = (active: boolean) => cn("border", active ? "border-transparent bg-fill font-semibold" : "border-hairline bg-card text-ink-secondary");

function LegacyShell({
  title, back, headerActions, activeRegion, cardId, candidateCount, openTool, error, loading, refresh, children,
}: ShellPageProps) {
  return <div className="min-h-dvh md:grid md:grid-cols-shell">
    <aside className="md:sticky md:top-0 md:flex md:h-dvh md:flex-col md:gap-4 md:border-r md:border-hairline md:px-3 md:py-4">
      <a href="#/" className="hidden items-center gap-2 rounded-sm px-2 py-1 text-md font-semibold md:flex">
        <Leaf className="size-5 text-primary" />个人工作台
      </a>
      <nav aria-label="工作台区域" className="fixed inset-x-0 bottom-0 z-40 grid h-tabbar grid-cols-5 border-t border-hairline bg-card md:static md:flex md:h-auto md:flex-col md:gap-0.5 md:border-0 md:bg-transparent">
        {regionNav.map(({ region, label, icon: Icon }) => {
          const active = activeRegion === region;
          return <a key={region} href={region === "board" ? "#/" : `#/${region}`} aria-current={active && !cardId ? "page" : undefined}
            className={cn("relative flex flex-col items-center justify-center gap-0.5 text-xs text-ink-muted md:flex-row md:justify-start md:gap-2 md:rounded-sm md:px-2 md:py-1.5 md:text-sm md:text-ink-secondary md:hover:bg-fill",
              active && "text-primary md:bg-fill md:font-semibold md:text-foreground")}>
            <Icon className="size-5 md:size-4" />{label}
            {region === "inbox" && !!candidateCount && <span className="absolute right-1/4 top-2 min-w-4 rounded-full bg-primary px-1 text-center text-xs leading-4 text-primary-foreground md:static md:ml-auto md:bg-transparent md:px-0 md:text-ink-muted">
              {candidateCount}</span>}
          </a>;
        })}
      </nav>
    </aside>
    <div className="min-w-0 pb-tabbar md:pb-0">
      <PageHeader title={title} back={back} openTool={openTool}>{headerActions}</PageHeader>
      <main className="mx-auto grid max-w-page gap-4 px-4 pb-8 pt-5 md:px-8">
        {error && <div className="flex flex-wrap items-center gap-2"><Notice error>{error}</Notice><Button variant="secondary" onClick={() => void refresh()}>重新连接</Button></div>}
        {loading && !error && <Notice>正在读取工作台…</Notice>}
        {children}
      </main>
    </div>
  </div>;
}

function LegacyBoardPage({
  overview, pins, ordering, ongoingOrdering, category, setCategory, status, search,
  openCard, pinCard, unpinCard, completeCard, openCreate, openCategoryOverlay, activeDrag, beginDrag,
}: BoardPageProps) {
  return <div className="grid gap-4">
    <nav className="flex flex-wrap items-center gap-1.5" aria-label="卡片分类" data-feature="BOARD-01.01">
      <Button aria-pressed={category === "@all"} variant="ghost" size="sm" className={filterPillClass(category === "@all")} onClick={() => setCategory("@all")}>
        <Layers className="size-3.5" />全部
      </Button>
      {overview.categories.map(item => <Button key={item.id} aria-pressed={category === item.id} variant="ghost" size="sm"
        className={filterPillClass(category === item.id)} onClick={() => setCategory(item.id)}>
        <CategoryIcon icon={item.icon} categoryId={item.id} />{item.name}
      </Button>)}
      <Button aria-pressed={category === "@none"} variant="ghost" size="sm" className={filterPillClass(category === "@none")} onClick={() => setCategory("@none")}>
        <CategoryIcon categoryId="" />未分类
      </Button>
      <Button aria-pressed={category === "@done"} variant="ghost" size="sm" className={filterPillClass(category === "@done")} onClick={() => setCategory("@done")}>
        <CheckCircle2 className="size-3.5" />已完成
      </Button>
      <Button data-feature="BOARD-04.01" variant="ghost" size="sm" className="text-ink-muted" onClick={openCategoryOverlay}><Plus className="size-3.5" />分类</Button>
    </nav>
    <Board overview={overview} pins={pins} ordering={ordering} ongoingOrdering={ongoingOrdering} category={category} status={status} query={search} open={openCard}
      pin={pinCard} unpin={unpinCard} complete={card => void completeCard(card)}
      newCard={() => openCreate("card")} activeDrag={activeDrag} beginDrag={beginDrag} />
  </div>;
}

function LegacyCardPage({
  card, overview, openDesk, selectedAssistantKeys, dispatchFirst, calendarRevision, dispatchRevision,
  openCalendarEntry, refresh, refreshDispatch, close, pinned, pinDisabled, onPin,
}: CardPageProps) {
  return card ? <CardWorkspace key={card.id} card={card} overview={overview} openDesk={openDesk}
    selectedAssistantKeys={selectedAssistantKeys} dispatchFirst={dispatchFirst}
    calendarRevision={calendarRevision} dispatchRevision={dispatchRevision}
    openCalendarEntry={openCalendarEntry} refresh={refresh} refreshDispatch={refreshDispatch}
    close={close} pinned={pinned} pinDisabled={pinDisabled} onPin={onPin} />
    : <Notice error>当前行动卡不存在或已移除。</Notice>;
}

function LegacyDispatchPage({ projects, cardId, runId, open, openCard }: DispatchPageProps) {
  return <div className="grid gap-5">
    <DispatchDesk projects={projects} cardId={cardId} runId={runId} open={open} openCard={openCard} />
  </div>;
}

function LegacyCalendarPage(props: CalendarPageProps) {
  return <CalendarWeek {...props} />;
}

function LegacyInboxPage({ overview, setup, candidateMessage, setCandidateMessage, refresh, openCard, openEntry, openSettings }: InboxPageProps) {
  return <div className="grid items-start gap-5 lg:grid-cols-aside">
    <section className="surface-panel grid min-w-0 gap-4" aria-label="候选卡" id="inbox-candidates">
      <h2 className="section-title">待我处理{overview.candidate_count ? ` · ${overview.candidate_count}` : ""}</h2>
      <InboxQueue overview={overview} message={candidateMessage} refresh={refresh} openCard={openCard} openEntry={openEntry} />
    </section>
    <section className="surface-panel grid min-w-0 gap-4" aria-label="智能导入">
      <h2 className="section-title">智能导入</h2>
      <ImportPanel overview={overview} setup={setup} refresh={refresh} openSettings={openSettings}
        openCandidates={message => {
          setCandidateMessage(message || "");
          document.getElementById("inbox-candidates")?.scrollIntoView({ block: "start", behavior: "smooth" });
        }} />
    </section>
  </div>;
}

function LegacySettingsPage({ setup, refresh, tab }: SettingsPageProps) {
  return <div className="grid max-w-narrow gap-4">
    <section className="surface-panel min-w-0" aria-label="设置">
      <SettingsPanel key={tab || ""} setup={setup} refresh={refresh} initial={tab || "messages"} />
    </section>
  </div>;
}
function useLocalOrder(key: string) {
  const [order, setOrder] = useState<string[]>(() => {
    try {
      const value: unknown = JSON.parse(localStorage.getItem(key) || "[]");
      return Array.isArray(value) ? value.filter((id): id is string => typeof id === "string") : [];
    } catch { return []; }
  });
  useEffect(() => { try { localStorage.setItem(key, JSON.stringify(order)); } catch { /* Storage can be disabled. */ } }, [key, order]);
  return [order, setOrder] as const;
}

/** 页面顶栏：左侧区域标题（或返回），右侧本区域的操作与随处可开的简报、助手。 */
function PageHeader({ title, back, children, openTool }: { title?: string; back?: boolean; children?: ReactNode; openTool: (id: Overlay) => void }) {
  return <header className="z-30 md:sticky md:top-0 border-b border-hairline bg-canvas/95 backdrop-blur">
    <div className="mx-auto flex min-h-14 max-w-page flex-wrap items-center gap-x-3 gap-y-2 px-4 py-2 md:px-8">
      {back ? <a href="#/" className="inline-flex min-h-9 items-center gap-2 rounded-md px-2 text-sm font-medium text-ink-secondary hover:bg-fill">
        <ArrowLeft className="size-4" />返回看板</a> : <h1 className="text-xl font-semibold">{title}</h1>}
      <div className="ml-auto flex min-w-0 flex-wrap items-center justify-end gap-2">
        {children}
        <span className="flex items-center gap-0.5">
          <Tooltip label="每日简报"><Button variant="ghost" size="icon" aria-label="每日简报" aria-haspopup="dialog" onClick={() => openTool("brief")}><BookOpen className="size-4" /></Button></Tooltip>
          <Tooltip label="命令面板 (Ctrl+K)"><Button variant="ghost" size="icon" aria-label="命令面板" aria-haspopup="dialog" aria-keyshortcuts="Control+K Meta+K" onClick={() => openTool("palette")}><Sparkles className="size-4" /></Button></Tooltip>
        </span>
      </div>
    </div>
  </header>;
}

export function App() {
  const data = useWorkbench();
  const { overview, setup, refresh, refreshDispatch } = data;
  const [route, setRoute] = useState(() => parseRoute(location.hash));
  const [overlay, setOverlay] = useState<Overlay>();
  const [candidateMessage, setCandidateMessage] = useState("");
  const [locatedSource, setLocatedSource] = useState("");
  const [creatingEntry, setCreatingEntry] = useState(false);
  const [category, setCategory] = useState("@all");
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [storedPins, setPins] = useLocalOrder("workbench.view.pins");
  const [ordering, setOrdering] = useLocalOrder("workbench.view.schedule");
  const [ongoingOrdering, setOngoingOrdering] = useLocalOrder("workbench.view.ongoing");
  const [createTab, setCreateTab] = useState<"card" | "schedule">("card");
  const toast = useToast();
  const [setupSeen, setSetupSeen] = useState(false);
  const [pageVersions, setPageVersions] = useState(() => readPageVersions());
  const pendingCalendarCreateRef = useRef(false);
  const [cardHeaderSlot, setCardHeaderSlot] = useState<HTMLDivElement | null>(null);
  const [inboxHeaderSlot, setInboxHeaderSlot] = useState<HTMLDivElement | null>(null);
  const guardRef = useRef<LeaveGuardConfig | null>(null);
  const bypassGuardRef = useRef(false);
  const lastSafeHashRef = useRef(location.hash);
  const pendingLeaveActionRef = useRef<(() => void) | null>(null);
  const [leaveDialogOpen, setLeaveDialogOpen] = useState(false);
  const [leaveSaving, setLeaveSaving] = useState(false);
  const [leaveError, setLeaveError] = useState("");
  const leaveDialogRef = useRef<HTMLDialogElement>(null);
  const boardVersion = resolvePageVersion("board", pageVersions);
  const inboxVersion = resolvePageVersion("inbox", pageVersions);
  const cardVersion = resolvePageVersion("card", pageVersions);
  const calendarVersion = resolvePageVersion("calendar", pageVersions);
  const shellNext = resolvePageVersion("shell", pageVersions) === "next";
  const overlayRef = useRef<Overlay | undefined>(undefined);
  overlayRef.current = overlay;
  const shellNextRef = useRef(false);
  shellNextRef.current = shellNext;
  const cardId = route.region === "board" ? route.cardId : undefined;
  // 切换页面时立即重读总览：在别的页处理完收件箱条目后回到看板，摘要和侧栏徽标马上对上。
  const lastRegion = useRef(route.region);
  useEffect(() => {
    const previous = lastRegion.current;
    lastRegion.current = route.region;
    if (previous !== route.region && (route.region === "board" || route.region === "inbox")) void refresh({ quiet: true });
  }, [route.region, refresh]);
  const card = cardId ? overview?.projects.find(item => item.id === cardId) : undefined;
  const pins = overview ? storedPins.filter(id => overview.projects.some(item => item.id === id && !closedStates.includes(item.status))) : storedPins;
  const statusOptions = Object.entries(cardStates).filter(([value]) => closedStates.includes(value) === (category === "@done"));
  const boardStatus = statusOptions.some(([value]) => value === status) ? status : "";

  const setGuard = useCallback((config: LeaveGuardConfig | null) => {
    guardRef.current = config;
  }, []);

  const requestNavigate = useCallback((action: () => void) => {
    if (!guardRef.current?.isDirty || bypassGuardRef.current) {
      action();
      return;
    }
    pendingLeaveActionRef.current = action;
    setLeaveError("");
    setLeaveDialogOpen(true);
  }, []);

  const leaveGuardValue = useMemo(() => ({ setGuard, requestNavigate }), [setGuard, requestNavigate]);

  useEffect(() => {
    const el = leaveDialogRef.current;
    if (!el) return;
    if (leaveDialogOpen && !el.open) {
      el.showModal();
    } else if (!leaveDialogOpen && el.open) {
      el.close();
    }
  }, [leaveDialogOpen]);

  useEffect(() => subscribePageVersions(() => setPageVersions(readPageVersions())), []);
  useEffect(() => {
    const navigate = () => {
      if (guardRef.current?.isDirty && !bypassGuardRef.current && location.hash !== lastSafeHashRef.current) {
        const targetHash = location.hash;
        history.pushState(null, "", lastSafeHashRef.current || "#/");
        requestNavigate(() => {
          bypassGuardRef.current = true;
          location.hash = targetHash;
        });
        return;
      }
      bypassGuardRef.current = false;
      lastSafeHashRef.current = location.hash;
      setRoute(parseRoute(location.hash));
      setCreatingEntry(pendingCalendarCreateRef.current);
      pendingCalendarCreateRef.current = false;
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", navigate);
    return () => window.removeEventListener("hashchange", navigate);
  }, [requestNavigate]);

  useEffect(() => {
    const onDocumentClick = (event: MouseEvent) => {
      if (!guardRef.current?.isDirty || bypassGuardRef.current) return;
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const anchor = (event.target as HTMLElement | null)?.closest<HTMLAnchorElement>("a[href^='#']");
      if (!anchor) return;
      const href = anchor.getAttribute("href");
      if (!href || href === location.hash) return;
      event.preventDefault();
      requestNavigate(() => {
        bypassGuardRef.current = true;
        location.hash = href;
      });
    };
    document.addEventListener("click", onDocumentClick, true);
    return () => document.removeEventListener("click", onDocumentClick, true);
  }, [requestNavigate]);
  useEffect(() => { // 全局快捷键：任何页面 Ctrl/⌘+K 唤出或收起命令面板
    const onKey = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey || event.key.toLowerCase() !== "k") return;
      event.preventDefault();
      // 新版框架：已有弹窗或抽屉打开时不再叠出命令面板（命令面板自己打开时仍可用它收起）。
      // 以 DOM 为准（所有浮层都渲染成原生 <dialog> 或 Radix 对话框）；状态值在关闭后会晚一帧才更新。
      if (shellNextRef.current && overlayRef.current !== "palette"
        && document.querySelector("dialog[open], [role='dialog'][data-state='open']")) return;
      setOverlay(current => current === "palette" ? undefined : "palette");
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => {
    if (!setup || setupSeen || cardId || setup.settings.complete || overlay || !overview) return;
    setSetupSeen(true);
    if (!overview.projects.length) setOverlay("setup");
  }, [setup, overview, setupSeen, overlay, cardId]);

  function close() {
    setOverlay(undefined);
  }
  function go(hash: string) { setOverlay(undefined); location.hash = hash; }
  function openCard(id: string, dispatch = false) { go(routeHash({ region: "board", cardId: id, dispatch })); }
  function openDesk(id = "", runId = "") { go(routeHash({ region: "dispatch", cardId: id, runId })); }
  async function changed() { await refresh(); close(); }
  function openCreate(tab: "card" | "schedule" = "card") { setCreateTab(tab); setOverlay("create"); }
  function pinCard(id: string) {
    if (pins.includes(id)) { toast("该行动卡已在此刻聚焦", "info"); return; }
    if (pins.length >= 3) { toast("此刻聚焦最多置顶 3 张卡片，请先取消一张", "error"); return; }
    setPins(current => [id, ...current.filter(item => item !== id)]);
    toast("已置顶到此刻聚焦");
  }
  function unpinCard(id: string) {
    setPins(current => current.filter(pin => pin !== id));
    toast("已取消置顶", "info");
  }
  async function completeCard(targetCard: Project) {
    try {
      await api.saveProject({ action: "update", id: targetCard.id, status: "done" });
      setPins(current => current.filter(pin => pin !== targetCard.id));
      await refresh();
      toast("已标记完成");
    } catch (reason) {
      toast(reason instanceof Error ? reason.message : String(reason), "error");
    }
  }
  function reorder(type: "pins" | "schedule" | "ongoing", ids: string[], from: number, to: number) {
    if (to < 0 || to >= ids.length || from === to) return;
    const next = [...ids];
    const [moved] = next.splice(from, 1);
    next.splice(to, 0, moved);
    const updater = (current: string[]) => [...next, ...current.filter(id => !next.includes(id))];
    if (type === "pins") setPins(updater);
    else if (type === "schedule") setOrdering(updater);
    else setOngoingOrdering(updater);
  }
  const boardDrag = useBoardDrag({ onPinCard: pinCard, onMoveCard: reorder });
  const ShellComponent = resolvePageComponent("shell", pageVersions, LegacyShell);

  function headerActions(): ReactNode {
    if (cardId) {
      if (cardVersion === "next") {
        return <div ref={setCardHeaderSlot} className="ui-card-next-header" />;
      }
      return undefined;
    }
    if (route.region === "board") {
      if (boardVersion === "next") {
        return <div className="ui-board-next-actions">
          <search>
            <label htmlFor="next-board-search" className="sr-only">搜索行动卡</label>
            <div className="next-search-wrap">
              <Search className="next-search-icon size-4" aria-hidden="true" />
              <input id="next-board-search" type="search" data-feature="BOARD-02.01" className="next-field-input next-search-input"
                value={search} onChange={event => setSearch(event.target.value)} placeholder="搜索行动卡…" />
            </div>
          </search>
          <label htmlFor="next-board-status" className="sr-only">行动卡状态</label>
          <select id="next-board-status" data-feature="BOARD-02.02" className="next-field-select next-status-select"
            value={boardStatus} onChange={event => setStatus(event.target.value)}>
            <option value="">全部状态</option>
            {statusOptions.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
          <button type="button" data-feature="BOARD-03.01" className="next-btn next-btn-secondary next-btn-sm"
            disabled={!overview} aria-describedby={!overview ? "next-header-create-disabled" : undefined}
            onClick={() => openCreate("card")}>
            <Plus className="size-4" aria-hidden="true" /><span>新建</span>
          </button>
          {!overview && <span id="next-header-create-disabled" className="sr-only">工作台加载完成后可新建</span>}
        </div>;
      }
      return <>
        <div className="relative min-w-0 basis-full sm:basis-auto"><Search className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-ink-muted" />
          <Input data-feature="BOARD-02.01" className="pl-8 sm:w-48" value={search} onChange={event => setSearch(event.target.value)} aria-label="搜索行动卡" placeholder="搜索行动卡…" /></div>
        <Select data-feature="BOARD-02.02" aria-label="行动卡状态" value={boardStatus} onChange={event => setStatus(event.target.value)}>
          <option value="">全部状态</option>
          {statusOptions.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </Select>
        <Button data-feature="BOARD-03.01" disabled={!overview} onClick={() => openCreate("card")}><Plus className="size-4" />新建</Button>
      </>;
    }
    if (route.region === "inbox" && inboxVersion === "next") return <div ref={setInboxHeaderSlot} className="ui-inbox-next-actions" />;
    if (route.region === "calendar" && calendarVersion === "next") return <NextButton data-feature="CAL-06.01" variant="primary" size="sm" disabled={!overview}
      onClick={() => { setOverlay(undefined); setCreatingEntry(true); }}>
      <Plus className="size-4" aria-hidden="true" /><span>新建日程</span>
    </NextButton>;
    if (route.region === "calendar") return <Button data-feature="CAL-06.01" disabled={!overview} onClick={() => { setOverlay(undefined); setCreatingEntry(true); }}>
      <Plus className="size-4" />新建日程
    </Button>;
    return undefined;
  }

  function page(): ReactNode {
    if (!overview) return null;
    if (cardId) {
      const CardPage = resolvePageComponent("card", pageVersions, LegacyCardPage);
      return <CardPage card={card} overview={overview} openDesk={openDesk}
        selectedAssistantKeys={setup?.settings.tools} dispatchFirst={route.region === "board" && route.dispatch}
        calendarRevision={data.calendarRevision} dispatchRevision={data.dispatchRevision}
        openCalendarEntry={entryId => { setLocatedSource(entryId); go(routeHash({ region: "calendar" })); }}
        refresh={refresh} refreshDispatch={refreshDispatch} close={() => go("#/")} pinned={card ? pins.includes(card.id) : false}
        pinDisabled={!card || pins.length >= 3 || closedStates.includes(card.status)}
        onPin={checked => { if (card) setPins(checked ? [...pins, card.id] : pins.filter(id => id !== card.id)); }}
        headerSlot={cardHeaderSlot} />;
    }
    switch (route.region) {
      case "board": {
        const BoardPage = resolvePageComponent("board", pageVersions, LegacyBoardPage);
        return <BoardPage overview={overview} pins={pins} ordering={ordering} ongoingOrdering={ongoingOrdering}
          category={category} setCategory={setCategory} status={boardStatus} search={search} openCard={openCard}
          pinCard={pinCard} unpinCard={unpinCard} completeCard={card => void completeCard(card)}
          openCreate={openCreate} openCategoryOverlay={() => setOverlay("category")}
          activeDrag={boardDrag.active} beginDrag={boardDrag.beginDrag} onMoveCard={reorder} />;
      }
      case "calendar": {
        const CalendarPage = resolvePageComponent("calendar", pageVersions, LegacyCalendarPage);
        return <CalendarPage categories={overview.categories} cards={overview.projects} zone={overview.time_zone}
          revision={data.calendarRevision} creating={creatingEntry} closeCreate={() => setCreatingEntry(false)}
          locate={locatedSource} clearLocation={() => setLocatedSource("")} openCard={id => openCard(id)}
          categoryDeleted={async () => { setCategory("@all"); await refresh(); }} />;
      }
      case "inbox": {
        const InboxPage = resolvePageComponent("inbox", pageVersions, LegacyInboxPage);
        return <InboxPage overview={overview} setup={setup} candidateMessage={candidateMessage}
          setCandidateMessage={setCandidateMessage} refresh={refresh} openCard={id => openCard(id)}
          openEntry={id => { setLocatedSource(id); go(routeHash({ region: "calendar" })); }}
          openSettings={() => go(routeHash({ region: "settings", tab: "messages" }))} headerSlot={inboxHeaderSlot} />;
      }
      case "dispatch": {
        const DispatchPage = resolvePageComponent("dispatch", pageVersions, LegacyDispatchPage);
        return <DispatchPage projects={overview.projects} cardId={route.cardId || ""} runId={route.runId || ""}
          open={openDesk} openCard={openCard} />;
      }
      case "settings": {
        const SettingsPage = resolvePageComponent("settings", pageVersions, LegacySettingsPage);
        return <SettingsPage setup={setup} refresh={refresh} tab={route.tab} />;
      }
    }
  }

  const closeLeaveDialog = () => {
    pendingLeaveActionRef.current = null;
    setLeaveError("");
    setLeaveDialogOpen(false);
  };

  const runLeaveAction = () => {
    const act = pendingLeaveActionRef.current;
    pendingLeaveActionRef.current = null;
    setLeaveError("");
    setLeaveDialogOpen(false);
    if (act) {
      bypassGuardRef.current = true;
      act();
    }
  };

  return <LeaveGuardContext.Provider value={leaveGuardValue}>
    <ShellComponent title={regionTitles[route.region]} back={!!cardId} headerActions={headerActions()}
      activeRegion={route.region} cardId={cardId} candidateCount={overview?.candidate_count}
      openTool={setOverlay} error={data.error} loading={!overview} refresh={refresh}>
      {page()}
    </ShellComponent>
    <DragOverlay active={boardDrag.active} />
    <WorkbenchOverlays overlay={overlay} close={close} overview={overview} setup={setup}
      createTab={createTab} category={category} refresh={refresh}
      changed={changed}
      openCard={openCard} openCreate={openCreate}
      openCalendarCreate={() => {
        pendingCalendarCreateRef.current = true;
        setOverlay(undefined);
        location.hash = routeHash({ region: "calendar" });
      }}
      boardNext={boardVersion === "next"} shellNext={shellNext} routeTab={route.region === "settings" ? route.tab : undefined}
      setCategory={setCategory} view={route.region} cardId={cardId} />
    {leaveDialogOpen && <dialog
      ref={leaveDialogRef}
      data-feature="CARD-01.03"
      className="next-modal-dialog"
      aria-labelledby="next-leave-dialog-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!leaveSaving) closeLeaveDialog();
      }}
    >
      <div className="next-dialog-header">
        <h1 id="next-leave-dialog-title" className="next-dialog-title">离开前是否保存修改？</h1>
      </div>
      <div className="next-dialog-body">
        <p className="next-muted-xs mb-4">当前行动卡有未保存的修改，直接离开将丢失本次编辑。</p>
        {leaveError && <Notice error>{leaveError}</Notice>}
        <div className="mt-4 flex flex-wrap justify-end gap-2">
          <button type="button" className="next-btn next-btn-secondary" disabled={leaveSaving} onClick={() => {
            guardRef.current?.onDiscard?.();
            runLeaveAction();
          }}>
            不保存，离开
          </button>
          <button type="button" className="next-btn next-btn-secondary" autoFocus disabled={leaveSaving} onClick={closeLeaveDialog}>
            留在这里
          </button>
          <button
            type="button"
            className="next-btn next-btn-primary"
            disabled={leaveSaving}
            onClick={() => {
              const saveFn = guardRef.current?.onSaveAndLeave;
              if (!saveFn) {
                runLeaveAction();
                return;
              }
              setLeaveSaving(true);
              setLeaveError("");
              void saveFn().then((ok) => {
                setLeaveSaving(false);
                if (ok) runLeaveAction();
                else setLeaveError("保存失败，请检查标题等必填项后重试。");
              });
            }}
          >
            {leaveSaving ? "保存中…" : "保存并离开"}
          </button>
        </div>
      </div>
    </dialog>}
  </LeaveGuardContext.Provider>;
}
