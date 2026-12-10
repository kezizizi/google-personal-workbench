import type { ReactNode } from "react";
import type { Overview, Setup } from "@/lib/model";
import { overlayDefinition, type Overlay } from "@/lib/overlays";
import { Dialog, Sheet } from "@/components/ui";
import { BriefPanel } from "@/components/AssistantPanels";
import { CategoryForm, UnifiedCreatePanel } from "@/components/BoardForms";
import { CommandPalette } from "@/components/CommandPalette";
import { SetupWizard } from "@/components/SetupWizard";

interface Props {
  overlay?: Overlay; close: () => void;
  overview?: Overview; setup?: Setup;
  createTab: "card" | "schedule"; category: string;
  refresh: () => Promise<void>; changed: () => Promise<void>;
  openCard: (id: string) => void; openCreate: (tab: "card" | "schedule") => void;
  setCategory: (category: string) => void;
  view: string; cardId?: string;
}

/** 侧边面板与短对话框。页面内容不放这里：它们属于五个固定区域。 */
export function WorkbenchOverlays({ overlay, close, overview, setup, createTab, category,
  refresh, changed, openCard, openCreate, setCategory, view, cardId }: Props) {
  const definition = overlayDefinition(overlay, { overview: !!overview });
  if (!overlay || !definition) return null;

  const content: Record<Overlay, () => ReactNode> = {
    brief: () => <BriefPanel overview={overview} model={setup?.background_model_label} refresh={refresh} />,
    palette: () => <CommandPalette view={view} cardId={cardId} refresh={refresh} />,
    create: () => overview && <UnifiedCreatePanel initialTab={createTab}
      categories={overview.categories} initialCategory={category.startsWith("@") ? undefined : category} timeZone={overview.time_zone}
      onCardDone={async id => { await refresh(); openCard(id); }} onScheduleDone={changed} />,
    category: () => overview && <CategoryForm categories={overview.categories}
      done={async () => { setCategory("@all"); await changed(); }} />,
    setup: () => <SetupWizard setup={setup} refresh={refresh} startWith={next => {
      close();
      if (next) openCreate(next);
    }} />,
  };
  const Container = definition.kind === "sheet" ? Sheet : Dialog;
  return <Container key={overlay} title={definition.title} onClose={close} wide={definition.wide}>{content[overlay]()}</Container>;
}
