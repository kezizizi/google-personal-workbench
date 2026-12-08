/// <reference types="vite/client" />

import { useState } from "react";
import { apiPost } from "@/lib/api";
import { Button } from "./ui/controls";
import { Notice, useAction } from "./shared";
import buildVersion from "../../VERSION?raw";

interface UpdateResult {
  current?: string;
  latest?: string;
  available: boolean;
  staged?: boolean;
}

function updateError(reason: unknown, stage: boolean) {
  const message = reason instanceof Error ? reason.message : "";
  if (message.includes("No update source is reachable")) return "无法连接更新源，请检查网络后重试。";
  if (message.includes("SHA-256")) return "更新包校验失败，请重新下载。";
  if (message.includes("manifest") || message.includes("Version must be")) return "更新源返回的版本信息无效，请稍后重试。";
  if (/[\u4e00-\u9fff]/.test(message)) return message;
  return stage ? "无法下载更新，请检查网络后重试。" : "无法检查更新，请检查网络后重试。";
}

export function UpdatePanel() {
  const [result, setResult] = useState<UpdateResult>();
  const [current, setCurrent] = useState(buildVersion.trim());
  const action = useAction<"check" | "stage">();

  function update(stage: boolean) {
    void action.run(async () => {
      if (!stage) setResult(undefined);
      try {
        const next = await apiPost<UpdateResult>("/api/update", stage ? { stage: true } : {});
        if (next.current) setCurrent(next.current);
        setResult(next);
      } catch (reason) {
        throw new Error(updateError(reason, stage));
      }
    }, stage ? "stage" : "check");
  }

  return <section className="grid min-w-0 gap-2">
    <h3 className="text-sm font-semibold">软件更新</h3>
    <p className="text-sm text-muted-foreground">当前版本 {current}</p>
    {result && <Notice>{result.staged
      ? `下载和校验完成。关闭工作台并重新启动以备份并应用更新 ${result.latest}。`
      : result.available ? `可更新到 ${result.latest}` : "暂无可用更新"}</Notice>}
    {action.error && <Notice error>{action.error}</Notice>}
    <div className="flex flex-wrap gap-2">
      <Button variant="secondary" disabled={action.busy} onClick={() => update(false)}>
        {action.operation === "check" ? "检查中…" : "检查更新"}
      </Button>
      {result?.available && !result.staged && <Button disabled={action.busy} onClick={() => update(true)}>
        {action.operation === "stage" ? "下载并校验中…" : "下载并校验"}
      </Button>}
    </div>
  </section>;
}
