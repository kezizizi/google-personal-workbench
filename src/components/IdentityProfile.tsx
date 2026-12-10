import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { IdentityProfile, IdentityProfileState } from "@/lib/apiTypes";
import { Button, Input, Textarea } from "@/components/ui";
import { Field, Notice, useAction } from "./shared";

const fields = { names: "称呼与别名", roles: "角色", organizations: "单位或组织" } as const;
type ListField = keyof typeof fields;
const listFields = Object.keys(fields) as ListField[];

export function IdentityProfileFields({ profile, edit, disabled }: {
  profile: IdentityProfile; edit?: (profile: IdentityProfile) => void; disabled?: boolean;
}) {
  return <div className="grid min-w-0 gap-3">
    {listFields.map(key => <Field key={key} label={fields[key]}>
      {edit ? <Textarea rows={2} aria-label={fields[key]} placeholder="每行一项" disabled={disabled}
        value={profile[key].join("\n")} onChange={event => edit({ ...profile, [key]: event.target.value.split("\n") })} />
        : <div className="whitespace-pre-wrap break-words text-sm">{profile[key].join("、") || "—"}</div>}
    </Field>)}
    <div className="grid gap-2" role="group" aria-label="会话中的角色">
      <div className="text-sm font-medium">会话中的角色</div>
      {profile.conversations.length === 0 && !edit && <div className="text-sm">—</div>}
      {profile.conversations.map((row, index) => {
        const change = (patch: Partial<typeof row>) => edit?.({ ...profile,
          conversations: profile.conversations.map((item, i) => i === index ? { ...item, ...patch } : item),
        });
        return <div className="grid min-w-0 gap-2 rounded-md border border-hairline p-3" key={index}>
          {edit ? <>
            <Field label="会话名称"><Input aria-label="会话名称" value={row.conversation} disabled={disabled}
              onChange={event => change({ conversation: event.target.value })} /></Field>
            <Field label="我在这段会话中的角色"><Textarea aria-label="我在这段会话中的角色" rows={2}
              value={row.role} disabled={disabled} onChange={event => change({ role: event.target.value })} /></Field>
            <Button type="button" size="sm" variant="ghost" className="justify-self-end" disabled={disabled}
              onClick={() => edit({ ...profile, conversations: profile.conversations.filter((_, i) => i !== index) })}>移除会话</Button>
          </> : <>
            <div className="break-words text-sm font-medium">{row.conversation}</div>
            <div className="whitespace-pre-wrap break-words text-sm">{row.role}</div>
          </>}
        </div>;
      })}
      {edit && <Button type="button" size="sm" variant="secondary" className="justify-self-start" disabled={disabled}
        onClick={() => edit({ ...profile, conversations: [...profile.conversations, { conversation: "", role: "" }] })}>添加会话</Button>}
    </div>
  </div>;
}

export function IdentityProfilePanel() {
  const [state, setState] = useState<IdentityProfileState>();
  const [draft, setDraft] = useState<IdentityProfile>();
  const [saved, setSaved] = useState(false);
  const action = useAction();
  const load = () => action.run(async () => {
    const result = await api.identityProfile();
    setState(result);
    setDraft(result.profile);
    setSaved(false);
  });
  useEffect(() => { void load(); }, []);

  return <div className="grid min-w-0 gap-3">
    {action.error && <Notice error>{action.error}</Notice>}
    {state && draft ? <>
      <p className="text-sm text-ink-muted">微信分析会参考你的称呼和角色，判断哪些事需要你处理。也可以在命令面板请助手起草。</p>
      {state.legacy_draft && <details open className="min-w-0 rounded-md border border-hairline p-3">
        <summary className="cursor-pointer text-sm font-medium">旧画像草稿 · 待确认</summary>
        <p className="mt-2 text-sm text-ink-muted">可参考旧画像填写下方档案，保存后生效。</p>
        <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-words text-sm">{state.legacy_draft}</pre>
      </details>}
      <form className="grid gap-3" onSubmit={event => {
        event.preventDefault();
        void action.run(async () => {
          const result = await api.saveIdentityProfile(draft, state.revision);
          setState(result);
          setDraft(result.profile);
          setSaved(true);
        });
      }}>
        <IdentityProfileFields profile={draft} edit={profile => { setDraft(profile); setSaved(false); }} disabled={action.busy} />
        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" disabled={action.busy}>{action.busy ? "正在保存…" : "保存档案"}</Button>
          {action.error && <Button type="button" variant="secondary" onClick={() => void load()} disabled={action.busy}>放弃本次修改并重新读取</Button>}
          {saved && <span role="status" className="text-sm text-ink-muted">档案已保存</span>}
        </div>
      </form>
    </> : action.error
      ? <Button variant="secondary" className="justify-self-start" onClick={() => void load()}>重试</Button>
      : <Notice>正在读取身份档案…</Notice>}
  </div>;
}
