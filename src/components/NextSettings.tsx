import { useEffect, useState } from "react";
import { publishSettingsTab } from "@/lib/paletteContext";
import { api } from "@/lib/api";
import type { Report, SettingsResult } from "@/lib/apiTypes";
import type { SettingsPageProps } from "@/lib/pageRegistry";
import { registerNextPage } from "@/lib/pageSwitch";
import { SETTINGS_GROUPS, legacyTabVisible, resolveSettingsTab, settingsTabs } from "@/lib/nextSettings";
import { routeHash } from "@/lib/routes";
import { cn } from "@/lib/utils";
import { useAction } from "./shared";
import { NextSelect, NextToast, useNextToast } from "./next-ui";
import { NextSettingsMessages, useMessagesForm } from "./NextSettingsMessages";
import { NextSettingsModels } from "./NextSettingsModels";
import { NextSettingsAssistants } from "./NextSettingsAssistants";
import { NextSettingsPreferences } from "./NextSettingsPreferences";
import { NextSettingsDiagnostics, NextSettingsIdentity, NextSettingsInterface, NextSettingsLegacy, NextSettingsTime, useTimeForm } from "./NextSettingsSystem";
import { SettingsNotice } from "./NextSettingsParts";

/** 新版设置页：左侧分组导航（窄屏改顶部下拉）+ 当前标签的面板。数据与动作全部复用旧版接口与逻辑。 */
export function NextSettings({ setup, refresh, tab }: SettingsPageProps) {
  const [migration, setMigration] = useState<Report>();
  const [report, setReport] = useState<Report>();
  const action = useAction();
  const { toast, show, dismiss } = useNextToast();
  const messages = useMessagesForm(setup);
  const timeForm = useTimeForm(setup);
  const googleCredentialPresent = !!setup?.keys?.includes("google:bundle");
  const hasMigration = (Array.isArray(migration?.actions) && migration.actions.length > 0) || (Array.isArray(migration?.failures) && migration.failures.length > 0);
  // 本次会话里执行过迁移（有报告）时，即使已无可迁移内容也保留标签，让用户看到结果
  const showLegacy = legacyTabVisible(googleCredentialPresent, hasMigration) || !!report;
  const current = resolveSettingsTab(tab, showLegacy);
  const label = settingsTabs().find(item => item.id === current)?.label ?? "";

  // 命令面板按当前标签显示快捷指令（身份档案 → 起草身份档案；消息来源 → 设置微信采集范围）
  useEffect(() => { publishSettingsTab(current); return () => publishSettingsTab(); }, [current]);

  useEffect(() => {
    const controller = new AbortController();
    api.legacyReport(controller.signal).then(setMigration).catch(() => undefined);
    return () => controller.abort();
  }, []);

  const go = (id: string) => { setReport(undefined); location.hash = routeHash({ region: "settings", tab: id }); };
  const save = async <T,>(send: (body: T) => Promise<unknown>, body: T) => {
    await action.run(async () => {
      const result = await send(body) as SettingsResult;
      show(result?.warning || result?.message || "设置已保存");
      await refresh();
    });
  };

  return <section className="ui-settings-next" aria-label="设置">
    <div className="next-settings-layout">
      <nav className="next-settings-nav" aria-label="设置分组">
        {SETTINGS_GROUPS.map(group => {
          const tabs = group.tabs.filter(item => showLegacy || item.id !== "legacy");
          return <div key={group.id} className="next-settings-group">
            <p className="next-settings-group-title">{group.label}</p>
            <ul>{tabs.map(item => <li key={item.id}>
              <a href={routeHash({ region: "settings", tab: item.id })} aria-current={item.id === current ? "page" : undefined}
                className={cn("next-settings-nav-link")} onClick={event => { event.preventDefault(); go(item.id); }}>{item.label}</a></li>)}</ul>
          </div>;
        })}
      </nav>
      <div className="next-settings-narrow-nav">
        <NextSelect aria-label="设置页面" value={current} onChange={event => go(event.target.value)}>
          {SETTINGS_GROUPS.map(group => <optgroup key={group.id} label={group.label}>
            {group.tabs.filter(item => showLegacy || item.id !== "legacy").map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</optgroup>)}
        </NextSelect>
      </div>

      <div className="next-settings-main" id={`next-settings-panel-${current}`} role="region" aria-label={label}>
        <h2 className="next-settings-h2">{label}</h2>
        <SettingsNotice error={action.error} />
        {current === "messages" && <NextSettingsMessages setup={setup} refresh={refresh} form={messages} legacyVisible={showLegacy} save={save} busy={action.busy} goLegacy={() => go("legacy")} />}
        {current === "models" && <NextSettingsModels setup={setup} refresh={refresh} toast={show} />}
        {current === "assistants" && <NextSettingsAssistants setup={setup} refresh={refresh} toast={show} />}
        {current === "preferences" && <NextSettingsPreferences setup={setup} />}
        {current === "identity" && <NextSettingsIdentity />}
        {current === "time" && <NextSettingsTime setup={setup} form={timeForm} save={save} busy={action.busy} />}
        {current === "interface" && <NextSettingsInterface />}
        {current === "legacy" && <NextSettingsLegacy googleCredentialPresent={googleCredentialPresent} hasMigration={hasMigration} migration={migration}
          setMigration={setMigration} report={report} setReport={setReport} refresh={refresh} toast={show} />}
        {current === "diagnostics" && <NextSettingsDiagnostics />}
      </div>
    </div>
    <NextToast toast={toast} onDismiss={dismiss} />
  </section>;
}

registerNextPage("settings", NextSettings);
