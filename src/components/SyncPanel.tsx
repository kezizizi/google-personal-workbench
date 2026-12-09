import { useState } from "react";
import { api } from "@/lib/api";
import type { SyncPreview, Receipt } from "@/lib/apiTypes";
import type { Overview } from "@/lib/model";
import { Button, Select } from "@/components/ui";
import { Notice, useAction } from "./shared";

const directions: Record<string, string> = { push: "推送本地日程", pull: "从 Google 拉取", cards: "推送卡片状态", cards_pull: "从 Drive 拉取卡片状态" };
const outcome: Record<string, string> = { created: "已创建", updated: "已更新", skipped: "已跳过", failed: "失败", conflict: "冲突", completed: "已完成", partial: "部分完成" };

export function SyncPanel({ overview, driveEnabled, refresh }: { overview?: Overview; driveEnabled?: boolean; refresh: () => Promise<void> }) {
  const [direction, setDirection] = useState("push");
  const [preview, setPreview] = useState<SyncPreview>();
  const [receipts, setReceipts] = useState<Receipt[]>();
  const action = useAction();
  const enabled = overview?.google_capabilities.enabled === true;
  const drive = driveEnabled ?? overview?.drive_sync.enabled ?? overview?.google_capabilities.drive;
  return <div className="grid gap-3">
    {!enabled && <Notice>Google 未启用，日程与卡片保存在本机。</Notice>}
    {action.error && <Notice error>{action.error}</Notice>}
    <div className="flex flex-wrap gap-2">
      <Select aria-label="同步方向" value={direction} disabled={!enabled || action.busy} onChange={event => { setDirection(event.target.value); setPreview(undefined); }}>
        {Object.entries(directions).map(([value, label]) => <option value={value} key={value} disabled={value.startsWith("cards") && !drive}>{label}</option>)}
      </Select>
      <Button disabled={!enabled || action.busy || (direction.startsWith("cards") && !drive)} onClick={() => void action.run(async () => {
        setPreview(undefined);
        setPreview(await api.previewSync({ direction }));
      })}>预览变更</Button>
      <Button variant="secondary" disabled={action.busy} onClick={() => void action.run(async () => {
        setReceipts((await api.syncReceipts()).receipts);
      })}>查看回执</Button>
    </div>
    {preview && <section className="grid gap-2 rounded-md bg-secondary p-4 text-sm">
      <h3 className="font-semibold">{directions[preview.direction]}</h3>
      {preview.direction.startsWith("cards") ? <p>本机行动卡 {preview.cards?.projects ?? 0} 张</p> : <p>{preview.direction === "push" ?
        `新建 ${preview.create_count ?? 0} 项 · 更新 ${preview.update_count ?? 0} 项` : `远端 ${preview.remote_count} 项`} · 本地 {preview.local.length} 项</p>}
      {!!preview.targets?.length && <p>{preview.targets.map(target => [target.name, target.count].filter(part => part !== undefined).join(" · ")).join("、")}</p>}
      <p>冲突 {preview.conflict_detail?.length || 0} 项</p>
      {preview.conflict_detail?.map(row => <p key={row.id} className="text-danger">{row.name || row.id} · {outcome[row.resolution] || row.resolution}</p>)}
      {preview.conflict_policy && <p className="text-ink-secondary">{preview.conflict_policy}</p>}
      <Button className="justify-self-start" disabled={!enabled || action.busy || (preview.direction.startsWith("cards") && !drive)} onClick={() => void action.run(async () => {
        const result = await api.confirmSync({
          direction: preview.direction, confirmed: true, idempotency_key: preview.idempotency_key,
        });
        setPreview(undefined);
        setReceipts([result.receipt]);
        await refresh();
      })}>确认同步</Button>
    </section>}
    {receipts && (!receipts.length ? <Notice>暂无同步回执。</Notice> : receipts.map((receipt, index) => <article key={index} className="grid gap-1 rounded-md bg-secondary p-3 text-sm">
      <p className="font-semibold">{directions[receipt.direction]} · {outcome[receipt.state || receipt.status || ""] || "回执"}</p>
      {receipt.completed_at && <p className="text-ink-secondary">{receipt.completed_at.slice(0, 16).replace("T", " ")}</p>}
      {receipt.counts && <p>{Object.entries(receipt.counts).map(([key, count]) => `${outcome[key] || key} ${count} 项`).join(" · ")}</p>}
      {receipt.items?.map((item, itemIndex) => <p key={itemIndex}>{[item.name, outcome[item.state || ""], item.error].filter(Boolean).join(" · ")}</p>)}
      {receipt.warnings?.map(warning => <Notice key={warning}>{warning}</Notice>)}
    </article>))}
  </div>;
}
