import {
  ArrowLeft,
  BookOpen,
  CalendarDays,
  Inbox as InboxIcon,
  LayoutGrid,
  Leaf,
  Send,
  Settings,
  Sparkles,
} from "lucide-react";
import type { ShellPageProps } from "@/lib/pageRegistry";
import { registerNextPage } from "@/lib/pageSwitch";
import type { Region } from "@/lib/routes";
import { Button } from "@/components/ui";
import { Notice } from "@/components/shared";
import { NextButton } from "./next-ui";

const REGION_NAV: { region: Region; label: string; icon: typeof LayoutGrid }[] = [
  { region: "board", label: "看板", icon: LayoutGrid },
  { region: "calendar", label: "日历", icon: CalendarDays },
  { region: "inbox", label: "收件箱", icon: InboxIcon },
  { region: "dispatch", label: "派单", icon: Send },
  { region: "settings", label: "设置", icon: Settings },
];

export function NextShell({
  title,
  back,
  headerActions,
  activeRegion,
  cardId,
  candidateCount,
  openTool,
  error,
  loading,
  refresh,
  children,
}: ShellPageProps) {
  return (
    <div className="ui-shell-next next-app-shell">
      <aside className="next-app-sidebar">
        <a
          href="#/"
          data-feature="SHELL-01.01"
          className="next-brand-link"
          aria-label="个人工作台"
          title="个人工作台"
        >
          <span className="next-brand-mark" aria-hidden="true">
            <Leaf className="size-4" strokeWidth={2} />
          </span>
          <span className="next-brand-label">个人工作台</span>
        </a>
        <nav aria-label="工作台区域" data-feature="SHELL-01.02" className="next-region-nav">
          {REGION_NAV.map(({ region, label, icon: Icon }) => {
            const active = activeRegion === region;
            return (
              <a
                key={region}
                href={region === "board" ? "#/" : `#/${region}`}
                aria-current={active && !cardId ? "page" : undefined}
                aria-label={region === "inbox" && !!candidateCount ? `${label} ${candidateCount} 件待处理` : label}
                title={label}
                className="next-region-link"
              >
                <Icon className="size-5 md:size-4" strokeWidth={2} aria-hidden="true" />
                <span className="next-nav-label">{label}</span>
                {region === "inbox" && !!candidateCount && (
                  <span data-feature="SHELL-01.03" className="next-nav-badge tabular-nums">
                    {candidateCount}
                  </span>
                )}
              </a>
            );
          })}
        </nav>
      </aside>

      <div className="next-app-main-wrap">
        <header className="next-page-header">
          <div className="next-page-header-inner">
            {back ? (
              <a href="#/" data-feature="SHELL-02.01" className="next-back-link">
                <ArrowLeft className="size-4" strokeWidth={2} aria-hidden="true" />
                <span>返回看板</span>
              </a>
            ) : (
              <h1 className="next-page-h1">{title}</h1>
            )}

            <div className="next-header-actions">
              {headerActions}
              <NextButton
                data-feature="SHELL-03.01"
                variant="secondary" size="sm"
                aria-label="每日简报"
                title="每日简报"
                aria-haspopup="dialog"
                onClick={() => openTool("brief")}
              >
                <BookOpen className="size-4" strokeWidth={2} aria-hidden="true" />
                <span className="next-header-label">每日简报</span>
              </NextButton>
              <NextButton
                data-feature="SHELL-04.01"
                variant="secondary" size="sm"
                aria-label="命令面板 Ctrl+K"
                title="命令面板 (Ctrl+K)"
                aria-haspopup="dialog"
                aria-keyshortcuts="Control+K Meta+K"
                onClick={() => openTool("palette")}
              >
                <Sparkles className="size-4" strokeWidth={2} aria-hidden="true" />
                <span className="next-header-label">命令面板</span>
                <span className="next-kbd-hint tabular-nums" aria-hidden="true">
                  Ctrl+K
                </span>
              </NextButton>
            </div>
          </div>
        </header>

        <main className="next-page-container">
          {error && (
            <div data-feature="SHELL-06.01" className="flex flex-wrap items-center gap-2">
              <Notice error>{error}</Notice>
              <Button variant="secondary" onClick={() => void refresh()}>
                重新连接
              </Button>
            </div>
          )}
          {loading && !error && <Notice>正在读取工作台…</Notice>}
          {children}
        </main>
      </div>
    </div>
  );
}

registerNextPage("shell", NextShell);
