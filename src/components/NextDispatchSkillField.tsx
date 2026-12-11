import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import type { LocalSkill } from "@/lib/model";

export function NextDispatchSkillField({
  label,
  placeholder,
  value,
  onChange,
  onSkill,
  skills,
  multiline,
  disabled,
}: {
  label: string;
  placeholder?: string;
  value: string;
  onChange: (value: string) => void;
  onSkill: (value: string, name: string) => void;
  skills: LocalSkill[];
  multiline?: boolean;
  disabled?: boolean;
}) {
  const listId = useId();
  const inputId = useId();
  const fieldRef = useRef<HTMLInputElement | HTMLTextAreaElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);
  const [query, setQuery] = useState<{ start: number; end: number; term: string }>();
  const [active, setActive] = useState(0);

  const matches = query
    ? skills
        .filter((skill) => `${skill.name} ${skill.description}`.toLowerCase().includes(query.term))
        .slice(0, 8)
    : [];
  const open = !!matches.length && !disabled;

  useEffect(() => {
    const pop = popoverRef.current;
    const anchor = fieldRef.current;
    if (!pop || !anchor) return;
    if (open) {
      try {
        if (!pop.matches(":popover-open")) {
          if (typeof pop.showPopover === "function") {
            try {
              (pop as HTMLElement & { showPopover: (opts?: { source?: HTMLElement }) => void }).showPopover({
                source: anchor,
              });
            } catch {
              pop.showPopover();
            }
          }
        }
        if (typeof CSS === "undefined" || !CSS.supports("position-area", "block-end")) {
          const rect = anchor.getBoundingClientRect();
          pop.style.position = "fixed";
          pop.style.left = `${Math.max(12, Math.min(rect.left, window.innerWidth - 280))}px`;
          pop.style.top = `${Math.min(rect.bottom + 4, window.innerHeight - 180)}px`;
          pop.style.width = `${Math.min(Math.max(rect.width, 240), window.innerWidth - 24)}px`;
        }
      } catch {
        // Ignore in environments without Popover API
      }
    } else {
      try {
        if (pop.matches(":popover-open") && typeof pop.hidePopover === "function") {
          pop.hidePopover();
        }
      } catch {
        // Ignore
      }
    }
  }, [open, matches.length]);

  function findQuery(element: HTMLInputElement | HTMLTextAreaElement) {
    const end = element.selectionStart ?? element.value.length;
    const token = /(?:^|[\s，。；：、（(\p{Script=Han}])\/([^\s/\\]*)$/u.exec(element.value.slice(0, end));
    setQuery(
      token && element.selectionStart === element.selectionEnd
        ? { start: end - token[1].length - 1, end, term: token[1].toLowerCase() }
        : undefined,
    );
  }

  function pick(skill: LocalSkill) {
    if (!query) return;
    const tail = value.slice(query.end);
    const name = skill.name + (tail && !/^\s/.test(tail) ? " " : "");
    onSkill(value.slice(0, query.start) + name + tail, skill.name);
    setQuery(undefined);
    const cursor = query.start + name.length;
    requestAnimationFrame(() => fieldRef.current?.setSelectionRange(cursor, cursor));
  }

  function handleKey(event: KeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) {
    if (!open || event.nativeEvent.isComposing) return;
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      setQuery(undefined);
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const direction = event.key === "ArrowDown" ? 1 : -1;
      setActive((active + direction + matches.length) % matches.length);
    } else if (event.key === "Enter") {
      event.preventDefault();
      pick(matches[active] || matches[0]);
    }
  }

  const sharedProps = {
    id: inputId,
    "aria-label": label,
    placeholder,
    value,
    disabled,
    "aria-autocomplete": "list" as const,
    "aria-controls": open ? listId : undefined,
    "aria-activedescendant": open ? `${listId}-${Math.min(active, matches.length - 1)}` : undefined,
    onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
      onChange(event.target.value);
      findQuery(event.target);
      setActive(0);
    },
    onClick: (event: React.MouseEvent<HTMLInputElement | HTMLTextAreaElement>) => {
      findQuery(event.currentTarget);
      setActive(0);
    },
    onBlur: () => setQuery(undefined),
    onKeyDown: handleKey,
  };

  return (
    <div data-feature="DISPATCH-02.01" className="next-dp-field-wrap">
      <label htmlFor={inputId} className="next-dp-label">
        {label}
      </label>
      {multiline ? (
        <textarea
          {...sharedProps}
          ref={(node) => {
            fieldRef.current = node;
          }}
          rows={6}
          className="next-dp-textarea"
        />
      ) : (
        <input
          {...sharedProps}
          type="text"
          ref={(node) => {
            fieldRef.current = node;
          }}
          className="next-dp-input"
        />
      )}
      <div
        ref={popoverRef}
        popover="manual"
        className="next-popover is-align-start next-dp-skills-popover"
        role="presentation"
      >
        {open && (
          <ul id={listId} role="listbox" aria-label="本地 Skills" className="grid gap-1">
            {matches.map((skill, index) => (
              <li
                id={`${listId}-${index}`}
                key={skill.name}
                role="option"
                aria-selected={index === active}
                className="next-dp-skill-option"
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => pick(skill)}
              >
                <span className="font-bold">{skill.name}</span>
                {skill.description && <span className="next-muted-xs">{skill.description}</span>}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
