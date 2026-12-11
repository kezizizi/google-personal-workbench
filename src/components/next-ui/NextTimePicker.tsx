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

  useEffect(() => {
    setDraft(value);
    setInvalid(false);
  }, [value]);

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

  function openList() {
    const pop = popRef.current;
    if (!pop) return;
    if (toggleRef.current) placePopoverFallback(pop, toggleRef.current, 148);
    window.requestAnimationFrame(() => {
      pop.querySelector<HTMLElement>('[aria-selected="true"]')?.scrollIntoView({ block: "center" });
    });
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
          aria-expanded={false}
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
          disabled={disabled}
          popoverTarget={listId}
          onClick={openList}
        >
          <Clock className="size-4" aria-hidden="true" />
        </NextButton>
        <div id={listId} ref={popRef} popover="auto" role="listbox" aria-label={`${label}档位`} className="next-popover next-time-popover is-align-start">
          {options.map((time) => (
            <button
              key={time}
              type="button"
              role="option"
              aria-selected={time === value}
              className="next-time-option"
              onClick={() => {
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
