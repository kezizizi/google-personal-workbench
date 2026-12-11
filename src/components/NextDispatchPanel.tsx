import type { OrcaOptions } from "@/lib/apiTypes";
import { useEffect, useId, useRef, useState } from "react";
import { ChevronDown, RefreshCw, Send, Sparkles } from "lucide-react";
import { api } from "@/lib/api";
import type { Adapters, Agent, Graph, LocalSkill, Project } from "@/lib/model";
import { requestNoticePermission } from "@/lib/runNotice";
import { pickDefaultAgents } from "@/lib/setup";
import {
  cancelDispatchGeneration,
  clearDispatchDraft,
  generateDispatchDraft,
  getDispatchDraft,
  syncBriefFieldsInPrompt,
  updateDispatchDraft,
  useDispatchDraft,
  type DispatchDraft,
} from "@/lib/dispatchDrafts";
import { useAction } from "./shared";
import { hasAssistantStatus, useAssistantStatus } from "./AssistantAccounts";
import { matchAssistantIcon } from "./NextBoardStatus";
import { NextSelect } from "./NextSelect";
import { NextDispatchSkillField } from "./NextDispatchSkillField";
import { NextDispatchHistoryList } from "./NextDispatchHistory";

const AVAILABILITY_LABELS: Record<string, string> = {
  available: "可用",
  not_installed: "未安装",
  unsupported: "未接入",
  unavailable: "不可用",
  unknown: "待确认",
};

const BUILTIN_AGENTS = ["Claude", "Codex", "Antigravity", "DeepSeek"];

const normalizeOrcaPath = (path: string) => {
  const normalized = path.trim().replaceAll("\\", "/").replace(/\/+$/, "");
  return /^(?:[a-z]:|\/\/)/i.test(normalized) ? normalized.toLowerCase() : normalized;
};

function AssistantAvatar({ name }: { name: string }) {
  const icon = matchAssistantIcon(name);
  if (!icon) return null;
  return (
    <span className="next-dp-avatar" aria-hidden="true">
      <img src={icon.src} alt="" className={icon.boosted ? "is-boosted" : undefined} />
    </span>
  );
}

