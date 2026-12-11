import { useEffect, useId, useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import { CATEGORY_ICONS } from "@/lib/icons";
import { cardStates, type Category } from "@/lib/model";
import { NEXT_CATEGORY_COLORS, resolveNextCategoryColorId } from "@/lib/nextBoardHelpers";
import { Notice, useAction } from "./shared";
import { NextButton, NextDialog, NextEmpty, NextSelect, NextDisabledReason } from "./next-ui";

function NativeModalDialog({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  return (
    <NextDialog title={title} onClose={onClose}>
      {children}
    </NextDialog>
  );
}

export function NextCreateCardDialog({
  categories,
  initialCategory,
  onClose,
  onDone,
}: {
  categories: Category[];
  initialCategory?: string;
  onClose: () => void;
  onDone: (id: string) => Promise<void>;
}) {
  const action = useAction();
  const [name, setName] = useState("");
  const [category, setCategory] = useState(initialCategory || categories[0]?.id || "");
  const [status, setStatus] = useState("pending");
  const [goal, setGoal] = useState("");
  const [cardId] = useState(() => "TASK-" + crypto.randomUUID());

  const nameId = useId();
  const catId = useId();
  const statusId = useId();
  const goalId = useId();
  const reasonId = useId();
  const missingName = !name.trim();

  return (
    <NativeModalDialog title="新建行动卡" onClose={onClose}>
      <form
        className="next-dialog-form"
        data-feature="BOARD-03.02"
        onSubmit={(event) => {
          event.preventDefault();
          if (missingName || action.busy) return;
          void action.run(async () => {
            const result = await api.saveProject({
              action: "create",
              id: cardId,
              name: name.trim(),
              category,
              status,
              goal: goal.trim(),
            });
            await onDone(result.id);
          });
        }}
      >
        <div className="next-field-group">
          <label htmlFor={nameId} className="next-field-label">
            行动卡标题
          </label>
          <input
            id={nameId}
            className="next-field-input"
            autoFocus
            required
            value={name}
            placeholder="输入简明事务名称"
            onChange={(event) => setName(event.target.value)}
          />
        </div>

        <div className="next-field-row-2">
          <div className="next-field-group">
            <label htmlFor={catId} className="next-field-label">
              分类
            </label>
            <NextSelect
              id={catId}
              value={category}
              onChange={(event) => setCategory(event.target.value)}
            >
              {!categories.length && <option value="">未分类</option>}
              {categories.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </NextSelect>
          </div>
          <div className="next-field-group">
            <label htmlFor={statusId} className="next-field-label">
              状态
            </label>
            <NextSelect
              id={statusId}
              value={status}
              onChange={(event) => setStatus(event.target.value)}
            >
              {Object.entries(cardStates).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </NextSelect>
          </div>
        </div>

        <div className="next-field-group">
          <label htmlFor={goalId} className="next-field-label">
            目标
          </label>
          <textarea
            id={goalId}
            className="next-field-textarea"
            rows={3}
            value={goal}
            placeholder="希望达成什么结果"
            onChange={(event) => setGoal(event.target.value)}
          />
        </div>

        {action.error && <Notice error>{action.error}</Notice>}

        <div className="next-dialog-footer">
          {missingName && (
            <NextDisabledReason id={reasonId}>
              填写行动卡标题后可创建
            </NextDisabledReason>
          )}
          <div className="next-dialog-footer-actions">
            <NextButton variant="secondary" onClick={onClose} disabled={action.busy}>
              取消
            </NextButton>
            <NextButton
              type="submit"
              variant="primary"
              disabled={action.busy || missingName}
              aria-describedby={missingName ? reasonId : undefined}
            >
              {action.busy ? "创建中…" : "新建行动卡"}
            </NextButton>
          </div>
        </div>
      </form>
    </NativeModalDialog>
  );
}

export function NextCategoryDialog({
  categories,
  onClose,
  onDone,
}: {
  categories: Category[];
  onClose: () => void;
  onDone: () => Promise<void>;
}) {
  const action = useAction();
  const [mode, setMode] = useState<"edit" | "delete">("edit");
  const [selected, setSelected] = useState("");
  const [name, setName] = useState("");
  const [icon, setIcon] = useState("leaf");
  const [color, setColor] = useState<string>("teal");

  const [usage, setUsage] = useState<{ cards: number; entries: number }>();
  const [usageError, setUsageError] = useState("");
  const [deleteEntries, setDeleteEntries] = useState(false);

  const selectId = useId();
  const nameId = useId();
  const reasonId = useId();
  const deleteReasonId = useId();
  const missingName = !name.trim();
  const selectedCategory = categories.find((item) => item.id === selected);

  useEffect(() => {
    if (mode !== "delete" || !selected) return;
    setUsage(undefined);
    setUsageError("");
    setDeleteEntries(false);
    const controller = new AbortController();
    api
      .categoryUsage(selected, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) setUsage(result.usage);
      })
      .catch((reason) => {
        if (!controller.signal.aborted) {
          setUsageError(reason instanceof Error ? reason.message : String(reason));
        }
      });
    return () => controller.abort();
  }, [mode, selected]);

  return (
    <NativeModalDialog title={mode === "delete" ? "删除分类" : "管理分类"} onClose={onClose}>
      {mode === "edit" ? (
        <form
          className="next-dialog-form"
          data-feature="BOARD-04.01"
          onSubmit={(event) => {
            event.preventDefault();
            if (missingName || action.busy) return;
            void action.run(async () => {
              await api.saveCategory({
                action: selected ? "rename" : "create",
                id: selected || undefined,
                name: name.trim(),
                icon,
                color,
              });
              await onDone();
            });
          }}
        >
          <div className="next-field-group">
            <label htmlFor={selectId} className="next-field-label">
              分类
            </label>
            <NextSelect
              id={selectId}
              value={selected}
              onChange={(event) => {
                const next = categories.find((item) => item.id === event.target.value);
                setSelected(event.target.value);
                setName(next?.name || "");
                setIcon(next?.icon || "leaf");
                setColor(next ? resolveNextCategoryColorId(next.color) : "teal");
              }}
            >
              <option value="">添加分类</option>
              {categories.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </NextSelect>
          </div>

          <div className="next-field-group">
            <label htmlFor={nameId} className="next-field-label">
              分类名称
            </label>
            <input
              id={nameId}
              className="next-field-input"
              autoFocus
              required
              value={name}
              placeholder="输入分类名称"
              onChange={(event) => setName(event.target.value)}
            />
          </div>

          <div className="next-field-group">
            <span className="next-field-label">选择图标</span>
            <div className="next-icon-grid" role="group" aria-label="选择图标">
              {CATEGORY_ICONS.map((item) => {
                const Icon = item.icon;
                const active = icon === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    className="next-icon-choice"
                    aria-pressed={active}
                    aria-label={item.label}
                    title={item.label}
                    onClick={() => setIcon(item.id)}
                  >
                    <Icon className="size-4" aria-hidden="true" />
                  </button>
                );
              })}
            </div>
          </div>

          <div className="next-field-group">
            <span className="next-field-label">分类颜色</span>
            <div className="next-color-grid" role="group" aria-label="分类颜色">
              {NEXT_CATEGORY_COLORS.map((item) => {
                const active = color === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    className="next-color-choice"
                    aria-pressed={active}
                    aria-label={item.label}
                    title={item.label}
                    style={{ backgroundColor: `var(${item.cssVar})` }}
                    onClick={() => setColor(item.id)}
                  />
                );
              })}
            </div>
          </div>

          {action.error && <Notice error>{action.error}</Notice>}

          <div className="next-dialog-footer">
            {missingName && (
              <NextDisabledReason id={reasonId}>
                输入分类名称后可{selected ? "保存" : "添加"}
              </NextDisabledReason>
            )}
            <div className="next-dialog-footer-actions">
              {selected && (
                <NextButton
                  data-feature="BOARD-04.02"
                  variant="danger-outline"
                  disabled={action.busy}
                  onClick={() => setMode("delete")}
                >
                  删除分类
                </NextButton>
              )}
              <NextButton variant="secondary" onClick={onClose} disabled={action.busy}>
                取消
              </NextButton>
              <NextButton
                type="submit"
                variant="primary"
                disabled={action.busy || missingName}
                aria-describedby={missingName ? reasonId : undefined}
              >
                {action.busy ? "保存中…" : selected ? "保存分类" : "添加分类"}
              </NextButton>
            </div>
          </div>
        </form>
      ) : (
        <div className="next-dialog-form" data-testid="category-delete-dialog" data-feature="BOARD-04.02">
          <NextEmpty variant="plain">
            确定删除分类「{selectedCategory?.name || name}」？
            {usage
              ? `它现有 ${usage.cards} 张行动卡、${usage.entries} 条日程。`
              : usageError
                ? ""
                : "正在统计其下的卡片与日程…"}
          </NextEmpty>

          {usage && (
            <div role="radiogroup" aria-label="删除方式" className="next-delete-options">
              <button
                type="button"
                role="radio"
                aria-checked={!deleteEntries}
                disabled={action.busy}
                data-testid="delete-category-only"
                className="next-delete-option"
                onClick={() => setDeleteEntries(false)}
              >
                <span className="next-delete-option-title">只删除分类</span>
                <span className="next-delete-option-detail">
                  {usage.cards} 张行动卡和 {usage.entries} 条日程转入“未分类”，都不会被删除。
                </span>
              </button>

              <button
                type="button"
                role="radio"
                aria-checked={deleteEntries}
                disabled={action.busy}
                data-testid="delete-with-entries"
                className="next-delete-option is-danger"
                onClick={() => setDeleteEntries(true)}
              >
                <span className="next-delete-option-title">同时删除其下日程</span>
                <span className="next-delete-option-detail">
                  将永久删除 {usage.entries} 条日程（重复日程整个系列一起删），无法恢复。{usage.cards} 张行动卡仍保留，转入“未分类”。
                </span>
              </button>
            </div>
          )}

          {deleteEntries && usage && (
            <div className="next-alert-danger">此操作不可撤销：{usage.entries} 条日程将被永久删除。</div>
          )}

          {(usageError || action.error) && <Notice error>{usageError || action.error}</Notice>}

          <div className="next-dialog-footer">
            {!usage && !usageError && (
              <NextDisabledReason id={deleteReasonId}>
                正在统计分类用量，请稍候
              </NextDisabledReason>
            )}
            <div className="next-dialog-footer-actions">
              <NextButton
                autoFocus
                variant="secondary"
                disabled={action.busy}
                onClick={() => setMode("edit")}
              >
                取消
              </NextButton>
              <NextButton
                variant="danger-solid"
                disabled={action.busy || !usage}
                aria-describedby={!usage ? deleteReasonId : undefined}
                onClick={() =>
                  void action.run(async () => {
                    await api.saveCategory({
                      action: "delete",
                      id: selected,
                      delete_entries: deleteEntries,
                    });
                    await onDone();
                  })
                }
              >
                {action.busy ? "删除中…" : deleteEntries ? "删除分类和日程" : "删除分类"}
              </NextButton>
            </div>
          </div>
        </div>
      )}
    </NativeModalDialog>
  );
}
