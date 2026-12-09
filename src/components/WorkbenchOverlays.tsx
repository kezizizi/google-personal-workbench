import type { ReactNode } from "react";
import type { Overview, Setup, Source } from "@/lib/model";
import { overlayDefinition, type Overlay } from "@/lib/overlays";
import { Dialog, Sheet } from "@/components/ui";
import { AssistantPanel, BriefPanel } from "@/components/AssistantPanels";
import { CategoryForm, ScheduleForm, UnifiedCreatePanel } from "@/components/BoardForms";
import { SetupWizard } from "@/components/SetupWizard";

interface Props {
  overlay?: Overlay; close: () => void;
  overview?: Overview; setup?: Setup; source?: Source;
  createTab: "card" | "schedule"; category: string; googleAllowed: boolean; setupResume?: number;
  refresh: () => Promise<void>; changed: () => Promise<void>;
  /** 设置向导去设置区域办一件事，回来时从 `resumeStep` 继续。 */
  leaveSetup: (tab: string, resumeStep: number) => void;
  openCard: (id: string) => void; openCreate: (tab: "card" | "schedule") => void;
  setCategory: (category: string) => void; clearSource: () => void;
}

/** 侧边面板与短对话框。页面内容不放这里：它们属于五个固定区域。 */
export function WorkbenchOverlays({ overlay, close, overview, setup, source, createTab, category, googleAllowed, setupResume,
  refresh, changed, leaveSetup, openCard, openCreate, setCategory, clearSource }: Props) {
  const definition = overlayDefinition(overlay, { overview: !!overview });
  if (!overlay || !definition) return null;

  const content: Record<Overlay, () => ReactNode> = {
    brief: () => <BriefPanel overview={overview} refresh={refresh} />,
    assistant: () => <AssistantPanel />,
    create: () => overview && <UnifiedCreatePanel initialTab={createTab}
      categories={overview.categories} initialCategory={category.startsWith("@") ? undefined : category} timeZone={overview.time_zone}
      googleAllowed={googleAllowed}
      onCardDone={async id => { await refresh(); openCard(id); }} onScheduleDone={changed} />,
    category: () => overview && <CategoryForm categories={overview.categories}
      done={async () => { setCategory("@all"); await changed(); }} />,
    schedule: () => overview && <ScheduleForm source={source} categories={overview.categories} timeZone={overview.time_zone}
      googleAllowed={googleAllowed} done={changed} />,
    setup: () => <SetupWizard setup={setup} refresh={refresh} initialStep={setupResume} openSettings={leaveSetup} startWith={next => {
      clearSource();
      close();
      if (next) openCreate(next);
    }} />,
  };
  const Container = definition.kind === "sheet" ? Sheet : Dialog;
  return <Container key={overlay} title={definition.title} onClose={close} wide={definition.wide}>{content[overlay]()}</Container>;
}
