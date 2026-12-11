import type { ComponentType, PointerEvent as ReactPointerEvent, ReactNode } from "react";
import type { ActiveDrag, DragPayload } from "@/components/BoardDrag";
import { Button } from "@/components/ui";
import type { Category, Overview, Project, Setup } from "@/lib/model";
import type { Overlay } from "@/lib/overlays";
import {
  PAGE_SWITCH_ITEMS,
  getNextPage,
  hasNextPage,
  registerNextPage,
  resolvePageVersion,
  writePageVersion,
  type PageSwitchId,
  type PageVersions,
} from "@/lib/pageSwitch";
import type { Region } from "@/lib/routes";

export interface ShellPageProps {
  title: string;
  back?: boolean;
  headerActions?: ReactNode;
  activeRegion: Region;
  cardId?: string;
  candidateCount?: number;
  openTool: (id: Overlay) => void;
  error?: string;
  loading?: boolean;
  refresh: () => Promise<void>;
  children: ReactNode;
}

export interface BoardPageProps {
  overview: Overview;
  pins: string[];
  ordering: string[];
  ongoingOrdering: string[];
  category: string;
  setCategory: (value: string) => void;
  status: string;
  search: string;
  openCard: (id: string, dispatch?: boolean) => void;
  pinCard: (id: string) => void;
  unpinCard: (id: string) => void;
  completeCard: (card: Project) => void;
  openCreate: (tab?: "card" | "schedule") => void;
  openCategoryOverlay: () => void;
  activeDrag?: ActiveDrag;
  beginDrag: (payload: DragPayload, event: ReactPointerEvent<HTMLElement>) => void;
  onMoveCard?: (kind: "pins" | "ongoing", ids: string[], from: number, to: number) => void;
}

export interface CardPageProps {
  card?: Project;
  overview: Overview;
  openDesk: (id?: string, runId?: string) => void;
  selectedAssistantKeys?: string[];
  dispatchFirst?: boolean;
  calendarRevision: number;
  dispatchRevision: number;
  openCalendarEntry: (entryId: string) => void;
  refresh: () => Promise<void>;
  refreshDispatch: () => Promise<void>;
  close: () => void;
  pinned: boolean;
  pinDisabled: boolean;
  onPin: (checked: boolean) => void;
  headerSlot?: HTMLDivElement | null;
}

export interface DispatchPageProps {
  projects: Project[];
  cardId: string;
  runId: string;
  open: (id?: string, runId?: string) => void;
  openCard: (id: string, dispatch?: boolean) => void;
}

export interface CalendarPageProps {
  categories: Category[];
  cards: Project[];
  zone?: string;
  revision: number;
  creating: boolean;
  closeCreate: () => void;
  locate: string;
  clearLocation: () => void;
  openCard: (id: string) => void;
  categoryDeleted: () => Promise<void>;
}

export interface InboxPageProps {
  overview: Overview;
  setup?: Setup;
  candidateMessage: string;
  setCandidateMessage: (message: string) => void;
  refresh: () => Promise<void>;
  openCard: (id: string) => void;
  openEntry: (id: string) => void;
  openSettings: () => void;
  headerSlot?: HTMLDivElement | null;
}

export interface SettingsPageProps {
  setup?: Setup;
  refresh: () => Promise<void>;
  tab?: string;
}

export interface PageComponentMap {
  shell: ShellPageProps;
  board: BoardPageProps;
  card: CardPageProps;
  dispatch: DispatchPageProps;
  calendar: CalendarPageProps;
  inbox: InboxPageProps;
  settings: SettingsPageProps;
}

declare global {
  interface Window {
    __WORKBENCH_ENABLE_NEXT_PLACEHOLDERS__?: boolean;
  }
}

let placeholdersRegistered = false;

function makePlaceholder(id: PageSwitchId, label: string) {
  if (id === "shell") {
    return function NextShellPlaceholder(props: ShellPageProps) {
      return <div className="min-h-dvh bg-canvas" data-testid="next-page-placeholder" data-page-switch="shell">
        <header className="border-b border-hairline bg-card px-4 py-3 md:px-8">
          <div className="mx-auto flex max-w-page items-center justify-between gap-3">
            <span className="text-sm font-semibold">新版占位：导航框架</span>
            <Button size="sm" variant="secondary" onClick={() => writePageVersion("shell", "legacy")}>切回旧版</Button>
          </div>
        </header>
        <main className="mx-auto grid max-w-page gap-4 px-4 pb-8 pt-5 md:px-8">{props.children}</main>
      </div>;
    };
  }
  return function NextPagePlaceholder() {
    return <section className="surface-panel grid gap-3" data-testid="next-page-placeholder" data-page-switch={id}>
      <h2 className="section-title">新版占位：{label}</h2>
      <p className="text-sm text-ink-secondary">当前仅用于测试按页新旧开关的占位视图。</p>
      <div>
        <Button size="sm" variant="secondary" onClick={() => writePageVersion(id, "legacy")}>切回旧版</Button>
      </div>
    </section>;
  };
}

/** 仅在测试标记开启时注册占位新版组件；正常用户运行时全部显示“尚未提供”。 */
export function ensureTestPlaceholders(): void {
  if (placeholdersRegistered) return;
  if (typeof window === "undefined" || window.__WORKBENCH_ENABLE_NEXT_PLACEHOLDERS__ !== true) return;
  placeholdersRegistered = true;
  for (const item of PAGE_SWITCH_ITEMS) {
    if (!hasNextPage(item.id)) {
      registerNextPage(item.id, makePlaceholder(item.id, item.label));
    }
  }
}

/** 后续页面票通过此函数注册新版组件即可接入按页开关。 */
export function registerNextPageComponent<K extends PageSwitchId>(
  id: K,
  component: ComponentType<PageComponentMap[K]>,
): void {
  registerNextPage(id, component);
}

export function resolvePageComponent<K extends PageSwitchId>(
  id: K,
  versions: PageVersions,
  LegacyComponent: ComponentType<PageComponentMap[K]>,
): ComponentType<PageComponentMap[K]> {
  ensureTestPlaceholders();
  if (resolvePageVersion(id, versions) === "next") {
    const nextComponent = getNextPage<ComponentType<PageComponentMap[K]>>(id);
    if (nextComponent) return nextComponent;
  }
  return LegacyComponent;
}
