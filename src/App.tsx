import { lazy, Suspense, useEffect, useState } from "react";
import { ArrowLeft, BookOpen, CheckCircle2, CloudDownload, Layers, Leaf, MessagesSquare, Plus, RefreshCw, Search, Settings, Sparkles } from "lucide-react";
import { apiPost } from "@/lib/api";
import { CategoryIcon } from "@/lib/icons";
import { cardStates, closedCardStates as closedStates, type Project, type Session, type Source } from "@/lib/model";
import { useWorkbench } from "@/hooks/useWorkbench";
import { Board, Inbox } from "@/components/Board";
import { DragOverlay, useBoardDrag } from "@/components/BoardDrag";
import { AssistantPanel, BriefPanel } from "@/components/AssistantPanels";
import { ImportPanel } from "@/components/ImportPanel";
import { ImportCandidates } from "@/components/ImportCandidates";
import { SettingsPanel, SyncPanel } from "@/components/SettingsPanels";
import { CategoryForm, ScheduleForm, UnifiedCreatePanel } from "@/components/BoardForms";
import { CardWorkspace } from "@/components/CardWorkspace";
import { SessionBoard } from "@/components/Sessions";
import { DispatchDesk } from "@/components/DispatchDesk";
import { Badge, Button, Input, Select } from "@/components/ui/controls";
import { Dialog, Sheet, Tooltip } from "@/components/ui/overlays";
import { useToast } from "@/components/ui/toast";
import { Notice, useAction } from "@/components/shared";

type Overlay = "brief" | "assistant" | "import" | "candidates" | "sync" | "settings" | "create" | "category" | "schedule" | "setup" | "terminal";
const SessionTerminal = lazy(() => import("@/components/SessionTerminal"));
const dock = [{ id: "brief", label: "每日简报", icon: BookOpen }, { id: "assistant", label: "AI 助手", icon: Sparkles },
  { id: "import", label: "智能导入", icon: CloudDownload }, { id: "sync", label: "手动同步", icon: RefreshCw },
  { id: "desk", label: "派单工作台", icon: MessagesSquare },
  { id: "candidates", label: "候选卡", icon: Layers }, { id: "settings", label: "设置", icon: Settings }] as const;
const driveStates: Record<string, string> = { idle: "已就绪", syncing: "同步中", synced: "已同步", error: "同步异常",
  pending: "待同步", queued: "待同步", unavailable: "暂不可用", disabled: "本地保存", disabled_by_user: "本地保存" };
