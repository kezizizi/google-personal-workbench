import { useEffect, useRef, useState } from "react";
import { CheckCircle2, Plus, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import type { Report } from "@/lib/apiTypes";
import type { Setup } from "@/lib/model";
import { collectorInstallOutcome } from "@/lib/setup";
import { messagesDefaults } from "@/lib/nextSettings";
import { useAction } from "./shared";
import { NextButton, NextNotice, NextSelect, NextSwitch, NextTimePicker } from "./next-ui";
import { NextWechatScope } from "./NextWechatScope";
import { Pill, ReasonButton, SettingsField, SettingsNotice, SettingsSection } from "./NextSettingsParts";

export type MessagesForm = ReturnType<typeof useMessagesForm>;

/** 消息来源的表单状态放在页面顶层：切到别的标签再回来，没保存的修改还在（与旧版一致）。 */
export function useMessagesForm(setup?: Setup) {
  const initial = messagesDefaults(setup);
  const [wechat, setWechatRaw] = useState(initial.wechat);
  const [scheduleMode, setScheduleModeRaw] = useState(initial.scheduleMode);
  const [intervalHours, setIntervalHoursRaw] = useState(initial.intervalHours);
  const [fixedTimes, setFixedTimesRaw] = useState<string[]>(initial.fixedTimes);
  const touched = useRef(false);
  const filled = useRef(!!setup);
  // setup 首次到达时若用户还没改过，就用保存值填充；否则保存会把默认值写回去（例如把微信采集关掉）
  useEffect(() => {
    if (filled.current || !setup) return;
    filled.current = true;
    if (touched.current) return;
    const next = messagesDefaults(setup);
    setWechatRaw(next.wechat); setScheduleModeRaw(next.scheduleMode); setIntervalHoursRaw(next.intervalHours); setFixedTimesRaw(next.fixedTimes);
  }, [setup]);
  const mark = <T,>(set: (value: T | ((current: T) => T)) => void) => (value: T | ((current: T) => T)) => { touched.current = true; set(value); };
  return { wechat, setWechat: mark(setWechatRaw), scheduleMode, setScheduleMode: mark(setScheduleModeRaw), intervalHours, setIntervalHours: mark(setIntervalHoursRaw),
    fixedTimes, setFixedTimes: mark(setFixedTimesRaw) };
}

type Props = {
  setup?: Setup; refresh: () => Promise<void>; form: MessagesForm; legacyVisible: boolean;
  save: <T>(send: (body: T) => Promise<unknown>, body: T) => Promise<void>; busy: boolean; goLegacy: () => void;
};

const MAX_TIMES = 6;

export function NextSettingsMessages({ setup, refresh, form, legacyVisible, save, busy, goLegacy }: Props) {
  const { wechat, setWechat, scheduleMode, setScheduleMode, intervalHours, setIntervalHours, fixedTimes, setFixedTimes } = form;
  const [probe, setProbe] = useState<Report>();
  const [installNote, setInstallNote] = useState<ReturnType<typeof collectorInstallOutcome>>();
  const probeAction = useAction();
  const installAction = useAction();
  const off = wechat ? undefined : "先打开上面的「启用微信采集」";
  const ready = probe && "ready" in probe ? probe.ready === true : !!setup?.wechat_available;
  const probeReason = probe && typeof probe.reason === "string" && probe.reason ? probe.reason : "";

  return <div className="next-settings-stack">
    <SettingsSection title="微信采集" description="采集后，只有允许分析的会话才会发送给后台模型。识别到的事项会进入收件箱。">
      <label className="next-settings-inline" data-feature="SETTINGS-01.01">
        <NextSwitch checked={wechat} onCheckedChange={setWechat} aria-label="启用微信采集" />
        <span>启用微信采集</span><Pill tone={wechat ? "success" : "neutral"}>{wechat ? "已开启" : "未开启"}</Pill>
      </label>
    </SettingsSection>

    <SettingsSection title="采集范围" description="决定哪些微信会话被采集和分析。没有规则的新会话会先保存在本机，并出现在收件箱等你确认。">
      <NextWechatScope setup={setup} refresh={refresh} goDetect={() => document.getElementById("next-settings-collector")?.scrollIntoView({ block: "center" })} />
    </SettingsSection>

    <SettingsSection title="采集调度" label="采集调度" data-feature="SETTINGS-01.01">
      <SettingsField label="采集调度方式" hint={off}>
        <NextSelect value={scheduleMode} onChange={event => setScheduleMode(event.target.value)} disabled={!wechat}>
          <option value="manual">仅手动触发</option><option value="interval">按固定间隔</option><option value="fixed_times">每日定点采集</option>
        </NextSelect>
      </SettingsField>
      {scheduleMode === "interval" && <SettingsField label="间隔小时数" hint={off}>
        <NextSelect value={intervalHours} disabled={!wechat} onChange={event => setIntervalHours(event.target.value)}>
          {[1, 2, 3, 4, 6, 8, 12, 24].map(h => <option key={h} value={String(h)}>每 {h} 小时</option>)}
        </NextSelect>
      </SettingsField>}
      {scheduleMode === "fixed_times" && <div className="next-settings-card" role="group" aria-label="每日定点时间">
        <div className="next-settings-row next-settings-between">
          <span className="next-settings-card-title">每日定点时间</span>
          <ReasonButton size="sm" reason={off ?? (fixedTimes.length >= MAX_TIMES ? `最多 ${MAX_TIMES} 个时间点` : undefined)}
            onClick={() => setFixedTimes(cur => [...cur, "12:00"])}><Plus className="size-3.5" aria-hidden="true" />添加时间点</ReasonButton>
        </div>
        <div className="next-settings-times">
          {fixedTimes.map((value, index) => <div key={index} className="next-settings-row">
            <NextTimePicker label={`定点时间 ${index + 1}`} value={value} disabled={!wechat}
              onChange={next => setFixedTimes(cur => cur.map((t, i) => i === index ? next : t))} />
            {fixedTimes.length > 1 && <NextButton size="icon" variant="ghost" aria-label="移除时间点" disabled={!wechat}
              onClick={() => setFixedTimes(cur => cur.filter((_, i) => i !== index))}><Trash2 className="size-4" aria-hidden="true" /></NextButton>}
          </div>)}
        </div>
      </div>}
      {wechat && scheduleMode !== "manual" && <p className="next-settings-hint">定时采集会发送规则允许分析的会话消息。服务商与模型 · {setup?.background_model_label || "未配置"}</p>}
      <NextButton variant="primary" className="justify-self-start" disabled={busy} onClick={() => void save(api.saveMessages as (body: unknown) => Promise<unknown>, {
        wechat, schedule_mode: scheduleMode,
        ...(scheduleMode === "interval" ? { interval_hours: Number(intervalHours) || 2 } : {}),
        ...(scheduleMode === "fixed_times" ? { fixed_times: fixedTimes } : {}),
      })}>保存消息来源</NextButton>
    </SettingsSection>

    <SettingsSection title="微信采集工具" label="微信采集工具" data-feature="SETTINGS-01.02">
      <div id="next-settings-collector" className="next-settings-card">
        <div className="next-settings-row next-settings-between">
          <span className="next-settings-row">{ready && <CheckCircle2 className="size-4" aria-hidden="true" />}
            <Pill tone={ready ? "success" : "attention"}>{ready ? "微信采集工具已就绪" : "未安装或未配置完成"}</Pill></span>
          <NextButton size="sm" disabled={probeAction.busy || busy} onClick={() => void probeAction.run(async () => setProbe(await api.probeWechat()))}>
            {probeAction.busy ? "正在检测…" : "检测采集工具"}</NextButton>
        </div>
        {!ready && <p className="next-settings-hint">{probeReason || "尚未检测到可用的微信采集工具。"}</p>}
        {!ready && <div className="next-settings-row">
          <ReasonButton size="sm" reason={!setup ? "设置还在读取，稍后再试" : undefined} disabled={installAction.busy}
            onClick={() => void installAction.run(async () => {
              const outcome = collectorInstallOutcome(await api.installWechatCollector());
              setInstallNote(outcome);
              if (outcome.ready) await refresh();
            })}>{installAction.busy ? "正在安装…" : "一键安装采集工具"}</ReasonButton>
          {legacyVisible && <NextButton size="sm" variant="secondary" onClick={goLegacy}>前往旧数据迁移</NextButton>}
        </div>}
        <SettingsNotice error={probeAction.error || installAction.error} />
        {installNote && !installAction.error && <NextNotice tone={installNote.failed ? "danger" : "info"}>{installNote.text}</NextNotice>}
      </div>
    </SettingsSection>
  </div>;
}
