import { useId, useRef, useState, type KeyboardEvent } from "react";
import type { LocalSkill } from "@/lib/model";
import { Input, Textarea } from "@/components/ui";

export function DispatchSkillField({ label, placeholder, value, onChange, onSkill, skills, multiline, disabled }: {
  label: string; placeholder?: string; value: string; onChange: (value: string) => void;
  onSkill: (value: string, name: string) => void; skills: LocalSkill[]; multiline?: boolean; disabled?: boolean;
}) {
  const listId = useId();
  const field = useRef<HTMLInputElement | HTMLTextAreaElement>(null);
  const [query, setQuery] = useState<{ start: number; end: number; term: string }>();
  const [active, setActive] = useState(0);
  const matches = query ? skills.filter(skill =>
    `${skill.name} ${skill.description}`.toLowerCase().includes(query.term)).slice(0, 8) : [];
  const open = !!matches.length && !disabled;

  function findQuery(element: HTMLInputElement | HTMLTextAreaElement) {
    const end = element.selectionStart ?? element.value.length;
    const token = /(?:^|[\s，。；：、（(\p{Script=Han}])\/([^\s/\\]*)$/u.exec(element.value.slice(0, end));
    setQuery(token && element.selectionStart === element.selectionEnd
      ? { start: end - token[1].length - 1, end, term: token[1].toLowerCase() }
      : undefined);
  }

  function pick(skill: LocalSkill) {
    if (!query) return;
    const tail = value.slice(query.end);
    const name = skill.name + (tail && !/^\s/.test(tail) ? " " : "");
    onSkill(value.slice(0, query.start) + name + tail, skill.name);
    setQuery(undefined);
    const cursor = query.start + name.length;
    requestAnimationFrame(() => field.current?.setSelectionRange(cursor, cursor));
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

  const props = {
    "aria-label": label, placeholder, value, disabled, "aria-autocomplete": "list" as const,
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
  return <div data-feature="DISPATCH-02.01" className={multiline ? "relative min-w-0" : "relative min-w-0 flex-1 basis-48"}>
    {multiline ? <Textarea {...props} ref={node => { field.current = node; }} rows={8}
      className="min-h-48 max-h-scroll [field-sizing:content]" />
      : <Input {...props} ref={node => { field.current = node; }} className="bg-card" />}
    {open && <ul id={listId} role="listbox" aria-label="本地 Skills"
      className="absolute z-20 mt-1 max-h-60 w-full overflow-auto rounded-md border border-strong bg-card p-1 shadow-raised">
      {matches.map((skill, index) => <li id={`${listId}-${index}`} key={skill.name} role="option" aria-selected={index === active}
        className={`cursor-pointer break-all rounded-md px-3 py-2 text-sm ${index === active ? "bg-secondary" : "hover:bg-secondary"}`}
        onMouseDown={event => event.preventDefault()} onClick={() => pick(skill)}>{skill.name}</li>)}
    </ul>}
  </div>;
}