const statusDots = { neutral: "bg-muted-foreground", sage: "bg-primary", amber: "bg-amber", clay: "bg-destructive" };
function readLocation() {
  const [, id, subview] = /^#\/card\/([^/?]+)(?:\?(dispatch))?$/.exec(location.hash) || [];
  const desk = /^#\/workspace(?:\/([^/?]+)(?:\/([^/?]+))?)?$/.exec(location.hash);
  try { return { id: decodeURIComponent(desk?.[1] || id || ""), dispatch: subview === "dispatch", desk: !!desk,
    sessionId: decodeURIComponent(desk?.[2] || "") }; }
  catch { return { id: "", dispatch: false, desk: false, sessionId: "" }; }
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
export function App() {
  const data = useWorkbench();
  const { overview, setup, health, sessions, waves, refresh, refreshDispatch } = data;
  const [route, setRoute] = useState(readLocation);
  const [overlay, setOverlay] = useState<Overlay>();
  const [candidateMessage, setCandidateMessage] = useState("");
  const [locatedSource, setLocatedSource] = useState("");
  const [category, setCategory] = useState("@all");
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [source, setSource] = useState<Source>();
  const [terminal, setTerminal] = useState<Session>();
  const [settingsTab, setSettingsTab] = useState("messages");
  const [storedPins, setPins] = useLocalOrder("workbench.view.pins");
  const [ordering, setOrdering] = useLocalOrder("workbench.view.schedule");
  const [ongoingOrdering, setOngoingOrdering] = useLocalOrder("workbench.view.ongoing");
  const [createTab, setCreateTab] = useState<"card" | "schedule">("card");
  const toast = useToast();
  const onboarding = useAction();
  const [setupStep, setSetupStep] = useState(0);
  const [setupSeen, setSetupSeen] = useState(false);
  const card = overview?.projects.find(item => item.id === route.id);
  const pins = overview ? storedPins.filter(id => overview.projects.some(item => item.id === id && !closedStates.includes(item.status))) : storedPins;
  const statusOptions = Object.entries(cardStates).filter(([value]) => closedStates.includes(value) === (category === "@done"));
  const boardStatus = statusOptions.some(([value]) => value === status) ? status : "";

  useEffect(() => {
    const navigate = () => { setRoute(readLocation()); window.scrollTo(0, 0); };
    window.addEventListener("hashchange", navigate);
    return () => window.removeEventListener("hashchange", navigate);
  }, []);
  useEffect(() => {
    if (!setup || setupSeen || route.id || setup.settings.complete || overlay || !overview) return;
    setSetupSeen(true);
    if (!overview.projects.length) setOverlay("setup");
  }, [setup, overview, setupSeen, overlay, route.id]);

  const close = () => setOverlay(undefined);
  function openCandidates(message = "") {
    setCandidateMessage(message);
    setOverlay("candidates");
  }
  function openCard(id: string, dispatch = false) {
    setTerminal(undefined);
    close();
    location.hash = `/card/${encodeURIComponent(id)}${dispatch ? "?dispatch" : ""}`;
  }
  function home() { setTerminal(undefined); location.hash = "/"; }
  function openDesk(id = "", sessionId = "") {
    close();
    location.hash = `/workspace${id ? `/${encodeURIComponent(id)}` : ""}${sessionId ? `/${encodeURIComponent(sessionId)}` : ""}`;
  }
  function openTerminal(session: Session) {
    if (session.project_id && overview?.projects.some(item => item.id === session.project_id)) {
      location.hash = `/card/${encodeURIComponent(session.project_id)}`;
      setTerminal(session);
    } else {
      setTerminal(session);
      setOverlay("terminal");
    }
  }
  function openSettings(value = "messages") { setSettingsTab(value); setOverlay("settings"); }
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
      await apiPost("/api/projects/upsert", { action: "update", id: targetCard.id, status: "done" });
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
      const result = await apiPost<{ id: string }>("/api/projects/upsert", {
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
  const googleTone = googleEnabled !== true || !google ? "neutral" : googleWarning ? "clay" : google.available ? "sage" : "amber";
  const driveState = overview?.drive_sync.state || "";
  const drive = driveEnabled === false ? "本地保存" : overview?.drive_sync.last_message ||
    driveStates[driveState] || "正在检查";
  const driveTone = driveEnabled === false ? "neutral" : driveState === "error" || driveState === "unavailable" ? "clay" :
    driveState === "idle" || driveState === "synced" ? "sage" : ["syncing", "pending", "queued"].includes(driveState) ? "amber" : "neutral";
  return <>
    <header className="mx-auto flex min-h-16 max-w-[1440px] flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 sm:px-7">
      <Button type="button" variant="ghost" className="px-0 text-lg font-semibold tracking-tight hover:bg-transparent" onClick={home}>
        <Leaf className="size-6 text-primary" />个人工作台
      </Button>
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone={googleTone}><span aria-hidden="true" className={`size-1.5 rounded-pill ${statusDots[googleTone]}`} />{googleStatus}</Badge>
        <Badge tone={driveTone}><span aria-hidden="true" className={`size-1.5 rounded-pill ${statusDots[driveTone]}`} />Drive {drive}</Badge>
      </div>
      {route.id || route.desk ? <Button variant="ghost" className="ml-auto" onClick={home}><ArrowLeft className="size-4" />返回聚焦流</Button> : <>
        <nav className="order-last flex w-full flex-wrap items-center gap-1.5 pt-1" aria-label="卡片分类">
          <Button aria-pressed={category === "@all"} variant={category === "@all" ? "primary" : "ghost"} size="sm"
            className={category !== "@all" ? "border border-[var(--border-hairline)] bg-card/70" : ""} onClick={() => setCategory("@all")}>
            <Layers className="size-3.5" />全部
          </Button>
          {(overview?.categories || []).map(item => <Button key={item.id} aria-pressed={category === item.id}
            variant={category === item.id ? "primary" : "ghost"} size="sm"
            className={category !== item.id ? "border border-[var(--border-hairline)] bg-card/70" : ""} onClick={() => setCategory(item.id)}>
            <CategoryIcon icon={item.icon} categoryId={item.id} />{item.name}
          </Button>)}
          <Button aria-pressed={category === "@done"} variant={category === "@done" ? "primary" : "ghost"} size="sm"
            className={category !== "@done" ? "border border-[var(--border-hairline)] bg-card/70" : ""} onClick={() => setCategory("@done")}>
            <CheckCircle2 className="size-3.5" />已完成
          </Button>
          <Button variant="secondary" size="sm" disabled={!overview} onClick={() => setOverlay("category")}><Plus className="size-3.5" />分类</Button>
        </nav>
        <div className="flex min-w-0 grow flex-wrap items-center gap-2 sm:ml-auto sm:grow-0">
          <div className="relative min-w-0 flex-1"><Search className="pointer-events-none absolute left-3 top-2.5 size-4 text-slate" />
            <Input className="rounded-pill bg-secondary pl-9 sm:w-44" value={search} onChange={event => setSearch(event.target.value)} aria-label="搜索行动卡" placeholder="搜索行动卡…" /></div>
          <Select aria-label="行动卡状态" value={boardStatus} onChange={event => setStatus(event.target.value)}>
            <option value="">全部状态</option>
            {statusOptions.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </Select>
          <Button disabled={!overview} onClick={() => openCreate("card")}><Plus className="size-4" />新建</Button>
        </div>
      </>}
    </header>
    <main className="mx-auto max-w-[1440px] px-4 pb-28 pt-5 sm:px-7">
      {data.error && <div className="mb-4 flex flex-wrap items-center gap-2"><Notice error>{data.error}</Notice><Button variant="secondary" onClick={() => void refresh()}>重新连接</Button></div>}
      {googleEnabled && googleFinding && <div className="mb-4"><Notice>{[googleFinding.label, googleFinding.hint].filter(Boolean).join(" · ")}</Notice></div>}
      {!overview && !data.error && <Notice>正在读取工作台…</Notice>}
      {overview && (route.desk ? <DispatchDesk projects={overview.projects} deletedCardIds={overview.deleted_project_ids || []} sessions={sessions}
        agents={overview.agent_catalog.filter(agent => agent.settings_key && setup?.settings.tools?.includes(agent.settings_key))}
        cardId={route.id} sessionId={route.sessionId} open={openDesk} openCard={openCard}
        terminal={session => { setTerminal(session); setOverlay("terminal"); }} reload={refreshDispatch} />
        : route.id ? card ? <CardWorkspace key={card.id} card={card} overview={overview} sessions={sessions} waves={waves} openDesk={openDesk}
        selectedAssistantKeys={setup?.settings.tools}
        terminal={terminal?.project_id === card.id ? terminal : undefined} openTerminal={setTerminal} dispatchFirst={route.dispatch}
        refresh={refresh} refreshDispatch={refreshDispatch} close={home} pinned={pins.includes(card.id)}
        pinDisabled={pins.length >= 3 || closedStates.includes(card.status)}
        onPin={checked => setPins(checked ? [...pins, card.id] : pins.filter(id => id !== card.id))} />
        : <Notice error>当前行动卡不存在或已移除。</Notice> : <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_430px] xl:grid-cols-[minmax(0,1fr)_480px]">
        <Board overview={overview} pins={pins} ordering={ordering} ongoingOrdering={ongoingOrdering} category={category} status={boardStatus} query={search} open={openCard}
          pin={pinCard} unpin={unpinCard} complete={card => void completeCard(card)}
          newCard={() => openCreate("card")} createSchedule={() => openCreate("schedule")} editSource={schedule} move={reorder}
          activeDrag={boardDrag.active} beginDrag={boardDrag.beginDrag} />
        <aside className="grid min-w-0 gap-5">
          <Inbox overview={overview} open={openCard} createSchedule={() => schedule()} editSource={schedule} refresh={refresh}
            activeDrag={boardDrag.active} beginDrag={boardDrag.beginDrag} wasJustDragged={boardDrag.wasJustDragged} locatedSource={locatedSource} />
          {data.liveError && <Notice error>{data.liveError}</Notice>}
          <SessionBoard sessions={sessions} projects={overview.projects} agents={overview.agent_catalog} live={data.live}
            open={openCard} terminal={openTerminal} reload={refreshDispatch} />
        </aside>
        <DragOverlay active={boardDrag.active} timeZone={overview.time_zone} />
      </div>)}
    </main>
    {(!route.id || route.desk) && <nav aria-label="工作台工具" className="fixed bottom-6 left-1/2 z-40 flex max-w-[calc(100%-1rem)] -translate-x-1/2 items-center gap-0.5 rounded-pill bg-dock px-2 py-2 shadow-dock backdrop-blur-md sm:gap-1 sm:px-3">
      {dock.map(({ id, label, icon: Icon }) => <Tooltip key={id} label={id === "sync" && !googleEnabled ? "Google 未启用 · 仅本地保存" : label}>
        <Button variant={id === "desk" && route.desk ? "secondary" : "ghost"} aria-label={label}
          aria-haspopup={id === "desk" ? undefined : "dialog"} aria-current={id === "desk" && route.desk ? "page" : undefined}
          className="h-auto min-w-0 flex-col gap-0.5 px-1.5 py-1.5 text-[11px] md:flex-row md:gap-2 md:px-3 md:py-2 md:text-sm"
          onClick={() => {
            if (id === "desk") {
              if (!route.desk) openDesk();
            } else if (id === "settings") openSettings();
            else if (id === "candidates") openCandidates();
            else setOverlay(id);
          }}>
          <Icon className="size-4 shrink-0" /><span className="whitespace-nowrap max-[380px]:sr-only">{label}
            {id === "candidates" && !!overview?.candidate_count && <span className="hidden md:inline"> · {overview.candidate_count}</span>}
          </span>
        </Button>
      </Tooltip>)}
    </nav>}
    {overlay === "brief" && <Sheet title="每日简报" onClose={close}><BriefPanel overview={overview} refresh={refresh} /></Sheet>}
    {overlay === "assistant" && <Sheet title="AI 助手" onClose={close}><AssistantPanel /></Sheet>}
    {overlay === "import" && <Sheet title="智能导入" onClose={close}><ImportPanel overview={overview} setup={setup} refresh={refresh} openSettings={() => openSettings()} openCandidates={openCandidates} /></Sheet>}
    {overlay === "candidates" && <Dialog title="候选卡" onClose={close} wide><ImportCandidates overview={overview} message={candidateMessage} refresh={refresh}
      openCard={id => { close(); openCard(id); }} locateSource={(id, kind) => {
        const target = (kind === "task" ? overview?.tasks.items : kind === "event" ? overview?.calendar_events : [])
          ?.find(item => item.id === id);
        if (target) { schedule(target); return; }
        close();
        setLocatedSource("");
        requestAnimationFrame(() => setLocatedSource(id));
      }} /></Dialog>}
    {overlay === "sync" && <Dialog title="手动 Google 同步" onClose={close}><SyncPanel overview={overview} driveEnabled={driveEnabled} refresh={refresh} /></Dialog>}
    {overlay === "settings" && <Dialog title="设置" onClose={close} wide><SettingsPanel setup={setup} overview={overview} refresh={refresh} initial={settingsTab} /></Dialog>}
    {overlay === "create" && overview && <Dialog title="新建事务" onClose={close}><UnifiedCreatePanel initialTab={createTab}
      categories={overview.categories} initialCategory={category.startsWith("@") ? undefined : category} timeZone={overview.time_zone}
      googleAllowed={!!google?.enabled && !!google.available && setup?.settings.schedule_mode === "google"}
      onCardDone={async id => { await refresh(); openCard(id); }} onScheduleDone={changed} /></Dialog>}
    {overlay === "category" && overview && <Dialog title="管理分类" onClose={close}><CategoryForm categories={overview.categories}
      done={async () => { setCategory("@all"); await changed(); }} /></Dialog>}
    {overlay === "schedule" && overview && <Dialog title="编辑日程" onClose={close}><ScheduleForm source={source} categories={overview.categories} timeZone={overview.time_zone}
      googleAllowed={!!google?.enabled && !!google.available && setup?.settings.schedule_mode === "google"} done={changed} /></Dialog>}
    {overlay === "terminal" && terminal && <Dialog title="助手终端" onClose={close} wide>
      <Suspense fallback={<Notice>正在载入终端…</Notice>}><SessionTerminal key={terminal.session_id} session={sessions.find(item => item.session_id === terminal.session_id) || terminal} reload={async () => { await Promise.all([refresh(), refreshDispatch()]); }} /></Suspense>
    </Dialog>}
    {overlay === "setup" && <Dialog title={setupStep === 0 ? "开始使用个人工作台" : "添加第一项事务"} onClose={close}>
      <div className="grid gap-3">
        <Notice>{setupStep === 0 ? "可直接在本机保存行动卡和日程。微信、Google 和模型服务可在设置中开启。" :
          "用行动卡记录要推进的事，用日程记录活动和待办。"}</Notice>
        {onboarding.error && <Notice error>{onboarding.error}</Notice>}
        {setupStep === 0 ? <div className="flex flex-wrap justify-end gap-2">
          <Button variant="ghost" onClick={() => openSettings()}>打开设置</Button>
          <Button onClick={() => setSetupStep(1)}>开始使用</Button>
        </div> : <div className="flex flex-wrap justify-end gap-2">
          {([["稍后添加", undefined], ["新建日程", "schedule"], ["新建行动卡", "card"]] as const).map(([label, next]) =>
            <Button key={label} variant={next === "card" ? "primary" : "secondary"} disabled={onboarding.busy} onClick={() => void onboarding.run(async () => {
              await apiPost("/api/setup/complete");
              await refresh();
              setSource(undefined);
              if (!next) setOverlay(undefined);
              else openCreate(next);
            })}>{label}</Button>)}
        </div>}
      </div>
    </Dialog>}
  </>;
}
