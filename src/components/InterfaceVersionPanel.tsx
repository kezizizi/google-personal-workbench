import { useEffect, useState } from "react";
import { ensureTestPlaceholders } from "@/lib/pageRegistry";
import {
  PAGE_SWITCH_ITEMS,
  hasNextPage,
  readPageVersions,
  subscribePageVersions,
  writePageVersion,
  type PageSwitchId,
  type PageVersion,
} from "@/lib/pageSwitch";
import { cn } from "@/lib/utils";

/** 设置页中的“界面版本”区域：按页切换旧版 / 新版，尚未实现的新版显示不可选并注明“尚未提供”。 */
export function InterfaceVersionPanel() {
  ensureTestPlaceholders();
  const [versions, setVersions] = useState(() => readPageVersions());

  useEffect(() => {
    setVersions(readPageVersions());
    return subscribePageVersions(() => setVersions(readPageVersions()));
  }, []);

  function selectVersion(id: PageSwitchId, nextVersion: PageVersion) {
    if (nextVersion === "next" && !hasNextPage(id)) return;
    writePageVersion(id, nextVersion);
    setVersions(readPageVersions());
  }

  return <section className="grid gap-3" aria-label="界面版本">
    <div className="grid gap-1">
      <h2 className="section-title">界面版本</h2>
      <p className="text-sm text-ink-secondary">按页面选择旧版或新版界面，设置仅保存在当前浏览器。新版尚未完成的页面暂不可选。</p>
    </div>
    <ul className="divide-y divide-hairline rounded-md border border-hairline bg-card">
      {PAGE_SWITCH_ITEMS.map(item => {
        const available = hasNextPage(item.id);
        const current: PageVersion = available && versions[item.id] === "next" ? "next" : "legacy";
        const unavailableId = `${item.id}-unavailable`;
        return <li key={item.id} className="flex flex-col gap-2 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0 grid gap-0.5">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-medium text-foreground">{item.label}</span>
              {!available && <span id={unavailableId} className="text-xs text-ink-muted">尚未提供</span>}
            </div>
            <p className="text-xs text-ink-muted">{item.description}</p>
          </div>
          <div role="radiogroup" aria-label={`${item.label}界面版本`}
            className="inline-flex shrink-0 self-start rounded-md border border-hairline bg-canvas p-0.5 sm:self-auto">
            <button type="button" role="radio" aria-checked={current === "legacy"}
              onClick={() => selectVersion(item.id, "legacy")}
              className={cn("min-h-8 rounded-sm px-3 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary",
                current === "legacy" ? "bg-card font-semibold text-foreground shadow-raised" : "text-ink-secondary hover:text-foreground")}>
              旧版
            </button>
            <button type="button" role="radio" aria-checked={current === "next"}
              disabled={!available}
              aria-describedby={!available ? unavailableId : undefined}
              onClick={() => selectVersion(item.id, "next")}
              className={cn("min-h-8 rounded-sm px-3 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary",
                !available ? "cursor-not-allowed text-ink-faint" :
                  current === "next" ? "bg-card font-semibold text-foreground shadow-raised" : "text-ink-secondary hover:text-foreground")}>
              新版
            </button>
          </div>
        </li>;
      })}
    </ul>
  </section>;
}
