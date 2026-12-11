import type { ReactNode } from "react";
import type { Overview, Setup } from "@/lib/model";
import { overlayDefinition, type Overlay } from "@/lib/overlays";
import { Dialog, Sheet } from "@/components/ui";
import { BriefPanel } from "@/components/AssistantPanels";
import { CategoryForm, UnifiedCreatePanel } from "@/components/BoardForms";
import { NextCategoryDialog, NextCreateCardDialog } from "@/components/NextBoardDialogs";
import { CommandPalette } from "@/components/CommandPalette";
import { SetupWizard } from "@/components/SetupWizard";

interface Props {
  overlay?: Overlay; close: () => void;
  overview?: Overview; setup?: Setup;
  createTab: "card" | "schedule"; category: string;
  refresh: () => Promise<void>; changed: () => Promise<void>;
  openCard: (id: string) => void; openCreate: (tab: "card" | "schedule") => void;
  openCalendarCreate?: () => void;
  boardNext?: boolean;
  setCategory: (category: string) => void;
  view: string; cardId?: string;
}

/** 侧边面板与短对话框。页面内容不放这里：它们属于五个固定区域。 */
export function WorkbenchOverlays({ overlay, close, overview, setup, createTab, category,
  refresh, changed, openCard, openCreate, openCalendarCreate, boardNext, setCategory, view, cardId }: Props) {
  const definition = overlayDefinition(overlay, { overview: !!overview });
  if (!overlay || !definition) return null;

  if (boardNext && overlay === "create" && overview) {
    return <NextCreateCardDialog
      categories={overview.categories}
      initialCategory={category.startsWith("@") ? undefined : category}
      onClose={close}
      onDone={async id => { await refresh(); close(); openCard(id); }}
    />;
  }

  if (boardNext && overlay === "category" && overview) {
    return <NextCategoryDialog
      categories={overview.categories}
      onClose={close}
      onDone={async () => { setCategory("@all"); await changed(); }}
    />;
  }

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
      if (next === "schedule") {
        if (openCalendarCreate) openCalendarCreate();
        else location.hash = "#/calendar";
      } else if (next === "card") {
        openCreate("card");
      }
    }} />,
  };
  const Container = definition.kind === "sheet" ? Sheet : Dialog;
  return <Container key={overlay} title={definition.title} onClose={close} wide={definition.wide}>{content[overlay]()}</Container>;
}
