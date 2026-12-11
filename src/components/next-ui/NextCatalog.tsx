import { useState } from "react";
import { Plus } from "lucide-react";
import {
  NextButton,
  NextCheckbox,
  NextDialog,
  NextDisabledReason,
  NextDisclosure,
  NextDrawer,
  NextEmpty,
  NextMenu,
  NextNotice,
  NextProgress,
  NextPopover,
  NextReason,
  NextSegmented,
  NextSelect,
  NextSwitch,
  NextTabs,
  NextTimePicker,
  NextToast,
  useNextToast,
} from "./index";

/** 组件目录页：#/__next-ui 访问，不进导航；用于设计核对与 next_ui_browser_test.py。 */
export function NextCatalog() {
  const [dialogOpen, setDialogOpen] = useState(false);
  const [on, setOn] = useState(false);
  const [tab, setTab] = useState("one");
  const [seg, setSeg] = useState("local");
  const [time, setTime] = useState("09:00");
  const [picked, setPicked] = useState("");
  const [timeChanges, setTimeChanges] = useState(0);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [checked, setChecked] = useState(true);
  const { toast, show, dismiss } = useNextToast();

  // 标签栏在两处渲染（与行动卡页一致）：切换后原标签栏被卸载，用来验证键盘切换后焦点仍在选中标签上。
  const TABS = (
            <NextTabs
              aria-label="示例页签"
              value={tab}
              onValueChange={setTab}
              tabs={[{ id: "one", label: "行动图" }, { id: "two", label: "派单" }]}
            />
  );

  return (
    <div className="ui-shell-next">
      <main className="next-catalog" aria-label="新版组件目录">
        <h1 className="next-empty-title">新版组件目录</h1>

        <section className="next-catalog-section" aria-label="按钮">
          <h2 className="next-dialog-title">按钮</h2>
          <div className="next-catalog-row">
            <NextButton variant="primary">主按钮</NextButton>
            <NextButton>次按钮</NextButton>
            <NextButton variant="ghost">幽灵</NextButton>
            <NextButton variant="danger-outline">危险描边</NextButton>
            <NextButton variant="danger-solid">危险实心</NextButton>
            <NextButton size="sm"><Plus className="size-3.5" aria-hidden="true" />小按钮</NextButton>
            <NextButton size="icon" aria-label="添加"><Plus className="size-4" aria-hidden="true" /></NextButton>
            <NextButton disabled>禁用</NextButton>
          </div>
        </section>

        <section className="next-catalog-section" aria-label="禁用原因">
          <h2 className="next-dialog-title">禁用原因</h2>
          <div className="next-catalog-row">
            <NextReason reason="请先填写名称">
              <NextButton variant="primary" disabled>保存</NextButton>
            </NextReason>
            <NextButton disabled aria-describedby="catalog-reason">导出</NextButton>
            <NextDisabledReason id="catalog-reason">没有可导出的内容</NextDisabledReason>
          </div>
        </section>

        <section className="next-catalog-section" aria-label="下拉">
          <h2 className="next-dialog-title">下拉</h2>
          <div className="next-catalog-row">
            <NextSelect aria-label="表单下拉" defaultValue="b"><option value="a">选项一</option><option value="b">选项二</option></NextSelect>
            <NextSelect variant="pill" aria-label="胶囊下拉" defaultValue="a"><option value="a">全部状态</option><option value="b">进行中</option></NextSelect>
          </div>
        </section>

        <section className="next-catalog-section" aria-label="开关、分段与标签页">
          <h2 className="next-dialog-title">开关、分段与标签页</h2>
          <div className="next-catalog-row">
            <NextSwitch aria-label="示例开关" checked={on} onCheckedChange={setOn} />
            <NextSegmented aria-label="运行方式" value={seg} onValueChange={setSeg} options={[{ value: "local", label: "本机运行" }, { value: "orca", label: "交给 Orca" }]} />
            {tab === "one" ? <div>{TABS}</div> : <span><span className="next-empty-inline">第二页</span>{TABS}</span>}
          </div>
        </section>

        <section className="next-catalog-section" aria-label="弹窗、菜单与提示">
          <h2 className="next-dialog-title">弹窗、菜单与提示</h2>
          <div className="next-catalog-row">
            <NextButton onClick={() => setDialogOpen(true)}>打开弹窗</NextButton>
            <NextMenu
              items={[
                { key: "up", label: "上移", disabled: true, reason: "已在最前", onSelect: () => show("上移") },
                { key: "down", label: "下移", onSelect: () => show("已下移") },
                { key: "pin", label: "置顶", onSelect: () => show("已置顶") },
              ]}
            />
            <NextButton onClick={() => show("已保存")}>弹出提示</NextButton>
            <NextButton onClick={() => show("出错了", "danger")}>弹出错误提示</NextButton>
          </div>
        </section>

        <section className="next-catalog-section" aria-label="折叠区与空状态">
          <h2 className="next-dialog-title">折叠区与空状态</h2>
          <NextDisclosure title="进展记录" count={2}>
            <p className="next-empty-inline">折叠区内容</p>
          </NextDisclosure>
          <NextEmpty>暂无记录。</NextEmpty>
          <NextEmpty variant="card" action={<NextButton size="sm">新建</NextButton>}>还没有行动卡。</NextEmpty>
          <NextEmpty variant="panel" title="没有派单" action={<NextButton variant="primary">去看板</NextButton>}>先在看板里选一张行动卡。</NextEmpty>
        </section>

        <section className="next-catalog-section" aria-label="时间选择器">
          <h2 className="next-dialog-title">时间选择器</h2>
          <NextTimePicker label="开始时间" value={time} onChange={(next) => { setTime(next); setTimeChanges((n) => n + 1); }} offsets />
          <p data-testid="time-changes">变更次数：{timeChanges}</p>
          <p data-testid="time-value">当前值：{time || "未设置"}</p>
          <NextTimePicker label="结束时间" value={picked} onChange={setPicked} offsets />
          <p data-testid="time-value-2">当前值：{picked || "未设置"}</p>
        </section>

        <section className="next-catalog-section" aria-label="勾选框与浮层">
          <h2 className="next-dialog-title">勾选框与浮层</h2>
          <div className="next-catalog-row">
            <NextCheckbox label="示例勾选" checked={checked} onCheckedChange={setChecked} />
            <NextCheckbox label="禁用勾选" checked={false} onCheckedChange={() => undefined} disabled />
            <NextPopover trigger="示例浮层" triggerLabel="示例浮层" panelLabel="示例浮层内容">
              {(close) => (
                <>
                  <NextCheckbox label="浮层内勾选" checked={checked} onCheckedChange={setChecked} />
                  <NextButton size="sm" onClick={close}>收起</NextButton>
                </>
              )}
            </NextPopover>
          </div>
        </section>

        <section className="next-catalog-section" aria-label="抽屉、复选框、提示条与进度条">
          <h2 className="next-dialog-title">抽屉、复选框、提示条与进度条</h2>
          <div className="next-catalog-row">
            <NextButton onClick={() => setDrawerOpen(true)}>打开抽屉</NextButton>
          </div>
          <NextNotice tone="info">这是一条说明。</NextNotice>
          <NextNotice tone="attention" action={<NextButton size="sm">重试</NextButton>}>这是一条需要你介入的提示。</NextNotice>
          <NextProgress aria-label="示例进度" value={40} />
        </section>
      </main>

      <NextDrawer open={drawerOpen} title="示例抽屉" onClose={() => setDrawerOpen(false)}>
        <input aria-label="抽屉里的输入" className="next-field-input" defaultValue="" />
        <NextButton variant="primary" onClick={() => setDrawerOpen(false)}>完成</NextButton>
      </NextDrawer>

      <NextDialog open={dialogOpen} title="示例弹窗" onClose={() => setDialogOpen(false)}>
        <p className="next-empty-inline">按 Esc 或点关闭，可再次打开。</p>
        <NextButton variant="primary" onClick={() => setDialogOpen(false)}>确定</NextButton>
      </NextDialog>
      <NextToast toast={toast} onDismiss={dismiss} />
    </div>
  );
}
