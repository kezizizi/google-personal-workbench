import { lazy, Suspense, useState, type ReactNode } from "react";
import type { Overview, Session, Setup, Source } from "@/lib/model";
import { overlayDefinition, type Overlay } from "@/lib/overlays";
import { Dialog, Sheet } from "./ui/overlays";
import { AssistantPanel, BriefPanel } from "@/components/AssistantPanels";
import { ImportPanel } from "@/components/ImportPanel";
import { ImportCandidates } from "@/components/ImportCandidates";
import { SettingsPanel } from "./SettingsPanels";
import { SyncPanel } from "./SyncPanel";
import { CategoryForm, ScheduleForm, UnifiedCreatePanel } from "@/components/BoardForms";
import { Notice } from "@/components/shared";
import { SetupWizard } from "@/components/SetupWizard";

const SessionTerminal = lazy(() => import("./SessionTerminal"));

interface Props {
  overlay?: Overlay; setOverlay: (overlay?: Overlay) => void; close: () => void;
  overview?: Overview; setup?: Setup; sessions: Session[]; terminal?: Session; source?: Source;
  candidateMessage: string; settingsTab: string; createTab: "card" | "schedule"; category: string;
  driveEnabled?: boolean; googleAllowed: boolean;
  refresh: () => Promise<void>; refreshDispatch: () => Promise<void>; changed: () => Promise<void>;
  openSettings: (tab?: string) => void; openCandidates: (message?: string) => void; openCard: (id: string) => void;
  schedule: (source: Source) => void; openCreate: (tab: "card" | "schedule") => void;
  setCategory: (category: string) => void; setLocatedSource: (id: string) => void; clearSource: () => void;
}

export function WorkbenchOverlays({ overlay, setOverlay, close, overview, setup, sessions, terminal, source,
  candidateMessage, settingsTab, createTab, category, driveEnabled, googleAllowed, refresh, refreshDispatch, changed,
  openSettings, openCandidates, openCard, schedule, openCreate, setCategory, setLocatedSource, clearSource }: Props) {
  const [setupResume, setSetupResume] = useState<number>();
  const definition = overlayDefinition(overlay, { overview: !!overview, terminal: !!terminal });
  if (!overlay || !definition) return null;

  const content: Record<Overlay, () => ReactNode> = {
    brief: () => <BriefPanel overview={overview} refresh={refresh} />,
    assistant: () => <AssistantPanel />,
    import: () => <ImportPanel overview={overview} setup={setup} refresh={refresh} openSettings={() => openSettings()} openCandidates={openCandidates} />,
    candidates: () => <ImportCandidates overview={overview} message={candidateMessage} refresh={refresh}
      openCard={id => { close(); openCard(id); }} locateSource={(id, kind) => {
        const target = (kind === "task" ? overview?.tasks.items : kind === "event" ? overview?.calendar_events : [])
          ?.find(item => item.id === id);
        if (target) { schedule(target); return; }
        close();
        setLocatedSource("");
        requestAnimationFrame(() => setLocatedSource(id));
      }} />,
    sync: () => <SyncPanel overview={overview} driveEnabled={driveEnabled} refresh={refresh} />,
    settings: () => <SettingsPanel setup={setup} overview={overview} refresh={refresh} initial={settingsTab} />,
    create: () => overview && <UnifiedCreatePanel initialTab={createTab}
      categories={overview.categories} initialCategory={category.startsWith("@") ? undefined : category} timeZone={overview.time_zone}
      googleAllowed={googleAllowed}
      onCardDone={async id => { await refresh(); openCard(id); }} onScheduleDone={changed} />,
    category: () => overview && <CategoryForm categories={overview.categories}
      done={async () => { setCategory("@all"); await changed(); }} />,
    schedule: () => overview && <ScheduleForm source={source} categories={overview.categories} timeZone={overview.time_zone}
      googleAllowed={googleAllowed} done={changed} />,
    terminal: () => terminal && <Suspense fallback={<Notice>正在载入终端…</Notice>}><SessionTerminal key={terminal.session_id} session={sessions.find(item => item.session_id === terminal.session_id) || terminal} reload={async () => { await Promise.all([refresh(), refreshDispatch()]); }} /></Suspense>,
    setup: () => <SetupWizard setup={setup} refresh={refresh} initialStep={setupResume}
        openSettings={(tab, resumeStep) => { setSetupResume(resumeStep); openSettings(tab); }} startWith={next => {
        setSetupResume(undefined);
        clearSource();
        if (next) openCreate(next); else close();
      }} />,
  };
  const onClose = overlay === "setup" ? () => { setSetupResume(undefined); close(); }
    : overlay === "settings" && setupResume !== undefined ? () => setOverlay("setup") : close;
  const Container = definition.kind === "sheet" ? Sheet : Dialog;
  return <Container key={overlay} title={definition.title} onClose={onClose} wide={definition.wide}>{content[overlay]()}</Container>;
}
