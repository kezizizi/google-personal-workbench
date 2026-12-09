import { useEffect, useState, type ReactNode } from "react";
import { ArrowLeft, BookOpen, CalendarDays, CheckCircle2, Inbox as InboxIcon, Layers, LayoutGrid, Leaf, Plus, Search, Send, Settings, Sparkles } from "lucide-react";
import { api } from "@/lib/api";
import { CategoryIcon } from "@/lib/icons";
import { cardStates, closedCardStates as closedStates, type Project, type Source } from "@/lib/model";
import type { Overlay } from "@/lib/overlays";
import { parseRoute, routeHash, type Region } from "@/lib/routes";
import { cn } from "@/lib/utils";
import { WorkbenchOverlays } from "@/components/WorkbenchOverlays";
import { useWorkbench } from "@/hooks/useWorkbench";
import { Board } from "@/components/Board";
import { ScheduleList } from "@/components/ScheduleList";
import { DragOverlay, useBoardDrag } from "@/components/BoardDrag";
import { CardWorkspace } from "@/components/CardWorkspace";
import { SessionBoard } from "@/components/Sessions";
import { DispatchDesk } from "@/components/DispatchDesk";
import { ImportCandidates } from "@/components/ImportCandidates";
import { ImportPanel } from "@/components/ImportPanel";
import { SettingsPanel } from "@/components/SettingsPanels";
import { SyncPanel } from "@/components/SyncPanel";
import { Badge, Button, Input, Select, Tooltip, useToast } from "@/components/ui";
import { Notice } from "@/components/shared";

const regionNav: { region: Region; label: string; icon: typeof LayoutGrid }[] = [
  { region: "board", label: "看板", icon: LayoutGrid }, { region: "calendar", label: "日历", icon: CalendarDays },
  { region: "inbox", label: "收件箱", icon: InboxIcon }, { region: "dispatch", label: "派单", icon: Send },
  { region: "settings", label: "设置", icon: Settings },
];
const regionTitles = Object.fromEntries(regionNav.map(item => [item.region, item.label])) as Record<Region, string>;
const driveStates: Record<string, string> = { idle: "已就绪", syncing: "同步中", synced: "已同步", error: "同步异常",
  pending: "待同步", queued: "待同步", unavailable: "暂不可用", disabled: "本地保存", disabled_by_user: "本地保存" };
const statusDots = { neutral: "bg-ink-faint", success: "bg-success-dot", attention: "bg-attention-dot", danger: "bg-danger-dot" };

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
          <Tooltip label="AI 助手"><Button variant="ghost" size="icon" aria-label="AI 助手" aria-haspopup="dialog" onClick={() => openTool("assistant")}><Sparkles className="size-4" /></Button></Tooltip>
        </span>
      </div>
    </div>
  </header>;
}

