import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { Category } from "@/lib/model";
import { cn } from "@/lib/utils";
import { Button, Dialog, useToast } from "@/components/ui";
import { Notice, useAction } from "./shared";

/** 删除分类的确认框（看板分类管理与日历分类列表共用，ADR-0030）。
 * 默认只删分类：卡片和日程转入“未分类”；第二项同时永久删除其下日程，每次都要重新选择，不记住上次的选择。 */
export function CategoryDeleteDialog({ category, close, deleted }: { category: Category; close: () => void; deleted: (id: string) => void | Promise<void> }) {
  const action = useAction();
  const toast = useToast();
  const [usage, setUsage] = useState<{ cards: number; entries: number }>();
  const [error, setError] = useState("");
  const [deleteEntries, setDeleteEntries] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    api.categoryUsage(category.id, controller.signal).then(result => {
      if (!controller.signal.aborted) setUsage(result.usage);
    }).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : String(reason));
    });
    return () => controller.abort();
  }, [category.id]);

  const option = (value: boolean, title: string, detail: string, danger?: boolean) => {
    const selected = deleteEntries === value;
    return <Button role="radio" aria-checked={selected} variant="ghost" disabled={action.busy || !usage}
      onClick={() => setDeleteEntries(value)} data-testid={value ? "delete-with-entries" : "delete-category-only"}
      className={cn("h-auto w-full items-start justify-start whitespace-normal rounded-md border px-3 py-2.5 text-left font-normal",
        selected ? (danger ? "border-destructive bg-destructive/5" : "border-primary bg-primary/5") : "border-hairline")}>
      <span className="grid gap-0.5">
        <span className="text-sm font-semibold text-foreground">{title}</span>
        <span className="text-xs leading-relaxed text-ink-secondary">{detail}</span>
      </span>
    </Button>;
  };

  return <Dialog title="删除分类" onClose={close}>
    <div className="grid gap-4" data-testid="category-delete-dialog" data-feature="BOARD-04.02 CAL-02.03">
      <p className="text-sm leading-relaxed">
        确定删除分类「{category.name}」？
        {usage ? `它现有 ${usage.cards} 张行动卡、${usage.entries} 条日程。` : error ? "" : "正在统计其下的卡片与日程…"}
      </p>
      {usage && <div role="radiogroup" aria-label="删除方式" className="grid gap-2">
        {option(false, "只删除分类", `${usage.cards} 张行动卡和 ${usage.entries} 条日程转入“未分类”，都不会被删除。`)}
        {option(true, "同时删除其下日程",
          `将永久删除 ${usage.entries} 条日程（重复日程整个系列一起删），无法恢复。${usage.cards} 张行动卡仍保留，转入“未分类”。`, true)}
      </div>}
      {deleteEntries && usage && <Notice error>此操作不可撤销：{usage.entries} 条日程将被永久删除。</Notice>}
      {(error || action.error) && <Notice error>{error || action.error}</Notice>}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={close} disabled={action.busy}>取消</Button>
        <Button disabled={action.busy || !usage} onClick={() => void action.run(async () => {
          await api.saveCategory({ action: "delete", id: category.id, delete_entries: deleteEntries });
          toast(deleteEntries ? "分类及其日程已删除" : "分类已删除");
          await deleted(category.id);
        })}>{action.busy ? "删除中…" : deleteEntries ? "删除分类和日程" : "删除分类"}</Button>
      </div>
    </div>
  </Dialog>;
}
