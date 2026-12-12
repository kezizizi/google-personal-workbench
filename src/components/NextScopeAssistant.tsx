import { useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import { Search } from "lucide-react";
import { api } from "@/lib/api";
import type { ScopeBoardResult, ScopeColumn, ScopeRow, ScopeScan } from "@/lib/apiTypes";
import { identityTooLong } from "./IdentityProfile";
import { SCOPE_COLUMNS } from "./ScopeBoard";
import { useAction } from "./shared";
import { NextIdentityField } from "./NextIdentityField";
import { NextButton, NextCheckbox, NextDialog, NextNotice } from "./next-ui";
import { Pill, ReasonButton, SettingsNotice } from "./NextSettingsParts";

type Phase = "intro" | "disclose" | "drafting" | "identity" | "classifying" | "board" | "done";
type Operation = "scan" | "draft" | "confirm" | "classify" | "apply";
type Placement = Record<string, ScopeColumn | "pending">;
const STEP: Record<Phase, number> = { intro: 1, disclose: 2, drafting: 2, identity: 3, classifying: 4, board: 4, done: 4 };

/** 三列看板：只换样式，拖拽与批量选择流程不变（会话平铺，勾选多个后拖动其中一个一起移动）。 */
function NextScopeBoard({ rows, placement, onMove, onRemove }: {
  rows: ScopeRow[]; placement: Placement; onMove: (ids: string[], column: ScopeColumn) => void; onRemove: (id: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [over, setOver] = useState<ScopeColumn>();
  const needle = query.trim().toLowerCase();
  const columns = useMemo(() => SCOPE_COLUMNS.map(column => {
    const all = rows.filter(row => placement[row.id] === column.value);
    return { ...column, all, shown: all.filter(row => !needle || row.name.toLowerCase().includes(needle)) };
  }), [rows, placement, needle]);
  const move = (ids: string[], column: ScopeColumn) => {
    onMove(ids, column);
    setSelected(current => new Set([...current].filter(id => !ids.includes(id))));
  };
  const toggle = (id: string, on: boolean) => setSelected(current => { const next = new Set(current); if (on) next.add(id); else next.delete(id); return next; });
  const drop = (event: DragEvent, column: ScopeColumn) => {
    event.preventDefault();
    setOver(undefined);
    const id = event.dataTransfer.getData("text/plain");
    if (!rows.some(row => row.id === id)) return;
    move(selected.has(id) ? [...selected] : [id], column);
  };
  return <div className="next-settings-stack" data-feature="SETTINGS-02.03">
    <div className="next-settings-row">
      <div className="next-settings-search">
        <Search aria-hidden="true" className="next-settings-search-icon size-4" />
        <input className="next-field-input" aria-label="搜索会话" placeholder="按会话名搜索" value={query} onChange={event => setQuery(event.target.value)} />
      </div>
      {selected.size > 0 && <>
        <span className="next-settings-hint">已选 {selected.size} 个，拖动其中任意一个即可一起移动</span>
        <NextButton size="sm" variant="ghost" onClick={() => setSelected(new Set())}>清除选择</NextButton>
      </>}
    </div>
    <div className="next-scope-columns">
      {columns.map(column => <section key={column.value} aria-label={column.label} className={`next-scope-column${over === column.value ? " is-over" : ""}`}
        onDragOver={event => { event.preventDefault(); setOver(column.value); }}
        onDragLeave={() => setOver(current => current === column.value ? undefined : current)}
        onDrop={event => drop(event, column.value)}>
        <header className="next-settings-row next-settings-between">
          <div className="min-w-0">
            <h2 className="next-settings-h4">{column.label} <span data-testid={`count-${column.value}`} className="tabular-nums">{needle ? `${column.shown.length}/${column.all.length}` : column.all.length}</span></h2>
            <p className="next-settings-hint">{column.hint}</p>
          </div>
          {column.shown.length > 0 && <NextButton size="sm" variant="ghost" aria-label={`全选「${column.label}」里显示的会话`}
            onClick={() => setSelected(current => new Set([...current, ...column.shown.map(row => row.id)]))}>全选</NextButton>}
        </header>
        <ul className="next-scope-list">
          {!column.shown.length && <li className="next-settings-hint">{needle ? "没有符合搜索的会话。" : "这一列还没有会话。"}</li>}
          {column.shown.map(row => <li key={row.id} draggable data-session={row.id} className="next-scope-card"
            onDragStart={event => { event.dataTransfer.setData("text/plain", row.id); event.dataTransfer.effectAllowed = "move"; }}>
            <div className="next-settings-row next-settings-between">
              <NextCheckbox label={row.name} checked={selected.has(row.id)} onCheckedChange={on => toggle(row.id, on)} />
              <div className="next-settings-row">
                <Pill>{row.kind === "group" ? "群聊" : "私聊"}</Pill>
                <NextButton size="sm" variant="ghost" aria-label={`移除 ${row.name}`} title="从这条规则的命中里排除，改为「待确认」" onClick={() => onRemove(row.id)}>移除</NextButton>
              </div>
            </div>
            <p className="next-settings-hint" title={`${row.reason} · 最近活跃 ${row.last_active}${row.message_count == null ? "" : ` · ${row.message_count} 条`}`}>
              {row.reason} · {row.last_active.slice(5)}{row.message_count == null ? "" : ` · ${row.message_count} 条`}</p>
          </li>)}
        </ul>
      </section>)}
    </div>
  </div>;
}

/** 让助手帮我设置：只读扫描 → 披露并同意 → 判断身份 → 三列看板 → 应用。流程与旧版一致（ADR-0044），只换样式并补步骤指示。 */
export function NextScopeAssistant({ onClose, onApplied }: { onClose: () => void; onApplied: () => void }) {
  const action = useAction<Operation>();
  const [phase, setPhase] = useState<Phase>("intro");
  const [scan, setScan] = useState<ScopeScan>();
  const [identity, setIdentity] = useState({ text: "", revision: "" });
  const [result, setResult] = useState<ScopeBoardResult>();
  const [placement, setPlacement] = useState<Placement>({});
  const [accepted, setAccepted] = useState<string[]>([]);
  const [applied, setApplied] = useState({ changed: 0, keywords: 0 });
  const abort = useRef(new AbortController());
  const scanId = useRef("");
  const finished = useRef(false);

  useEffect(() => () => {
    abort.current.abort();
    if (scanId.current && !finished.current) void api.scopeDecline(scanId.current).catch(() => undefined);
  }, []);

  const enterBoard = (next: ScopeBoardResult) => {
    setResult(next);
    setPlacement(Object.fromEntries(next.board.map(row => [row.id, row.column])));
    setAccepted([]);
    setPhase("board");
  };
  const startScan = () => action.run(async () => {
    const next = await api.scopeScan(abort.current.signal);
    scanId.current = next.scan_id;
    setScan(next);
    setPhase("disclose");
  }, "scan");
  const draftIdentity = () => action.run(async () => {
    setPhase("drafting");
    try { setIdentity(await api.scopeIdentity(scanId.current, true, abort.current.signal)); setPhase("identity"); }
    catch (error) { setPhase("disclose"); throw error; }
  }, "draft");
  const classify = () => action.run(async () => {
    setPhase("classifying");
    enterBoard(await api.scopeClassify(scanId.current, abort.current.signal));
  }, "classify");
  const confirmIdentity = () => action.run(async () => {
    let saved;
    try { saved = await api.scopeConfirmIdentity(scanId.current, identity.text, identity.revision); }
    catch (error) {
      const fresh = await api.identityProfile().catch(() => undefined);
      if (fresh) setIdentity(current => ({ ...current, revision: fresh.revision }));
      throw error;
    }
    setIdentity(saved);
    window.dispatchEvent(new Event("identity-profile-changed"));
    setPhase("classifying");
    enterBoard(await api.scopeClassify(scanId.current, abort.current.signal));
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
  const changes = rows.filter(row => placement[row.id] === "pending" ? row.current.source !== "pending"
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
  const identityBlock = !identity.text.trim() ? "身份内容不能为空" : identityTooLong(identity.text) ? "身份档案超过 500 字，请先缩短" : undefined;

  return <NextDialog title="让助手帮我设置采集范围" onClose={() => { if (phase !== "done") void decline(); else onClose(); }}
    wide busy={action.busy} className={`next-settings-wizard${phase === "board" ? " is-full" : ""}`}>
    <div className="next-settings-stack" data-feature="SETTINGS-02.02">
      <p className="next-settings-step" aria-label={`第 ${STEP[phase]} 步，共 4 步`}>第 {STEP[phase]} / 4 步 · {["说明", "披露并同意", "确认身份", "整理采集范围"][STEP[phase] - 1]}</p>
      <SettingsNotice error={action.error} />

      {phase === "intro" && <>
        <p className="next-settings-text">助手会先只读地扫描近 30 天活跃的微信会话，只看名称、群聊或私聊、最近活跃时间和消息条数，不读取任何聊天内容。
          然后根据会话名判断你的身份，再把每个会话放进「采集并分析」「仅归档」「不采集」三列，由你调整后一次应用。</p>
        <div className="next-settings-row">
          <NextButton variant="primary" disabled={action.busy} onClick={() => void startScan()}>{action.operation === "scan" ? "正在扫描…" : "开始只读扫描"}</NextButton>
          <NextButton variant="ghost" onClick={onClose}>取消</NextButton>
        </div>
      </>}

      {phase === "disclose" && scan && (scan.count === 0 ? <>
        <NextNotice>近 30 天没有可设置的活跃会话。会话出现后会先仅归档，并在收件箱等你确认。</NextNotice>
        <NextButton className="justify-self-start" onClick={() => void decline()}>关闭</NextButton>
      </> : <>
        <NextNotice tone="attention">{scan.disclosure}</NextNotice>
        <ul aria-label="将发送的会话" className="next-scope-send-list">
          {scan.sessions.map(row => <li key={row.id}><span className="truncate">{row.name}</span><Pill>{row.kind === "group" ? "群聊" : "私聊"}</Pill></li>)}
        </ul>
        <div className="next-settings-row">
          <NextButton variant="primary" disabled={action.busy} onClick={() => void draftIdentity()}>同意并发送</NextButton>
          <NextButton variant="ghost" disabled={action.busy} onClick={() => void decline()}>不发送，退出</NextButton>
        </div>
      </>)}

      {phase === "drafting" && <NextNotice>助手正在根据会话名判断你的身份，可能需要一两分钟…</NextNotice>}

      {phase === "identity" && <form className="next-settings-stack" onSubmit={event => { event.preventDefault(); if (!identityBlock) void confirmIdentity(); }}>
        <p className="next-settings-text">这是助手根据会话名写的身份草稿。请改成准确的说法；确认后才会保存到「身份档案」，之后每次微信分析都会用到它。</p>
        <NextIdentityField text={identity.text} onChange={text => setIdentity(current => ({ ...current, text }))} disabled={action.busy} rows={5} />
        <div className="next-settings-row">
          <ReasonButton type="submit" variant="primary" reason={identityBlock}
            disabled={action.busy}>{action.operation === "confirm" ? "正在保存并整理看板…" : "确认并保存身份"}</ReasonButton>
          <NextButton variant="ghost" disabled={action.busy} onClick={() => void decline()}>退出，不保存</NextButton>
        </div>
      </form>}

      {phase === "classifying" && <>
        <NextNotice>{action.error ? "身份已保存，但看板没有生成。" : "身份已保存。助手正在把会话放进三列，可能需要一两分钟…"}</NextNotice>
        {action.error && <NextButton variant="primary" className="justify-self-start" disabled={action.busy} onClick={() => void classify()}>重试生成看板</NextButton>}
      </>}

      {phase === "board" && result && <>
        <p className="next-settings-text">把会话拖到别的列来调整；勾选多个后拖动其中一个可一起移动。点「移除」会从规则中排除该会话，改为「待确认」，不影响同组其他会话。点「应用」后才会写入规则。
          {result.dropped > 0 && ` 已忽略 ${result.dropped} 个助手给出的未知会话。`}</p>
        <NextScopeBoard rows={rows} placement={placement} onMove={move} onRemove={id => setPlacement(current => ({ ...current, [id]: "pending" }))} />
        {keywords.length > 0 && <section aria-label="屏蔽关键词建议" className="next-settings-card">
          <h2 className="next-settings-h4">屏蔽关键词建议（可选）</h2>
          <p className="next-settings-hint">接受后，命中的会话移到「不采集」，并保存一条关键词规则，以后出现的同类会话会自动被屏蔽，包括这次扫描没有列出的会话。</p>
          <ul className="next-settings-stack">
            {keywords.map(item => {
              const on = validAccepted.includes(item.pattern);
              return <li key={item.pattern} className="next-settings-row next-settings-between">
                <div className="min-w-0">
                  <p className="next-settings-text"><code>{item.pattern}</code>{item.reason && <span> {item.reason}</span>}</p>
                  <p className="next-settings-hint">命中 {item.hits.length} 个：{item.hits.map(id => names.get(id)).join("、")}</p>
                </div>
                {on ? <Pill tone="success">已接受</Pill> : <NextButton size="sm" onClick={() => { move(item.hits, "exclude"); setAccepted(current => [...current, item.pattern]); }}>接受并移到不采集</NextButton>}
              </li>;
            })}
          </ul>
        </section>}
        <div className="next-scope-footer">
          <span role="status" className="next-scope-summary"><strong>将写入 {changes} 个会话规则</strong>
            <span className="next-settings-hint">{counts}{removedCount > 0 ? ` · 已移除（待确认） ${removedCount}` : ""}</span></span>
          <div className="next-settings-row">
            <NextButton variant="primary" disabled={action.busy} onClick={() => void apply()}>{action.operation === "apply" ? "正在应用…" : "应用"}</NextButton>
            <NextButton variant="ghost" disabled={action.busy} onClick={() => void decline()}>取消，不写入</NextButton>
          </div>
        </div>
      </>}

      {phase === "done" && <>
        <NextNotice tone="success">已写入 {applied.changed} 个会话的规则{applied.keywords > 0 ? `，另有 ${applied.keywords} 条关键词规则` : ""}。
          新出现的、没有规则的会话仍会先仅归档并进入收件箱等你确认。可以在设置里撤销最近一次应用。</NextNotice>
        <NextButton variant="primary" className="justify-self-start" onClick={onClose}>完成</NextButton>
      </>}
    </div>
  </NextDialog>;
}