export function App() {
  const data = useWorkbench();
  const { overview, setup, health, sessions, refresh, refreshDispatch } = data;
  const [route, setRoute] = useState(() => parseRoute(location.hash));
  const [overlay, setOverlay] = useState<Overlay>();
  const [candidateMessage, setCandidateMessage] = useState("");
  const [locatedSource, setLocatedSource] = useState("");
  const [category, setCategory] = useState("@all");
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [source, setSource] = useState<Source>();
  const [setupResume, setSetupResume] = useState<number>();
  const [storedPins, setPins] = useLocalOrder("workbench.view.pins");
  const [ordering, setOrdering] = useLocalOrder("workbench.view.schedule");
  const [ongoingOrdering, setOngoingOrdering] = useLocalOrder("workbench.view.ongoing");
  const [createTab, setCreateTab] = useState<"card" | "schedule">("card");
  const toast = useToast();
  const [setupSeen, setSetupSeen] = useState(false);
  const cardId = route.region === "board" ? route.cardId : undefined;
  const card = cardId ? overview?.projects.find(item => item.id === cardId) : undefined;
  const pins = overview ? storedPins.filter(id => overview.projects.some(item => item.id === id && !closedStates.includes(item.status))) : storedPins;
  const statusOptions = Object.entries(cardStates).filter(([value]) => closedStates.includes(value) === (category === "@done"));
  const boardStatus = statusOptions.some(([value]) => value === status) ? status : "";

  useEffect(() => {
    const navigate = () => { setRoute(parseRoute(location.hash)); window.scrollTo(0, 0); };
    window.addEventListener("hashchange", navigate);
    return () => window.removeEventListener("hashchange", navigate);
  }, []);
  useEffect(() => {
    if (!setup || setupSeen || cardId || setup.settings.complete || overlay || !overview) return;
    setSetupSeen(true);
    if (!overview.projects.length) setOverlay("setup");
  }, [setup, overview, setupSeen, overlay, cardId]);

  function close() {
    if (overlay === "setup") setSetupResume(undefined);
    setOverlay(undefined);
  }
  function go(hash: string) { setOverlay(undefined); location.hash = hash; }
  function openCard(id: string, dispatch = false) { go(routeHash({ region: "board", cardId: id, dispatch })); }
  function openDesk(id = "", sessionId = "") { go(routeHash({ region: "dispatch", cardId: id, sessionId })); }
  async function changed() { await refresh(); close(); }
  function schedule(value?: Source) {
    if (value) { setSource(value); setOverlay("schedule"); }
    else { setSource(undefined); setCreateTab("schedule"); setOverlay("create"); }
  }
  function openCreate(tab: "card" | "schedule" = "card") { setSource(undefined); setCreateTab(tab); setOverlay("create"); }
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
  async function dropSourceToBoard(item: Source, pinToFocus: boolean) {
    try {
      const result = await api.saveProject({
        action: "create_from_source", kind: item.kind, item_id: item.id, local: item.local === true,
        container_id: item.local ? "local" : item.cal_id || item.list_id,
        source_name: item.cal_name || item.list_title, summary: item.summary,
        due_at: item.raw_start || item.sort_ts || item.due_date || item.date,
        end_at: item.raw_end || item.end_at, location: item.location, notes: item.description || item.notes, category: item.category,
      });
      if (pinToFocus && result.id) {
        if (pins.length >= 3) toast("已上板为行动卡，但此刻聚焦已满 3 张", "info");
        else {
          setPins(current => [result.id, ...current.filter(id => id !== result.id)]);
          toast("已上板并置顶到此刻聚焦");
        }
      } else {
        toast("已上板为行动卡");
      }
      await refresh();
    } catch (reason) {
      toast(reason instanceof Error ? reason.message : String(reason), "error");
    }
  }
  const boardDrag = useBoardDrag({
    onPinCard: pinCard,
    onMoveCard: reorder,
    onDropSource: (item, pinToFocus) => void dropSourceToBoard(item, pinToFocus),
  });
  const google = overview?.google_capabilities;
  const googleEnabled = google?.enabled ?? health?.google.enabled;
  const driveEnabled = health?.drive.enabled ?? setup?.settings.drive_enabled ?? overview?.drive_sync.enabled;
  const googleFinding = overview?.google_health?.actionable?.[0] || overview?.google_health?.expiring_soon;
  const googleWarning = !!(googleFinding || overview?.warnings?.some(warning => warning.includes("Google")));
  const googleStatus = googleEnabled === false ? "本地离线模式" : !google ? "正在检查 Google" :
    !google.available ? "Google 待授权" : googleWarning ? "Google 连接异常" : "Google 已连接";
  const googleTone = googleEnabled !== true || !google ? "neutral" : googleWarning ? "danger" : google.available ? "success" : "attention";
  const driveState = overview?.drive_sync.state || "";
  const drive = driveEnabled === false ? "本地保存" : overview?.drive_sync.last_message ||
    driveStates[driveState] || "正在检查";
  const driveTone = driveEnabled === false ? "neutral" : driveState === "error" || driveState === "unavailable" ? "danger" :
    driveState === "idle" || driveState === "synced" ? "success" : ["syncing", "pending", "queued"].includes(driveState) ? "attention" : "neutral";
  const scheduleList = overview && <ScheduleList overview={overview} open={openCard} createSchedule={() => schedule()} editSource={schedule} refresh={refresh}
    activeDrag={boardDrag.active} beginDrag={boardDrag.beginDrag} wasJustDragged={boardDrag.wasJustDragged} locatedSource={locatedSource} />;
  const pill = (active: boolean) => cn("border", active ? "border-transparent bg-fill font-semibold" : "border-hairline bg-card text-ink-secondary");

  function header(): ReactNode {
    if (cardId) return <PageHeader back openTool={setOverlay} />;
    const title = regionTitles[route.region];
    if (route.region === "board") return <PageHeader title={title} openTool={setOverlay}>
      <div className="relative min-w-0 basis-full sm:basis-auto"><Search className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-ink-muted" />
        <Input className="pl-8 sm:w-48" value={search} onChange={event => setSearch(event.target.value)} aria-label="搜索行动卡" placeholder="搜索行动卡…" /></div>
      <Select aria-label="行动卡状态" value={boardStatus} onChange={event => setStatus(event.target.value)}>
        <option value="">全部状态</option>
        {statusOptions.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </Select>
      <Button disabled={!overview} onClick={() => openCreate("card")}><Plus className="size-4" />新建</Button>
    </PageHeader>;
    if (route.region === "calendar") return <PageHeader title={title} openTool={setOverlay}>
      <Button disabled={!overview} onClick={() => openCreate("schedule")}><Plus className="size-4" />新建日程</Button>
    </PageHeader>;
    return <PageHeader title={title} openTool={setOverlay} />;
  }

  function page(): ReactNode {
    if (!overview) return null;
    if (cardId) return card ? <CardWorkspace key={card.id} card={card} overview={overview} sessions={sessions} openDesk={openDesk}
      selectedAssistantKeys={setup?.settings.tools} dispatchFirst={route.region === "board" && route.dispatch}
      refresh={refresh} refreshDispatch={refreshDispatch} close={() => go("#/")} pinned={pins.includes(card.id)}
      pinDisabled={pins.length >= 3 || closedStates.includes(card.status)}
      onPin={checked => setPins(checked ? [...pins, card.id] : pins.filter(id => id !== card.id))} />
      : <Notice error>当前行动卡不存在或已移除。</Notice>;
    switch (route.region) {
      case "board": return <div className="grid gap-4">
        <nav className="flex flex-wrap items-center gap-1.5" aria-label="卡片分类">
          <Button aria-pressed={category === "@all"} variant="ghost" size="sm" className={pill(category === "@all")} onClick={() => setCategory("@all")}>
            <Layers className="size-3.5" />全部
          </Button>
          {overview.categories.map(item => <Button key={item.id} aria-pressed={category === item.id} variant="ghost" size="sm"
            className={pill(category === item.id)} onClick={() => setCategory(item.id)}>
            <CategoryIcon icon={item.icon} categoryId={item.id} />{item.name}
          </Button>)}
          <Button aria-pressed={category === "@done"} variant="ghost" size="sm" className={pill(category === "@done")} onClick={() => setCategory("@done")}>
            <CheckCircle2 className="size-3.5" />已完成
          </Button>
          <Button variant="ghost" size="sm" className="text-ink-muted" onClick={() => setOverlay("category")}><Plus className="size-3.5" />分类</Button>
        </nav>
        <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_var(--aside-width)]">
          <Board overview={overview} pins={pins} ordering={ordering} ongoingOrdering={ongoingOrdering} category={category} status={boardStatus} query={search} open={openCard}
            pin={pinCard} unpin={unpinCard} complete={card => void completeCard(card)}
            newCard={() => openCreate("card")} createSchedule={() => openCreate("schedule")} editSource={schedule}
            activeDrag={boardDrag.active} beginDrag={boardDrag.beginDrag} />
          <aside className="min-w-0">{scheduleList}</aside>
        </div>
      </div>;
      case "calendar": return <div className="grid max-w-narrow gap-4">
        <Notice>日、周、月视图将在日历工单中提供。在此之前，这里列出待处理的日程与待办。</Notice>
        {scheduleList}
      </div>;
      case "inbox": return <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_var(--aside-width)]">
        <section className="surface-panel grid min-w-0 gap-4" aria-label="候选卡" id="inbox-candidates">
          <h2 className="section-title">待确认候选{overview.candidate_count ? ` · ${overview.candidate_count}` : ""}</h2>
          <ImportCandidates overview={overview} message={candidateMessage} refresh={refresh} openCard={id => openCard(id)} locateSource={(id, kind) => {
            const target = (kind === "task" ? overview.tasks.items : kind === "event" ? overview.calendar_events : [])
              .find(item => item.id === id);
            if (target) { schedule(target); return; }
            setLocatedSource("");
            go(routeHash({ region: "calendar" }));
            requestAnimationFrame(() => setLocatedSource(id));
          }} />
        </section>
        <section className="surface-panel grid min-w-0 gap-4" aria-label="智能导入">
          <h2 className="section-title">智能导入</h2>
          <ImportPanel overview={overview} setup={setup} refresh={refresh} openSettings={() => go(routeHash({ region: "settings", tab: "messages" }))}
            openCandidates={message => {
              setCandidateMessage(message || "");
              document.getElementById("inbox-candidates")?.scrollIntoView({ block: "start", behavior: "smooth" });
            }} />
        </section>
      </div>;
      case "dispatch": return <div className="grid gap-5">
        <DispatchDesk projects={overview.projects} deletedCardIds={overview.deleted_project_ids || []} sessions={sessions}
          agents={overview.agent_catalog.filter(agent => agent.settings_key && setup?.settings.tools?.includes(agent.settings_key))}
          cardId={route.cardId || ""} sessionId={route.sessionId || ""} open={openDesk} openCard={openCard} reload={refreshDispatch} />
        {data.liveError && <Notice error>{data.liveError}</Notice>}
        <SessionBoard sessions={sessions} projects={overview.projects} agents={overview.agent_catalog} live={data.live}
          open={openCard} openSession={session => openDesk(session.project_id || "", session.session_id)} reload={refreshDispatch} />
      </div>;
      case "settings": return <div className="grid max-w-narrow gap-4">
        {setupResume !== undefined && <div className="flex flex-wrap items-center gap-2">
          <Notice>完成这里的设置后，回到设置向导继续。</Notice>
          <Button variant="secondary" onClick={() => setOverlay("setup")}>继续设置向导</Button>
        </div>}
        <section className="surface-panel min-w-0" aria-label="设置">
          <SettingsPanel key={route.tab || ""} setup={setup} overview={overview} refresh={refresh} initial={route.tab || "messages"}
            extra={{ google: <SyncPanel overview={overview} driveEnabled={driveEnabled} refresh={refresh} /> }} />
        </section>
      </div>;
    }
  }

  return <div className="min-h-dvh md:grid md:grid-cols-[var(--sidebar-width)_minmax(0,1fr)]">
    <aside className="md:sticky md:top-0 md:flex md:h-dvh md:flex-col md:gap-4 md:border-r md:border-hairline md:px-3 md:py-4">
      <a href="#/" className="hidden items-center gap-2 rounded-sm px-2 py-1 text-md font-semibold md:flex">
        <Leaf className="size-5 text-primary" />个人工作台
      </a>
      <nav aria-label="工作台区域" className="fixed inset-x-0 bottom-0 z-40 grid h-tabbar grid-cols-5 border-t border-hairline bg-card md:static md:flex md:h-auto md:flex-col md:gap-0.5 md:border-0 md:bg-transparent">
        {regionNav.map(({ region, label, icon: Icon }) => {
          const active = route.region === region;
          return <a key={region} href={region === "board" ? "#/" : `#/${region}`} aria-current={active && !cardId ? "page" : undefined}
            className={cn("relative flex flex-col items-center justify-center gap-0.5 text-xs text-ink-muted md:flex-row md:justify-start md:gap-2 md:rounded-sm md:px-2 md:py-1.5 md:text-sm md:text-ink-secondary md:hover:bg-fill",
              active && "text-primary md:bg-fill md:font-semibold md:text-foreground")}>
            <Icon className="size-5 md:size-4" />{label}
            {region === "inbox" && !!overview?.candidate_count && <span className="absolute right-1/4 top-2 min-w-4 rounded-full bg-primary px-1 text-center text-xs leading-4 text-primary-foreground md:static md:ml-auto md:bg-transparent md:px-0 md:text-ink-muted">
              {overview.candidate_count}</span>}
          </a>;
        })}
      </nav>
      <div className="mt-auto hidden flex-col items-start gap-1.5 px-2 md:flex">
        <Badge tone={googleTone}><span aria-hidden="true" className={`size-1.5 rounded-full ${statusDots[googleTone]}`} />{googleStatus}</Badge>
        <Badge tone={driveTone}><span aria-hidden="true" className={`size-1.5 rounded-full ${statusDots[driveTone]}`} />Drive {drive}</Badge>
      </div>
    </aside>
    <div className="min-w-0 pb-tabbar md:pb-0">
      {header()}
      <main className="mx-auto grid max-w-page gap-4 px-4 pb-8 pt-5 md:px-8">
        {data.error && <div className="flex flex-wrap items-center gap-2"><Notice error>{data.error}</Notice><Button variant="secondary" onClick={() => void refresh()}>重新连接</Button></div>}
        {googleEnabled && googleFinding && <Notice>{[googleFinding.label, googleFinding.hint].filter(Boolean).join(" · ")}</Notice>}
        {!overview && !data.error && <Notice>正在读取工作台…</Notice>}
        {page()}
      </main>
    </div>
    <DragOverlay active={boardDrag.active} timeZone={overview?.time_zone} />
    <WorkbenchOverlays overlay={overlay} close={close} overview={overview} setup={setup} source={source}
      createTab={createTab} category={category} setupResume={setupResume} refresh={refresh}
      googleAllowed={!!google?.enabled && !!google.available && setup?.settings.schedule_mode === "google"} changed={changed}
      leaveSetup={(tab, step) => { setSetupResume(step); go(routeHash({ region: "settings", tab })); }}
      openCard={openCard} openCreate={openCreate} setCategory={setCategory} clearSource={() => setSource(undefined)} />
  </div>;
}
