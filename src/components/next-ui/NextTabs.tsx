import { useEffect, useRef, type HTMLAttributes, type KeyboardEvent, type ReactNode } from "react";
import { cn } from "@/lib/utils";

export interface NextTabItem {
  id: string;
  label: ReactNode;
  /** 对应面板元素 id，写入 aria-controls。 */
  panelId?: string;
  disabled?: boolean;
}

export interface NextTabsProps extends Omit<HTMLAttributes<HTMLDivElement>, "onChange" | "role"> {
  tabs: NextTabItem[];
  value: string;
  onValueChange: (id: string) => void;
  "aria-label": string;
}

// 键盘切换后要聚焦的标签 id。页面可能在两处渲染同一标签栏（切换后原标签栏被卸载），
// 所以用模块级变量跨实例传递，由当前挂载的标签栏在提交后聚焦。
let pendingFocusId: string | null = null;

/** 标签页（role="tablist"）：选中态按 DESIGN.md §2.2；左右方向键、Home/End 切换。 */
export function NextTabs({ tabs, value, onValueChange, className, ...props }: NextTabsProps) {
  const listRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (pendingFocusId !== value) return;
    pendingFocusId = null;
    listRef.current?.querySelector<HTMLButtonElement>(`[data-tab-id="${CSS.escape(value)}"]`)?.focus();
  });

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    const enabled = tabs.filter((tab) => !tab.disabled);
    if (!enabled.length) return;
    event.preventDefault();
    const current = enabled.findIndex((tab) => tab.id === value);
    let next = current;
    if (event.key === "Home") next = 0;
    else if (event.key === "End") next = enabled.length - 1;
    else if (event.key === "ArrowRight") next = (current + 1) % enabled.length;
    else next = (current - 1 + enabled.length) % enabled.length;
    const target = enabled[next];
    pendingFocusId = target.id;
    onValueChange(target.id);
  }

  return (
    <div ref={listRef} role="tablist" className={cn("next-tabs-bar", className)} onKeyDown={onKeyDown} {...props}>
      {tabs.map((tab) => {
        const selected = tab.id === value;
        return (
          <button
            key={tab.id}
            id={`next-tab-${tab.id}`}
            data-tab-id={tab.id}
            type="button"
            role="tab"
            aria-selected={selected}
            aria-controls={tab.panelId}
            tabIndex={selected ? 0 : -1}
            disabled={tab.disabled}
            className="next-tab-btn"
            onClick={() => onValueChange(tab.id)}
          >
            {tab.label}
          </button>
        );
      })}
    </div>
  );
}