export function NextDispatchPanel({
  card,
  categoryName = "",
  graph,
  selected,
  agents,
  initialAdapters,
  modelConfigured,
  localSkills = [],
  dispatchRevision,
  beforeDispatch,
  onApplyGeneratedBrief,
  openRun,
  openDesk,
  reload,
  onToast,
}: {
  card: Project;
  categoryName?: string;
  graph: Graph;
  selected: string[];
  agents: Agent[];
  initialAdapters?: Adapters;
  modelConfigured?: boolean;
  localSkills?: LocalSkill[];
  dispatchRevision: number;
  beforeDispatch: () => Promise<void>;
  onApplyGeneratedBrief: (fields: { goal: string; completion_criteria: string }) => void;
  openRun: (runId: string) => void;
  openDesk: () => void;
  reload: () => Promise<void>;
  onToast: (message: string) => void;
}) {
  const draft = useDispatchDraft(card.id);
  const {
    recipients,
    recipientsTouched,
    options,
    channel,
    objective,
    prompt,
    promptScope,
    promptMeta,
    manualSkills,
    planPreference,
    onlinePreference,
    lead,
    isolate = false,
    controller,
  } = draft;
  const update = (fields: Partial<DispatchDraft>) => updateDispatchDraft(card.id, fields);

  const [adapters, setAdapters] = useState(initialAdapters);
  const [adapterError, setAdapterError] = useState("");
  const [notice, setNotice] = useState("");
  const [orcaOptions, setOrcaOptions] = useState<OrcaOptions>();
  const [orcaError, setOrcaError] = useState("");
  const [orcaLoading, setOrcaLoading] = useState(false);
  const [orcaReloadTick, setOrcaReloadTick] = useState(0);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);

  const pickerTriggerRef = useRef<HTMLButtonElement | null>(null);
  const pickerPopoverRef = useRef<HTMLDivElement | null>(null);
  const primaryReasonId = useId();
  const orcaWsSelectId = useId();
  const action = useAction<"session" | "send">();
  const busy = action.busy || !!controller;
  const orca = channel === "orca";

  useEffect(() => {
    api
      .dispatchAdapters()
      .then(setAdapters)
      .catch((error) => setAdapterError(error.message));
  }, []);

  useEffect(() => {
    if (recipientsTouched || recipients.length > 0 || !agents.length) return;
    let current = true;
    void api
      .dispatchPreferences()
      .then((result) => {
        if (!current) return;
        const latest = getDispatchDraft(card.id);
        if (latest.recipientsTouched || latest.recipients.length > 0) return;
        const matched = pickDefaultAgents(result.preferences, {
          categoryName: categoryName || card.category || "",
          availableAgents: agents.map((item) => item.name),
        });
        if (matched.length) updateDispatchDraft(card.id, { recipients: matched });
      })
      .catch(() => undefined);
    return () => {
      current = false;
    };
  }, [card.id, card.category, categoryName, agents, recipients.length, recipientsTouched]);

  useEffect(() => {
    if (!orca) return;
    let current = true;
    setOrcaLoading(true);
    setOrcaOptions(undefined);
    setOrcaError("");
    void api
      .orcaOptions()
      .then((result) => {
        if (current) setOrcaOptions(result);
      })
      .catch((error) => {
        if (current) setOrcaError(error instanceof Error ? error.message : "Orca 未运行");
      })
      .finally(() => {
        if (current) setOrcaLoading(false);
      });
    return () => {
      current = false;
    };
  }, [orca, orcaReloadTick]);

  // 卡片目标/完成标准变化时同步进已生成提示词；只在卡片字段变化时同步，
  // 不随提示词变化触发，否则用户在提示词里手改这两行会被立刻改回。
  const syncedBriefRef = useRef({ id: card.id, goal: card.goal ?? "", criteria: card.completion_criteria ?? "" });
  useEffect(() => {
    const nextGoal = card.goal ?? "";
    const nextCriteria = card.completion_criteria ?? "";
    const prev = syncedBriefRef.current;
    if (prev.id === card.id && prev.goal === nextGoal && prev.criteria === nextCriteria) return;
    syncedBriefRef.current = { id: card.id, goal: nextGoal, criteria: nextCriteria };
    if (prev.id !== card.id || !prompt || draft.briefPending) return;
    const synced = syncBriefFieldsInPrompt(prompt, nextGoal, nextCriteria);
    if (synced !== prompt) {
      updateDispatchDraft(card.id, { prompt: synced });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [card.id, card.goal, card.completion_criteria]);

  // 生成结果写回卡片：放在草稿里由面板挂载时应用，生成期间离开卡片再回来也不丢。
  useEffect(() => {
    if (!draft.briefPending) return;
    onApplyGeneratedBrief({
      goal: draft.goal ?? card.goal ?? "",
      completion_criteria: draft.completionCriteria ?? card.completion_criteria ?? "",
    });
    updateDispatchDraft(card.id, { briefPending: false });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft.briefPending, card.id]);

  // 同步 Popover 开关状态与不支持 CSS Anchor Positioning 时的定位回退
  useEffect(() => {
    const pop = pickerPopoverRef.current;
    if (!pop) return;
    const onToggle = (event: Event) => {
      const toggleEvent = event as ToggleEvent;
      setPickerOpen(toggleEvent.newState === "open");
      if (
        toggleEvent.newState === "open" &&
        pickerTriggerRef.current &&
        (typeof CSS === "undefined" || !CSS.supports("position-area", "block-end"))
      ) {
        const rect = pickerTriggerRef.current.getBoundingClientRect();
        pop.style.position = "fixed";
        pop.style.left = `${Math.max(12, Math.min(rect.left, window.innerWidth - 280))}px`;
        pop.style.top = `${Math.min(rect.bottom + 6, window.innerHeight - 240)}px`;
      }
    };
    pop.addEventListener("toggle", onToggle);
    return () => pop.removeEventListener("toggle", onToggle);
  }, []);

  const togglePicker = () => {
    const pop = pickerPopoverRef.current;
    const trigger = pickerTriggerRef.current;
    if (!pop || !trigger) return;
    try {
      if (pop.matches(":popover-open")) {
        pop.hidePopover();
      } else {
        try {
          (pop as HTMLElement & { showPopover: (opts?: { source?: HTMLElement }) => void }).showPopover({
            source: trigger,
          });
        } catch {
          pop.showPopover();
        }
      }
    } catch {
      setPickerOpen((prev) => !prev);
    }
  };

  const closePicker = () => {
    const pop = pickerPopoverRef.current;
    try {
      if (pop && pop.matches(":popover-open")) pop.hidePopover();
    } catch {
      setPickerOpen(false);
    }
  };

  const cardDirectory = card.workspace_dir?.trim() || "";
  const cardWorkspace = orcaOptions?.worktrees.find(
    (row) => normalizeOrcaPath(row.path) === normalizeOrcaPath(cardDirectory),
  );
  const orcaWorkspace =
    orcaOptions?.worktrees.find((row) => row.selector === draft.orcaWorktree) ?? cardWorkspace;
  const orcaDirectory = orcaWorkspace?.path || cardDirectory;

  const available = (name: string, structured = false) => {
    const agent = adapters?.local_cli?.agents?.[name];
    return (structured ? agent?.structured_chat_state : agent?.state) || "unknown";
  };

  const targets = recipients.flatMap((name) => agents.find((item) => item.name === name) ?? []);
  const displayTargets = orca ? targets.slice(0, 1) : targets;
  const multi = !orca && targets.length > 1;
  const hasExplicitLead = targets.some((agent) => agent.name === lead);
  const leadAgent = multi ? (hasExplicitLead ? lead : "") : (targets[0]?.name || "");
  const leadMissing = multi && !hasExplicitLead;
  const online = onlinePreference ?? Boolean(modelConfigured);
  const unsupported = orca ? undefined : targets.find((target) => !BUILTIN_AGENTS.includes(target.name));

  const { statuses, loading: statusLoading } = useAssistantStatus(
    displayTargets.map((target) => target.name),
    orca ? "orca" : undefined,
  );

  const scope = selected.map((id) => graph.nodes.find((node) => node.id === id)?.text).filter(Boolean);
  const scopeKey = JSON.stringify([
    recipients,
    channel,
    planPreference,
    online,
    objective,
    selected,
    leadAgent,
    manualSkills,
    options,
    orca ? orcaDirectory : card.workspace_dir,
    card.attachments,
    card.name,
    card.next_schedule?.due_at || card.next_schedule?.start_at,
    card.background,
    card.status,
    card.completed,
    card.blockers,
    graph.nodes.filter((node) => !selected.length || selected.includes(node.id)),
    graph.edges.filter(
      (edge) => !selected.length || (selected.includes(edge.from) && selected.includes(edge.to)),
    ),
  ]);

  const args = () => ({
    project_id: card.id,
    project_name: card.name,
    category: card.category,
    workspace_dir: (orca ? orcaDirectory : card.workspace_dir) || "",
    agents: orca ? displayTargets.map((t) => t.name) : recipients,
    lead_agent: leadAgent,
    channel,
    objective: objective.trim(),
    selected_node_ids: selected,
    plan_mode: planPreference,
  });

  const choose = (name: string, choice: { model?: string; effort?: string }) =>
    update({ options: { ...options, [name]: { ...options[name], ...choice } } });

  const canChooseModel = (target: Agent) => orca || target.structured_model_supported === true;
  const modelOptions = (target: Agent) => {
    const provider = hasAssistantStatus(target.name) && !(orca && target.name === "DeepSeek");
    const checked = provider && statuses[target.name]?.models_known === true;
    const judged = provider ? checked : true;
    const model = options[target.name]?.model ?? (provider ? "" : target.default_model ?? "");
    const effort =
      orca && !model
        ? ""
        : options[target.name]?.effort ?? (provider || orca ? "" : target.default_effort ?? "");
    const models = provider ? Object.keys(statuses[target.name]?.models || {}) : target.models || [];
    const efforts =
      orca && (!model || target.name === "Antigravity")
        ? []
        : provider
          ? statuses[target.name]?.models?.[model] || []
          : target.model_efforts?.[model] ?? target.efforts ?? [];
    const badModel = !!model && (!canChooseModel(target) || (judged && !models.includes(model)));
    const badEffort = !!effort && judged && !efforts.includes(effort);
    return { model, effort, efforts, models, badModel, badEffort };
  };

  const launchOptions = (target: Agent) => {
    const { model, effort } = modelOptions(target);
    return {
      ...(model && canChooseModel(target) ? { model } : {}),
      ...(effort ? { effort } : {}),
    };
  };

  const selectSkill = (field: "objective" | "prompt", text: string, name: string) =>
    update({ [field]: text, manualSkills: [...new Set([...manualSkills, name])] });

  const cardGoal = card.goal ?? "";
  const cardCriteria = card.completion_criteria ?? "";
  const missingBriefFields = [
    ...(!cardGoal.trim() ? ["目标"] : []),
    ...(!cardCriteria.trim() ? ["完成标准"] : []),
  ];

  const needsGenerate = !prompt.trim() || !draft.evidence || promptScope !== scopeKey;

  // 多助手时后端只使用主导助手的模型与推理强度，只为它显示和校验。
  const optionTargets = multi ? targets.filter((target) => target.name === leadAgent) : displayTargets;
  const invalidOptionTarget = optionTargets.find((target) => {
    const { badModel, badEffort } = modelOptions(target);
    return badModel || badEffort;
  });

  function getPrimaryDisabledReason(): string {
    if (controller) return "正在生成指令…";
    if (action.busy) return "正在发送…";
    if (!displayTargets.length || targets.length !== recipients.length) {
      return agents.length ? "请先选择执行助手" : "请先在设置中启用助手";
    }
    if (scope.length !== selected.length) {
      return "选中的步骤已变化，请回到行动图重新选择";
    }
    if (leadMissing) {
      return "多助手派单需先设一位主导助手";
    }
    if (needsGenerate) return "";
    if (missingBriefFields.length) {
      return `先在卡片上填写${missingBriefFields.join(" / ")}`;
    }
    if (invalidOptionTarget) {
      return `${invalidOptionTarget.name} 的模型或推理强度不可用`;
    }
    if (orca) {
      if (orcaLoading) return "正在读取 Orca 工作区";
      if (orcaError || !orcaOptions) return "Orca 未运行";
      if (!orcaDirectory || !orcaOptions.agents.includes(leadAgent)) {
        return "请选择 Orca 工作区和可用助手";
      }
    } else {
      if (!card.workspace_dir?.trim()) return "先在右侧填写执行目录";
      if (unsupported) return `${unsupported.name} 暂不支持本机运行`;
    }
    return "";
  }

  const disabledReason = getPrimaryDisabledReason();

  function validateForGenerate(): boolean {
    if (leadMissing) {
      setNotice("多助手派单需先设一位主导助手。");
      return false;
    }
    if (!displayTargets.length || targets.length !== recipients.length) {
      setNotice(agents.length ? "请先选择执行助手。" : "请先在设置中启用助手。");
      return false;
    }
    if (scope.length !== selected.length) {
      setNotice("选中的步骤已变化，请回到行动图重新选择。");
      return false;
    }
    return true;
  }

  function generate() {
    if (!validateForGenerate()) return;
    setNotice("");
    return generateDispatchDraft(card.id, async (signal) => {
      await beforeDispatch();
      signal.throwIfAborted();
      const result = await api.generateDispatch(
        { ...args(), online, selected_skills: manualSkills },
        signal,
      );
      signal.throwIfAborted();
      const briefGoal =
        typeof result.brief?.goal === "string" ? result.brief.goal : card.goal ?? "";
      const briefCriteria =
        typeof result.brief?.completion_criteria === "string"
          ? result.brief.completion_criteria
          : card.completion_criteria ?? "";
      return {
        briefPending: true,
        prompt: result.prompt,
        generatedPrompt: result.prompt,
        goal: briefGoal,
        completionCriteria: briefCriteria,
        promptScope: scopeKey,
        evidence: {
          brief: result.brief,
          validation: result.validation,
          generated_prompt: result.prompt,
        },
        matchedSkills: result.matched_skills,
        promptMeta: result.model_used || "本地模板",
        notice: result.notice || "",
      };
    });
  }

  function send() {
    if (needsGenerate) {
      void generate();
      return;
    }
    if (disabledReason) {
      setNotice(disabledReason);
      return;
    }
    if (draft.error) updateDispatchDraft(card.id, { error: undefined });
    setNotice("");
    const local = !orca;
    return action.run(async () => {
      await beforeDispatch();
      const finalPrompt = syncBriefFieldsInPrompt(prompt, cardGoal.trim(), cardCriteria.trim());
      const evidence = draft.evidence;
      const selectedSkills = [...new Set([...manualSkills, ...draft.matchedSkills])];
      if (local) {
        requestNoticePermission();
        const leadTarget = targets.find((target) => target.name === leadAgent) ?? targets[0];
        const { model, effort } = launchOptions(leadTarget) as { model?: string; effort?: string };
        const { run } = await api.startRun({
          agent: leadAgent,
          card_id: card.id,
          workspace_dir: card.workspace_dir || "",
          prompt: finalPrompt,
          step_ids: selected,
          plan_mode: planPreference,
          model,
          effort,
          ...(isolate ? { isolate: true } : {}),
          generated_prompt: draft.generatedPrompt || "",
          recommended_agents: (evidence?.brief?.recommended_agents as string[] | undefined) || [],
          preference_ids: (evidence?.brief?.preference_ids as string[] | undefined) || [],
          ...(multi ? { agents: targets.map((target) => target.name), lead_agent: leadAgent } : {}),
        });
        clearDispatchDraft(card.id);
        onToast("已交给本机助手运行");
        await reload();
        openRun(run.id);
        return;
      }
      const payload = {
        ...args(),
        prompt: finalPrompt,
        selected_node_texts: scope,
        ...evidence,
        selected_skills: selectedSkills,
        generated_prompt: draft.generatedPrompt || "",
      };
      const launch = {
        ...payload,
        ...launchOptions(displayTargets[0]),
        orca_worktree: orcaWorkspace?.selector || "",
        orca_focus: draft.orcaFocus ?? false,
      };
      const request = dispatchRequest(launch);
      const result = await api.sendOrcaDispatch({ ...launch, client_key: request.key });
      const { outcome, receipt } = result.orca_launch;
      const kind = ({ structured: "聊天", terminal: "终端" } as Record<string, string>)[outcome.kind] || outcome.kind;
      clearDispatchDraft(card.id);
      setNotice(
        `Orca 已启动 ${result.agent} · ${kind} · ${outcome.handle}${receipt.detail ? ` · ${receipt.detail}` : ""}`,
      );
      onToast("已发送到 Orca");
      await reload();
    }, local ? "session" : "send");
  }

  function dispatchRequest(payload: object): NonNullable<DispatchDraft["dispatchRequest"]> {
    const fingerprint = JSON.stringify(payload);
    const previous = getDispatchDraft(card.id).dispatchRequest;
    if (previous?.fingerprint === fingerprint) return previous;
    const request = { fingerprint, key: crypto.randomUUID().replaceAll("-", "") };
    update({ dispatchRequest: request });
    return request;
  }

  const primaryButtonLabel = controller
    ? "生成中…"
    : needsGenerate
      ? "生成指令"
      : orca
        ? action.operation === "send"
          ? "发送中…"
          : "发送到 Orca"
        : action.operation === "session"
          ? "发送中…"
          : "发给助手";

  return (
    <section className="next-dp-root" aria-label="派单工作区">
      {/* 顶部栏：范围提示 + 通道分段按钮 */}
      <div className="next-dp-topbar">
        <span className="next-dp-scope-pill">
          {selected.length
            ? `已选 ${selected.length} 步${scope.length === 1 ? ` · ${scope[0]}` : ""}`
            : "整卡派单"}
        </span>

        <div
          data-feature="DISPATCH-01.02"
          className="next-dp-segmented"
          role="radiogroup"
          aria-label="派单通道"
        >
          <button
            type="button"
            role="radio"
            aria-checked={!orca}
            className="next-dp-seg-btn"
            disabled={busy}
            onClick={() => update({ channel: "local_cli" })}
          >
            本机运行
          </button>
          <button
            type="button"
            role="radio"
            aria-checked={orca}
            className="next-dp-seg-btn"
            disabled={busy}
            onClick={() => update({ channel: "orca" })}
          >
            交给 Orca
          </button>
        </div>
      </div>

      {/* 执行助手选择 + 常驻模型/推理强度/额度 + 设为主导 */}
      <div className="next-dp-section">
        <div className="next-dp-assistants-head">
          <span className="next-dp-label">执行助手</span>
          <div className="next-dp-picker-wrap">
            <button
              ref={pickerTriggerRef}
              type="button"
              data-feature="DISPATCH-01.01"
              className="next-dp-picker-trigger"
              aria-expanded={pickerOpen}
              aria-haspopup="dialog"
              disabled={busy}
              onClick={togglePicker}
            >
              {displayTargets.length > 0 && (
                <span className="next-dp-avatar-stack">
                  {displayTargets.map((target) => (
                    <AssistantAvatar key={target.id} name={target.name} />
                  ))}
                </span>
              )}
              <span>
                {displayTargets.length
                  ? orca
                    ? displayTargets[0].name
                    : `已选 ${displayTargets.length} 位助手`
                  : "选择执行助手"}
              </span>
              <ChevronDown className="size-3.5" aria-hidden="true" />
            </button>

            <div
              ref={pickerPopoverRef}
              popover="auto"
              role="dialog"
              aria-label="选择执行助手"
              className="next-dp-popover"
            >
              {agents.length ? (
                <div className="next-dp-popover-list">
                  {agents.map((item) => {
                    const checked = recipients.includes(item.name);
                    const orcaUnsupported =
                      orca && orcaOptions && !orcaOptions.agents.includes(item.name);
                    const statusText = orca
                      ? !orcaOptions
                        ? orcaError
                          ? "Orca 未运行"
                          : "待确认"
                        : orcaUnsupported
                          ? "Orca 未安装"
                          : "可用"
                      : AVAILABILITY_LABELS[available(item.name, !!item.structured_chat)] || "待确认";

                    if (orca) {
                      return (
                        <label key={item.id} className="next-dp-popover-item">
                          <span className="next-dp-popover-item-left">
                            <input
                              type="radio"
                              name={`orca-agent-${card.id}`}
                              aria-label={item.name}
                              checked={checked}
                              disabled={busy || Boolean(orcaUnsupported)}
                              onChange={() => {
                                update({
                                  recipients: [item.name],
                                  lead: item.name,
                                  recipientsTouched: true,
                                });
                                closePicker();
                              }}
                            />
                            <AssistantAvatar name={item.name} />
                            <span>{item.name}</span>
                          </span>
                          <span className="next-dp-popover-status">{statusText}</span>
                        </label>
                      );
                    }

                    return (
                      <label key={item.id} className="next-dp-popover-item">
                        <span className="next-dp-popover-item-left">
                          <input
                            type="checkbox"
                            aria-label={item.name}
                            checked={checked}
                            disabled={busy}
                            onChange={(event) => {
                              const nextChecked = event.target.checked;
                              const nextRecipients = nextChecked
                                ? [...recipients, item.name]
                                : recipients.filter((name) => name !== item.name);
                              const nextLead = nextRecipients.includes(lead) ? lead : "";
                              update({
                                recipients: nextRecipients,
                                lead: nextLead,
                                recipientsTouched: true,
                              });
                            }}
                          />
                          <AssistantAvatar name={item.name} />
                          <span>{item.name}</span>
                        </span>
                        <span className="next-dp-popover-status">{statusText}</span>
                      </label>
                    );
                  })}
                </div>
              ) : (
                <div className="next-dp-empty-agents">
                  <p>暂无可用执行助手，请先在设置中启用助手。</p>
                  <button
                    type="button"
                    className="next-btn next-btn-secondary next-btn-sm"
                    onClick={() => {
                      closePicker();
                      location.hash = "#/settings/assistants";
                    }}
                  >
                    前往设置启用助手
                  </button>
                </div>
              )}
            </div>
          </div>
        </div>

        {displayTargets.length > 0 && (
          <ul data-feature="DISPATCH-01.03" className="next-dp-agent-list">
            {displayTargets.map((target) => {
              const { model, effort, efforts, models, badModel, badEffort } = modelOptions(target);
              const status = statuses[target.name];
              return (
                <li key={target.id} className="next-dp-agent-row">
                  <div className="next-dp-agent-main">
                    <div className="next-dp-agent-identity">
                      <AssistantAvatar name={target.name} />
                      <span>{target.name}</span>
                      {multi && (
                        <span data-feature="DISPATCH-01.04">
                          {leadAgent === target.name ? (
                            <span className="next-dp-lead-badge">主导</span>
                          ) : (
                            <button
                              type="button"
                              className="next-btn next-btn-secondary next-btn-sm"
                              disabled={busy}
                              onClick={() => update({ lead: target.name })}
                            >
                              设为主导
                            </button>
                          )}
                        </span>
                      )}
                    </div>

                    <div className="next-dp-model-controls">
                      {multi && leadAgent !== target.name ? (
                        <span className="next-muted-xs">使用默认模型（多助手时只有主导助手可选模型）</span>
                      ) : <>
                      {((canChooseModel(target) && models.length > 0) || !!model) && (
                        <NextSelect
                          variant="field"
                          aria-label={`${target.name} 模型`}
                          value={model}
                          disabled={busy}
                          onChange={(event) =>
                            choose(target.name, {
                              model: event.target.value,
                              ...(orca ? { effort: "" } : {}),
                            })
                          }
                        >
                          <option value="">使用助手默认模型</option>
                          {badModel && (
                            <option value={model} disabled>
                              {model} · 不可用
                            </option>
                          )}
                          {canChooseModel(target) &&
                            models.map((item) => (
                              <option key={item} value={item}>
                                {item}
                              </option>
                            ))}
                        </NextSelect>
                      )}

                      {(efforts.length > 0 || !!effort) && (
                        <NextSelect
                          variant="field"
                          aria-label={`${target.name} 推理强度`}
                          value={effort}
                          disabled={busy}
                          onChange={(event) =>
                            choose(target.name, { effort: event.target.value })
                          }
                        >
                          <option value="">默认强度</option>
                          {badEffort && (
                            <option value={effort} disabled>
                              {effort} · 不可用
                            </option>
                          )}
                          {efforts.map((item) => (
                            <option key={item} value={item}>
                              {item}
                            </option>
                          ))}
                        </NextSelect>
                      )}
                      </>}
                    </div>
                  </div>

                  {hasAssistantStatus(target.name) && (
                    <div className="next-dp-quota-line">
                      {statusLoading && !status
                        ? "正在核实额度…"
                        : status?.quota.length
                          ? status.quota
                              .map(
                                (quota) =>
                                  `${quota.label} · 剩余 ${Math.round(quota.remaining)}%`,
                              )
                              .join(" · ")
                          : "额度未接入"}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}

        {multi && leadMissing && (
          <p className="next-dp-notice-info">
            多助手派单需先指定一位主导助手，由主导负责拆分并启动分工。
          </p>
        )}

        {unsupported && (
          <p className="next-dp-notice-info">
            {unsupported.name} 暂不支持本机运行，请改选其他助手或切换到「交给 Orca」。
          </p>
        )}

        {orca && (
          <div data-feature="DISPATCH-01.02" className="grid gap-2 border-t pt-3" style={{ borderColor: "var(--next-border-subtle)" }}>
            <div className="next-dp-orca-row">
              <div className="next-dp-orca-field">
                <label htmlFor={orcaWsSelectId} className="next-dp-label">
                  Orca 工作区
                </label>
                <NextSelect
                  id={orcaWsSelectId}
                  variant="field"
                  aria-label="Orca 工作区"
                  value={orcaWorkspace?.selector || ""}
                  disabled={busy || orcaLoading || !orcaOptions}
                  onChange={(event) => update({ orcaWorktree: event.target.value })}
                >
                  {(!cardWorkspace || !orcaOptions) && (
                    <option value="" disabled={!orcaOptions || !cardDirectory}>
                      {orcaLoading
                        ? "正在读取 Orca 工作区…"
                        : !orcaOptions
                          ? "Orca 工作区不可用"
                          : cardDirectory
                            ? "发送时注册当前工作区"
                            : "选择 Orca 工作区"}
                    </option>
                  )}
                  {orcaOptions?.worktrees.map((row) => (
                    <option key={row.selector} value={row.selector}>
                      {row.branch ? `${row.name} · ${row.branch}` : row.name}
                    </option>
                  ))}
                </NextSelect>
              </div>

              <label className="next-dp-checkbox-label">
                <input
                  type="checkbox"
                  checked={draft.orcaFocus ?? false}
                  disabled={busy}
                  onChange={(event) => update({ orcaFocus: event.target.checked })}
                />
                <span>发送后聚焦到 Orca</span>
              </label>
            </div>

            {orcaError && (
              <div className="next-dp-orca-error" role="status">
                <div>
                  <strong>Orca 未运行</strong> · 请先启动 Orca 桌面端并打开目标项目工作区，再重试。
                </div>
                <button
                  type="button"
                  className="next-btn next-btn-secondary next-btn-sm"
                  onClick={() => setOrcaReloadTick((tick) => tick + 1)}
                >
                  <RefreshCw className="size-3.5" aria-hidden="true" />
                  <span>重试</span>
                </button>
              </div>
            )}
          </div>
        )}
      </div>

      {/* 补充交付要求 + 派单提示词（无目标/完成标准输入框） */}
      <NextDispatchSkillField
        label="补充交付要求"
        placeholder="补充本步交付要求，输入 / 可插入本地技能"
        skills={localSkills}
        value={objective}
        disabled={action.busy}
        onChange={(nextObjective) => update({ objective: nextObjective })}
        onSkill={(value, name) => selectSkill("objective", value, name)}
      />

      {(prompt || promptScope) && (
        <div data-feature="DISPATCH-02.03" className="grid gap-2">
          <NextDispatchSkillField
            label="派单提示词"
            multiline
            skills={localSkills}
            value={prompt}
            disabled={busy}
            onChange={(nextPrompt) => update({ prompt: nextPrompt })}
            onSkill={(value, name) => selectSkill("prompt", value, name)}
          />
          <p className="next-muted-xs">
            {promptMeta ? `${promptMeta} · ` : ""}
            {orca ? "确认或修改指令后，点击「发送到 Orca」。" : "确认或修改指令后，点击「发给助手」。"}
          </p>
        </div>
      )}

      {manualSkills.length > 0 && (
        <div data-feature="DISPATCH-02.01" className="next-dp-skills-chips" aria-label="已手选 Skills">
          {manualSkills.map((name) => (
            <button
              key={name}
              type="button"
              className="next-btn next-btn-secondary next-btn-sm"
              aria-label={`取消关联 ${name}`}
              disabled={busy}
              onClick={() =>
                update({
                  manualSkills: manualSkills.filter((skill) => skill !== name),
                  matchedSkills: draft.matchedSkills.filter((skill) => skill !== name),
                })
              }
            >
              {name} ×
            </button>
          ))}
        </div>
      )}

      {/* 更多设置（默认折叠，折叠时用小标签显示改过的项） */}
      <details data-feature="DISPATCH-01.05" className="next-disclosure">
        <summary className="next-disclosure-summary">
          <span className="next-dp-more-summary-tags">
            <span>更多设置</span>
            {planPreference && <span className="next-dp-summary-tag">先出方案</span>}
            {!orca && isolate && <span className="next-dp-summary-tag">隔离工作区</span>}
            {!planPreference && (orca || !isolate) && <span className="next-muted-xs">默认</span>}
          </span>
          <ChevronDown className="next-disclosure-chevron size-4" aria-hidden="true" />
        </summary>
        <div className="next-disclosure-body">
          <div className="next-dp-switches-grid">
            <div className="next-dp-switch-row">
              <div className="next-dp-switch-copy">
                <span className="next-dp-label">先出方案</span>
                <span className="next-muted-xs">
                  {multi
                    ? "开启后主导助手先给出计划，你确认后才启动分工"
                    : "开启后助手先输出执行计划，待你确认后再改文件"}
                </span>
              </div>
              <button
                type="button"
                role="switch"
                aria-label="先出方案"
                aria-checked={planPreference}
                disabled={action.busy}
                className="next-switch-track"
                onClick={() => update({ planPreference: !planPreference })}
              >
                <span className="next-switch-thumb" />
              </button>
            </div>

            {!orca && (
              <div className="next-dp-switch-row">
                <div className="next-dp-switch-copy">
                  <span className="next-dp-label">隔离工作区</span>
                  <span className="next-muted-xs">
                    开启后在目录旁建隔离工作区运行，不与其他派单争抢同一目录
                  </span>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-label="隔离工作区"
                  aria-checked={isolate}
                  disabled={action.busy}
                  className="next-switch-track"
                  onClick={() => update({ isolate: !isolate })}
                >
                  <span className="next-switch-thumb" />
                </button>
              </div>
            )}
          </div>
        </div>
      </details>

      {/* 主按钮行：生成指令 / 发给助手 / 发送到 Orca + 用模型润色指令 + 重新生成/取消生成 */}
      <div className="next-dp-actions-bar">
        <button
          type="button"
          data-feature="DISPATCH-03.01"
          className="next-btn next-btn-primary"
          disabled={Boolean(disabledReason)}
          aria-describedby={disabledReason ? primaryReasonId : undefined}
          onClick={() => void send()}
        >
          {needsGenerate ? (
            <Sparkles className="size-4" aria-hidden="true" />
          ) : (
            <Send className="size-4" aria-hidden="true" />
          )}
          <span>{primaryButtonLabel}</span>
        </button>

        {controller && (
          <button
            type="button"
            data-feature="DISPATCH-02.02"
            className="next-btn next-btn-secondary"
            onClick={() => cancelDispatchGeneration(card.id)}
          >
            取消生成
          </button>
        )}

        {!controller && !needsGenerate && (
          <button
            type="button"
            data-feature="DISPATCH-02.02"
            className="next-btn next-btn-secondary"
            disabled={action.busy}
            onClick={() => void generate()}
          >
            <Sparkles className="size-4" aria-hidden="true" />
            <span>重新生成</span>
          </button>
        )}

        <label
          className="next-dp-inline-toggle"
          title="关闭则用本地模板生成"
        >
          <button
            type="button"
            role="switch"
            aria-label="用模型润色指令"
            aria-checked={online}
            disabled={action.busy}
            className="next-switch-track"
            onClick={() => update({ onlinePreference: !online })}
          >
            <span className="next-switch-thumb" />
          </button>
          <span className="next-dp-label">用模型润色指令</span>
        </label>

        {disabledReason && (
          <span id={primaryReasonId} className="next-disabled-reason">
            {disabledReason}
          </span>
        )}
      </div>

      {prompt && promptScope !== scopeKey && (
        <div className="next-dp-notice-info">派单条件已变更，点击「生成指令」更新提示词。</div>
      )}
      {adapterError && <div className="next-dp-notice-error">{adapterError}</div>}
      {draft.notice && <div className="next-dp-notice-info">{draft.notice}</div>}
      {(action.error || draft.error || notice) && (
        <div className={action.error || draft.error ? "next-dp-notice-error" : "next-dp-notice-info"}>
          {action.error || draft.error || notice}
        </div>
      )}

      {/* 底部一行：派单历史 + 打开派单工作台 */}
      <div className="next-dp-footer-bar">
        <div data-feature="DISPATCH-04.01">
          <button
            type="button"
            className="next-btn next-btn-secondary next-btn-sm"
            aria-expanded={historyOpen}
            onClick={() => setHistoryOpen((prev) => !prev)}
          >
            <span>派单历史</span>
            <ChevronDown className="size-3.5" aria-hidden="true" />
          </button>
        </div>

        <button
          type="button"
          data-feature="CARD-05.03"
          className="next-btn next-btn-secondary next-btn-sm"
          onClick={openDesk}
        >
          打开派单工作台
        </button>
      </div>

      {historyOpen && (
        <NextDispatchHistoryList
          projectId={card.id}
          revision={dispatchRevision}
          onOpenDesk={openDesk}
        />
      )}
    </section>
  );
}
