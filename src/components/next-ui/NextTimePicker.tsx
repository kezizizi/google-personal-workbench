import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Clock } from "lucide-react";
import { addMinutesToTime, buildTimeOptions, parseTimeInput, stepTime } from "@/lib/nextTime";
import { NextButton } from "./NextButton";
import { NextReason } from "./NextReason";
import { isPopoverOpen, placePopoverFallback } from "./popover";

export interface NextTimePickerProps {
  /** HH:MM；空字符串表示未设置。 */
  value: string;
  onChange: (value: string) => void;
  label?: string;
  disabled?: boolean;
  /** 显示「+30 分钟 / +1 小时 / +2 小时」偏移按钮（用于由开始时间推结束时间）。 */
  offsets?: boolean;
}

const OFFSETS = [
  { minutes: 30, label: "+30 分钟" },
  { minutes: 60, label: "+1 小时" },
  { minutes: 120, label: "+2 小时" },
];

/** 时间选择器：可直接键入（9:5、0930、14 都识别）、↑/↓ 按 15 分钟一档、下拉 15 分钟档位、偏移按钮。 */
export function NextTimePicker({ value, onChange, label = "时间", disabled, offsets }: NextTimePickerProps) {
  const uid = useId();
  const listId = `next-time-list-${uid}`;
  const errorId = `next-time-error-${uid}`;
  const [draft, setDraft] = useState(value);
  const [invalid, setInvalid] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const toggleRef = useRef<HTMLButtonElement>(null);
  const popRef = useRef<HTMLDivElement>(null);
  const options = useMemo(buildTimeOptions, []);
  const [listOpen, setListOpen] = useState(false);
  const pickedRef = useRef(false);

  useEffect(() => {
    setDraft(value);
    setInvalid(false);
  }, [value]);

  const commitRef = useRef<(text: string) => void>(() => undefined);
  const draftRef = useRef(draft);
  draftRef.current = draft;

  useEffect(() => {
    const pop = popRef.current;
    if (!pop) return;
    const onToggle = (event: Event) => {
      const opened = (event as ToggleEvent).newState === "open";
      setListOpen(opened);
      if (opened) {
        if (toggleRef.current) placePopoverFallback(pop, toggleRef.current, 148);
        const selected = pop.querySelector<HTMLElement>('[aria-selected="true"]') ?? pop.querySelector<HTMLElement>('[role="option"]');
        selected?.scrollIntoView({ block: "center" });
        selected?.focus({ preventScroll: true });
      } else if (pickedRef.current) {
        pickedRef.current = false;
      } else if (document.activeElement !== inputRef.current) {
        // 浮层被点外面/Esc 收起：打开期间忽略了输入框失焦，这里补一次提交。
        commitRef.current(draftRef.current);
      }
    };
    pop.addEventListener("toggle", onToggle);
    return () => pop.removeEventListener("toggle", onToggle);
  }, []);

  function commit(text: string) {
    if (!text.trim()) {
      setInvalid(false);
      if (value) onChange("");
      return;
    }
    const parsed = parseTimeInput(text);
    if (!parsed) {
      setInvalid(true);
      return;
    }
    setInvalid(false);
    setDraft(parsed);
    if (parsed !== value) onChange(parsed);
  }

  commitRef.current = commit;

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Enter") {
      event.preventDefault();
      commit(draft);
    } else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
      event.preventDefault();
      const base = parseTimeInput(draft) ?? value;
      const next = stepTime(base, event.key === "ArrowUp" ? 1 : -1);
      setDraft(next);
      setInvalid(false);
      onChange(next);
    } else if (event.key === "Escape" && isPopoverOpen(popRef.current)) {
      event.stopPropagation();
      popRef.current?.hidePopover?.();
    }
  }

  function onListKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const list = [...event.currentTarget.querySelectorAll<HTMLElement>('[role="option"]')];
    const current = list.indexOf(document.activeElement as HTMLElement);
    let next = -1;
    if (event.key === "ArrowDown") next = Math.min(list.length - 1, current + 1);
    else if (event.key === "ArrowUp") next = Math.max(0, current - 1);
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = list.length - 1;
    else if (event.key === "Escape") {
      event.stopPropagation();
      popRef.current?.hidePopover?.();
      inputRef.current?.focus({ preventScroll: true });
      return;
    } else return;
    event.preventDefault();
    list[next]?.focus();
    list[next]?.scrollIntoView({ block: "nearest" });
  }

  const offsetDisabled = !parseTimeInput(draft) || invalid;
  return (
    <div className="next-time">
      <div className="next-time-field">
        <input
          ref={inputRef}
          type="text"
          role="combobox"
          inputMode="numeric"
          autoComplete="off"
          aria-label={label}
          aria-autocomplete="none"
          aria-expanded={listOpen}
          aria-controls={listId}
          aria-invalid={invalid || undefined}
          aria-describedby={invalid ? errorId : undefined}
          placeholder="HH:MM"
          maxLength={8}
          disabled={disabled}
          className="next-time-input"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onBlur={(event) => {
            // 浮层打开期间（含 Safari / macOS Firefox 点按钮不聚焦、relatedTarget 为空的情况）不在失焦时提交，
            // 由选项点击或浮层收起时统一提交，避免 onChange 触发两次。
            if (isPopoverOpen(popRef.current)) return;
            if (event.relatedTarget && popRef.current?.contains(event.relatedTarget as Node)) return;
            commit(draft);
          }}
          onKeyDown={onKeyDown}
        />
        <NextButton
          ref={toggleRef}
          variant="ghost"
          size="icon"
          className="next-time-toggle"
          aria-label={`${label}：选择 15 分钟档位`}
          aria-haspopup="listbox"
          aria-expanded={listOpen}
          disabled={disabled}
          popoverTarget={listId}
        >
          <Clock className="size-4" aria-hidden="true" />
        </NextButton>
        <div id={listId} ref={popRef} popover="auto" role="listbox" aria-label={`${label}档位`} className="next-popover next-time-popover is-align-start" onKeyDown={onListKeyDown}>
          {options.map((time) => (
            <button
              key={time}
              type="button"
              role="option"
              aria-selected={time === value}
              tabIndex={time === value || (!value && time === "00:00") ? 0 : -1}
              className="next-time-option"
              onClick={() => {
                pickedRef.current = true;
                popRef.current?.hidePopover?.();
                setInvalid(false);
                setDraft(time);
                onChange(time);
                inputRef.current?.focus({ preventScroll: true });
              }}
            >
              {time}
            </button>
          ))}
        </div>
      </div>
      {invalid && (
        <p id={errorId} role="alert" className="next-time-error">
          时间格式不对，请输入 HH:MM，例如 09:30。
        </p>
      )}
      {offsets && (
        <div className="next-time-offsets" role="group" aria-label={`${label}偏移`}>
          {OFFSETS.map((offset) => (
            <NextReason key={offset.minutes} reason={offsetDisabled && !disabled ? "先填写一个有效的时间" : undefined}>
              <NextButton
                variant="secondary"
                size="sm"
                disabled={disabled || offsetDisabled}
                onClick={() => {
                  const next = addMinutesToTime(parseTimeInput(draft) ?? "", offset.minutes);
                  if (next) {
                    setDraft(next);
                    onChange(next);
                  }
                }}
              >
                {offset.label}
              </NextButton>
            </NextReason>
          ))}
        </div>
      )}
    </div>
  );
}
