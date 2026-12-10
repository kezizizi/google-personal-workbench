import { useEffect, useEffectEvent, useId, useState } from "react";
import { api } from "@/lib/api";
import type { IdentityProfileState } from "@/lib/apiTypes";
import { Button, Textarea } from "@/components/ui";
import { Notice, useAction } from "./shared";

const identityLimit = 500;
const identityLength = (text: string) => Array.from(text).length;
export const identityTooLong = (text: string) => identityLength(text) > identityLimit;

export function IdentityTextArea({ text, onChange, disabled, rows = 4 }: {
  text: string; onChange: (text: string) => void; disabled: boolean; rows?: number;
}) {
  const id = useId();
  const tooLong = identityTooLong(text);
  return <div className="grid min-w-0 gap-1.5">
    <p id={id} className="text-sm text-ink-secondary">每次微信分析都会把这段文字发给模型，请只写简短具体的身份。</p>
    <Textarea aria-label="身份档案" aria-describedby={`${id} ${id}-count`} aria-invalid={tooLong}
      rows={rows} placeholder="例如：小林，示例实验室协调员。" value={text} disabled={disabled}
      onChange={event => onChange(event.target.value)} />
    <div id={`${id}-count`} className={`flex flex-wrap justify-between gap-x-2 text-xs ${tooLong ? "text-danger" : "text-ink-muted"}`}>
      {tooLong && <span role="alert">请缩短至 {identityLimit} 字以内</span>}
      <span className="ml-auto">{identityLength(text)} / {identityLimit} 字</span>
    </div>
  </div>;
}

export function IdentityProfilePanel() {
  const [state, setState] = useState<IdentityProfileState>();
  const [draft, setDraft] = useState("");
  const [saved, setSaved] = useState(false);
  const action = useAction<"read" | "save">();
  const load = () => action.run(async () => {
    const result = await api.identityProfile();
    setState(result);
    setDraft(result.text);
    setSaved(false);
  }, "read");
  const readIfClean = useEffectEvent(() => {
    if (!state || draft === state.text) void load();
  });
  useEffect(() => {
    const refresh = () => readIfClean();
    refresh();
    window.addEventListener("identity-profile-changed", refresh);
    return () => window.removeEventListener("identity-profile-changed", refresh);
  }, []);

  return <div className="grid min-w-0 gap-3">
    {action.error && <Notice error>{action.error}</Notice>}
    {state ? <form className="grid gap-3" onSubmit={event => {
      event.preventDefault();
      if (identityTooLong(draft)) return;
      setSaved(false);
      void action.run(async () => {
        const result = await api.saveIdentityProfile(draft, state.revision);
        setState(result);
        setDraft(result.text);
        setSaved(true);
      }, "save");
    }}>
      <IdentityTextArea text={draft} onChange={text => { setDraft(text); setSaved(false); }} disabled={action.busy} />
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" disabled={action.busy || identityTooLong(draft)}>
          {action.operation === "save" ? "正在保存…" : "保存档案"}
        </Button>
        {action.error && <Button type="button" variant="secondary" onClick={() => void load()} disabled={action.busy}>放弃修改并重新读取</Button>}
        {saved && <span role="status" className="text-sm text-ink-muted">档案已保存</span>}
      </div>
    </form> : action.error
      ? <Button variant="secondary" className="justify-self-start" onClick={() => void load()}>重试</Button>
      : <Notice>正在读取身份档案…</Notice>}
  </div>;
}
