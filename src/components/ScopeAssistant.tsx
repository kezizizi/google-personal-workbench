import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { ScopeBoardResult, ScopeColumn, ScopeScan } from "@/lib/apiTypes";
import { Badge, Button, Dialog } from "@/components/ui";
import { IdentityTextArea, identityTooLong } from "./IdentityProfile";
import { ScopeBoard, SCOPE_COLUMNS } from "./ScopeBoard";
import { Notice, useAction } from "./shared";

type Phase = "intro" | "disclose" | "drafting" | "identity" | "classifying" | "board" | "done";
type Operation = "scan" | "draft" | "confirm" | "classify" | "apply";

/** 让助手帮我设置：只读扫描 → 披露并同意 → 判断身份 → 三列看板 → 应用。每一步由服务端把关，界面只负责展示（ADR-0044）。 */
export function ScopeAssistant({ onClose, onApplied }: { onClose: () => void; onApplied: () => void }) {
  const action = useAction<Operation>();
  const [phase, setPhase] = useState<Phase>("intro");
  const [scan, setScan] = useState<ScopeScan>();
  const [identity, setIdentity] = useState({ text: "", revision: "" });
  const [result, setResult] = useState<ScopeBoardResult>();
  const [placement, setPlacement] = useState<Record<string, ScopeColumn | "pending">>({});
  const [accepted, setAccepted] = useState<string[]>([]);
  const [applied, setApplied] = useState({ changed: 0, keywords: 0 });
  const abort = useRef(new AbortController());
  const scanId = useRef("");
  const finished = useRef(false);

  useEffect(() => () => {
    abort.current.abort();
    if (scanId.current && !finished.current) void api.scopeDecline(scanId.current).catch(() => undefined);
  }, []);

  const startScan = () => action.run(async () => {
    const next = await api.scopeScan(abort.current.signal);
    scanId.current = next.scan_id;
    setScan(next);
    setPhase("disclose");
  }, "scan");

  const draftIdentity = () => action.run(async () => {
    setPhase("drafting");
    try {
      setIdentity(await api.scopeIdentity(scanId.current, true, abort.current.signal));
      setPhase("identity");
    } catch (error) {
      setPhase("disclose");
      throw error;
    }
  }, "draft");

  const classify = () => action.run(async () => {
    setPhase("classifying");
    try {
      const next = await api.scopeClassify(scanId.current, abort.current.signal);
      setResult(next);
      setPlacement(Object.fromEntries(next.board.map(row => [row.id, row.column])));
      setAccepted([]);
      setPhase("board");
    } catch (error) {
      setPhase("classifying");
      throw error;
    }
  }, "classify");

  const confirmIdentity = () => action.run(async () => {
    let saved;
    try {
      saved = await api.scopeConfirmIdentity(scanId.current, identity.text, identity.revision);
    } catch (error) {
      const fresh = await api.identityProfile().catch(() => undefined);
      if (fresh) setIdentity(current => ({ ...current, revision: fresh.revision }));
      throw error;
    }
    setIdentity(saved);
    window.dispatchEvent(new Event("identity-profile-changed"));
    setPhase("classifying");
    const next = await api.scopeClassify(scanId.current, abort.current.signal);
    setResult(next);
    setPlacement(Object.fromEntries(next.board.map(row => [row.id, row.column])));
    setAccepted([]);
    setPhase("board");
  }, "confirm");

  const decline = async () => {
    if (scanId.current) await api.scopeDecline(scanId.current).catch(() => undefined);
    scanId.current = "";
    onClose();
  };

  const move = (ids: string[], column: ScopeColumn) => setPlacement(current => ({ ...current, ...Object.fromEntries(ids.map(id => [id, column])) }));
  const keywords = (result?.keywords ?? []).filter(item => !item.hits.some(id => placement[id] === "collect"));
  const validAccepted = accepted.filter(pattern => keywords.some(item => item.pattern === pattern));
  const rows = result?.board ?? [];
  const changes = rows.filter(row => placement[row.id] === "pending"
    ? row.current.source !== "pending"
    : placement[row.id] !== row.current.action || row.current.source === "pending").length;
  const removedCount = rows.filter(row => placement[row.id] === "pending").length;
  const names = new Map(rows.map(row => [row.id, row.name]));

  const apply = () => action.run(async () => {
    const outcome = await api.scopeApply(scanId.current, placement, validAccepted);
    finished.current = true;
    setApplied({ changed: outcome.changed, keywords: outcome.keyword_rules });
    setPhase("done");
    onApplied();
  }, "apply");

  const counts = SCOPE_COLUMNS.map(column => `${column.label} ${rows.filter(row => placement[row.id] === column.value).length}`).join(" · ");

  return <Dialog title="让助手帮我设置采集范围" onClose={onClose} wide={phase !== "board"} full={phase === "board"}>
    <div className="grid gap-4">
      {action.error && <Notice error>{action.error}</Notice>}

      {phase === "intro" && <>
        <p className="text-sm text-ink-secondary">助手会先只读地扫描近 30 天活跃的微信会话，只看名称、群聊或私聊、最近活跃时间和消息条数，不读取任何聊天内容。
          然后根据会话名判断你的身份，再把每个会话放进「采集并分析」「仅归档」「不采集」三列，由你调整后一次应用。</p>
        <div className="flex flex-wrap gap-2">
          <Button disabled={action.busy} onClick={() => void startScan()}>{action.operation === "scan" ? "正在扫描…" : "开始只读扫描"}</Button>
          <Button variant="ghost" onClick={onClose}>取消</Button>
        </div>
      </>}

      {phase === "disclose" && scan && (scan.count === 0
        ? <>
          <Notice>近 30 天没有可设置的活跃会话。会话出现后会先仅归档，并在收件箱等你确认。</Notice>
          <Button variant="secondary" className="justify-self-start" onClick={() => void decline()}>关闭</Button>
        </>
        : <>
          <Notice>{scan.disclosure}</Notice>
          <ul aria-label="将发送的会话" className="grid max-h-48 gap-1 overflow-auto rounded-md border border-hairline bg-canvas p-2 text-sm">
            {scan.sessions.map(row => <li key={row.id} className="flex items-center justify-between gap-2">
              <span className="truncate">{row.name}</span>
              <Badge tone="neutral" className="shrink-0">{row.kind === "group" ? "群聊" : "私聊"}</Badge>
            </li>)}
          </ul>
          <div className="flex flex-wrap gap-2">
            <Button disabled={action.busy} onClick={() => void draftIdentity()}>同意并发送</Button>
            <Button variant="ghost" disabled={action.busy} onClick={() => void decline()}>不发送，退出</Button>
          </div>
        </>)}

      {phase === "drafting" && <Notice>助手正在根据会话名判断你的身份，可能需要一两分钟…</Notice>}

      {phase === "identity" && <form className="grid gap-3" onSubmit={event => { event.preventDefault(); void confirmIdentity(); }}>
        <p className="text-sm text-ink-secondary">这是助手根据会话名写的身份草稿。请改成准确的说法；确认后才会保存到「身份档案」，之后每次微信分析都会用到它。</p>
        <IdentityTextArea text={identity.text} onChange={text => setIdentity(current => ({ ...current, text }))} disabled={action.busy} rows={5} />
        <div className="flex flex-wrap gap-2">
          <Button type="submit" disabled={action.busy || !identity.text.trim() || identityTooLong(identity.text)}>
            {action.operation === "confirm" ? "正在保存并整理看板…" : "确认并保存身份"}</Button>
          <Button type="button" variant="ghost" disabled={action.busy} onClick={() => void decline()}>退出，不保存</Button>
        </div>
      </form>}

      {phase === "classifying" && <>
        <Notice>{action.error ? "身份已保存，但看板没有生成。" : "身份已保存。助手正在把会话放进三列，可能需要一两分钟…"}</Notice>
        {action.error && <Button className="justify-self-start" disabled={action.busy} onClick={() => void classify()}>重试生成看板</Button>}
      </>}

      {phase === "board" && result && <>
        <p className="text-sm text-ink-secondary">把会话拖到别的列来调整；勾选多个后拖动其中一个可一起移动。点「移除」会从规则中排除该会话，改为「待确认」，不影响同组其他会话。点「应用」后才会写入规则。
          {result.dropped > 0 && ` 已忽略 ${result.dropped} 个助手给出的未知会话。`}</p>
        <ScopeBoard rows={rows} placement={placement} onMove={move}
          onRemove={id => setPlacement(current => ({ ...current, [id]: "pending" }))} />

        {keywords.length > 0 && <section aria-label="屏蔽关键词建议" className="grid gap-2 rounded-lg border border-hairline p-3">
          <h4 className="text-sm font-semibold">屏蔽关键词建议（可选）</h4>
          <p className="text-xs text-ink-muted">接受后，命中的会话移到「不采集」，并保存一条关键词规则，以后出现的同类会话会自动被屏蔽，包括这次扫描没有列出的会话。</p>
          <ul className="grid gap-2">
            {keywords.map(item => {
              const on = validAccepted.includes(item.pattern);
              return <li key={item.pattern} className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className="text-sm"><code className="rounded bg-fill px-1.5 py-0.5">{item.pattern}</code>{item.reason && <span className="ml-2 text-ink-secondary">{item.reason}</span>}</p>
                  <p className="text-xs text-ink-muted">命中 {item.hits.length} 个：{item.hits.map(id => names.get(id)).join("、")}</p>
                </div>
                {on ? <Badge tone="success">已接受</Badge>
                  : <Button size="sm" variant="secondary" onClick={() => {
                    move(item.hits, "exclude");
                    setAccepted(current => [...current, item.pattern]);
                  }}>接受并移到不采集</Button>}
              </li>;
            })}
          </ul>
        </section>}

        <div className="sticky bottom-0 -mx-1 flex flex-wrap items-center gap-2 border-t border-hairline bg-popover px-1 py-3">
          <Button disabled={action.busy} onClick={() => void apply()}>{action.operation === "apply" ? "正在应用…" : "应用"}</Button>
          <Button variant="ghost" disabled={action.busy} onClick={() => void decline()}>取消，不写入</Button>
          <span role="status" className="text-xs text-ink-muted tabular-nums">{counts}{removedCount > 0 ? ` · 已移除（待确认） ${removedCount}` : ""} · {changes} 个会话将写入规则</span>
        </div>
      </>}

      {phase === "done" && <>
        <Notice>已写入 {applied.changed} 个会话的规则{applied.keywords > 0 ? `，另有 ${applied.keywords} 条关键词规则` : ""}。
          新出现的、没有规则的会话仍会先仅归档并进入收件箱等你确认。可以在设置里撤销最近一次应用。</Notice>
        <Button className="justify-self-start" onClick={onClose}>完成</Button>
      </>}
    </div>
  </Dialog>;
}
