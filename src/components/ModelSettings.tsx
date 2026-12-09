import { useEffect, useState } from "react";
import { Button, Select, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { ModelSource, Setup } from "@/lib/model";
import { AssistantAccountSettings } from "./AssistantAccounts";
import { Field, Notice, useAction } from "./shared";
import { ModelConnection } from "./SetupControls";

const options: { value: ModelSource; label: string }[] = [
  { value: "api", label: "API 服务" },
  { value: "claude", label: "Claude Code 订阅" },
  { value: "codex", label: "Codex 订阅" },
];

function destination(source: ModelSource, settings?: Setup["settings"]) {
  if (source === "claude") return "Anthropic";
  if (source === "codex") return "OpenAI";
  if (!settings?.builtin_model) return "";
  const provider = settings.builtin_provider || settings.provider;
  if (settings.custom_api) {
    try {
      return new URL(settings.custom_api).host;
    } catch {
      return "";
    }
  }
  return provider || "";
}

export function ModelSettings({ setup, refresh }: { setup?: Setup; refresh: () => Promise<void> }) {
  const savedChat = setup?.settings.conversation_model_source ?? "api";
  const savedBackground = setup?.settings.background_model_source ?? "follow";
  const [chat, setChat] = useState(savedChat);
  const [background, setBackground] = useState(savedBackground);
  const action = useAction();
  const toast = useToast();
  useEffect(() => {
    setChat(savedChat);
    setBackground(savedBackground);
  }, [savedChat, savedBackground]);
  const chatDestination = destination(chat, setup?.settings);
  const backgroundDestination = destination(background === "follow" ? chat : background, setup?.settings);
  const sourceOptions = <>
    {options.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
    <option value="agy" disabled>Antigravity 订阅 · 暂不可用</option>
  </>;

  return <div className="grid gap-4">
    <section className="grid gap-3" aria-label="模型来源">
      <Field label="对话">
        <Select aria-label="对话" disabled={action.busy} value={chat} onChange={event => setChat(event.target.value as ModelSource)}>
          {sourceOptions}
        </Select>
      </Field>
      <p className="text-xs text-ink-secondary">
        {chatDestination ? `发送对话和本轮所用的工作台上下文至 ${chatDestination}。` : "请在下方配置 API 服务。"}
      </p>
      <Field label="后台工作">
        <Select aria-label="后台工作" disabled={action.busy} value={background}
          onChange={event => setBackground(event.target.value as ModelSource | "follow")}>
          <option value="follow">跟随对话</option>
          {sourceOptions}
        </Select>
      </Field>
      <p className="text-xs text-ink-secondary">
        {backgroundDestination ? `发送分析所需的消息、简报和派单上下文至 ${backgroundDestination}。` : "请在下方配置 API 服务。"}
      </p>
      {action.error && <Notice error>{action.error}</Notice>}
      <Button className="justify-self-start" disabled={!setup || action.busy || (savedChat === chat && savedBackground === background)}
        onClick={() => void action.run(async () => {
          await api.saveModelSources({ conversation_model_source: chat, background_model_source: background });
          await refresh();
          toast("模型来源已保存");
        })}>保存模型来源</Button>
    </section>
    <ModelConnection setup={setup} refresh={refresh} />
    <AssistantAccountSettings refresh={refresh} />
  </div>;
}
