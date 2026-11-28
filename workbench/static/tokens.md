# 样式 token 层（styles.css 顶部）

参照 AlignUI 的设计纪律落地：**中性灰阶打底、描边极轻、层次靠色阶不靠阴影、强调色只留给"当前/可点"**。
组件里不再出现裸色值与随手圆角，一律引用下面的变量。

## 一、色阶

| 组 | 变量 | 用途 |
|---|---|---|
| 中性 | `--gray-0 … --gray-900` | 唯一的色彩来源，共 13 档 |
| 表面 | `--bg` / `--surface` / `--surface-alt` / `--surface-sunken` | 页面底 → 卡片 → 次级块 → 凹陷区 |
| 文本 | `--text` / `--text-muted` / `--text-faint` / `--text-inverse` | 三档全部满足 AA |
| 描边 | `--border-soft` / `--border` / `--border-strong` | 内部分隔 / 容器 / hover |
| 品牌 | `--accent` `--accent-soft` `--accent-border` `--accent-ring` | 只用于选中、链接、进度、焦点环 |
| 实心按钮 | `--btn-primary-bg` / `--btn-primary-hover` | 炭黑，不用高饱和色（Align 的做法） |
| 语义 | `--danger` `--warn` `--ok` `--info` `--violet`（各带 `-soft`/`-border`） | 状态与告警 |
| 特例 | `--warn-bg` `--warn-strong` | 兼容旧引用、同步指示点 |

## 二、形状与节奏

- 圆角只有五档：`--radius-xs` 6 / `--radius-sm` 8 / `--radius` 10 / `--radius-lg` 12 / `--radius-full` 胶囊。
  面板与卡片用 `lg`，控件用 `sm`，徽章用 `xs`，药丸用 `full`。
- 间距只走 `--space-1 … --space-8`（4/6/8/10/12/16/20/24）。
- 阴影只三档：`--shadow-xs`（容器）/ `--shadow-sm`（卡片 hover）/ `--shadow-md`（浮层），另有 `--shadow-ring` 焦点环。

## 三、字体与动效

- 字号 `--fs-11 … --fs-20`，字重 `--fw-regular/medium/semibold`，字距 `--track-tight/label/wide`。
- 动效统一 `var(--dur-1|--dur-2) var(--ease)`，不要各写各的 0.12s/0.15s。

## 四、怎么换风格（这就是抽 token 的目的）

改一处即全局生效：

```css
/* 例：把主按钮从炭黑换成品牌蓝 */
:root { --btn-primary-bg: var(--accent); --btn-primary-hover: var(--accent-hover); }

/* 例：整体更圆 */
:root { --radius-sm: 10px; --radius: 12px; --radius-lg: 16px; }
```

想试 Coss 那种"黑白极简"，把 `--btn-primary-bg` 设成 `#000`、`--accent` 设成 `#111` 即可；
想试 Hero 那种"大圆角"，只改三个 radius 变量。

## 五、已知未做

- 暗色模式：token 层已经就位，只差加一段 `:root[data-theme="dark"]` 覆盖（约 20 行），本次未做。
- 窄屏（<900px）：`.workspace` 仍是固定两列 `minmax(310px,355px) 1fr`，卡片会横向溢出，属既有问题。

## 六、图标（icons.js）

`icons.js` 是一个 ES module，导出手写线条 SVG：24 网格、stroke 1.6、圆头圆角、颜色吃 `currentColor`。

```js
import { WB_ICON, WB_CAT_ICON } from "/icons.js";
WB_ICON("calendar")            // 16px
WB_ICON("check", "icon-sm")    // 14px
WB_CAT_ICON.academic           // "book"，分类 → 图标的映射
```

- 静态标记（顶栏、面板标题、抽屉标签页）直接内联同样的 SVG，不走 JS。
- 只有三档尺寸：`.icon` 16 / `.icon-sm` 14 / `.icon-lg` 18，不要自己写 width。
- 想加新图标：往 `icons.js` 的 `P` 里加一个路径字符串即可，键名就是图标名。
- 核对全部图标：打开 `/_icon-sheet.html`（开发用页面，34px 放大显示，不参与业务）。

## 七、抽屉（Drawer）

- 事务详情：`#project-drawer .drawer-panel` 占 **2/3 屏宽**（`66.66vw`，下限 720px、上限 1160px），从右侧滑入（`wbSlideIn` 200ms），`prefers-reduced-motion` 下自动关掉动画。
- 其他抽屉（简报 / AI 助手）仍是 720–740px，只继承了外壳与动效，不受详情页宽度影响。
- 内部用 `.drawer-grid` 两列分区：窄的字段区并排，长的区（内容 / 工作区 / 画布 / 记录）加 `.drawer-section-wide` 整行铺开；窗口窄于 1180px 自动回单列。
- 每个分区是 `.drawer-section`：头部 `图标 + 标题 + 右侧提示`，正文放字段，卡片式描边，自带圆角。
- 底部操作栏 sticky 贴底、实心白底 + 上边框，滚动时始终能保存。

## 八、左栏条目的选中反馈

点击左栏「未来 14 天」的任一条目，会先给该行加 `.is-selected`（蓝描边 + 淡蓝底 + 3px 焦点环 + 标题加粗变蓝），再打开右侧详情或日程详情弹窗；关闭面板 / 按 Esc / 切换条目都会清掉上一行的选中态。逻辑在 `app.js` 的 `selectTimelineRow()` 与 `clearTimelineSelection()`。

## 九、卡片"下一步"怎么算（app.js）

卡片上那几行「Agent / 人 + 步骤」不是取数组第一条，而是**按图算起点**：

```
起点 = 未完成步骤中，没有任何其他未完成步骤指向它的那些
```

所以改起点、删连线、加依赖之后，卡片会跟着变（画布 onChange 已经触发 `renderProjects()`，不用等保存）。
同时有多个起点时逐条列出，最多显示 3 条，多出的折叠成「另有 N 个起点」。

## 十、派单范围的入口

原来的「对此派单」按钮已合并掉。现在：**在画布上选中步骤 = 设定派单范围**，切到「智能派单」页时自动同步，范围提示条会列出选中步骤；点画布上的派单动作同样是先同步范围再跳页。

## 十一、底色分层（卡片之外那层）

三层，从上到下：

| 层 | 取值 | 说明 |
|---|---|---|
| 卡片 | `#FFFFFF` | 白，靠 1px 描边 + 轻投影浮起来 |
| 面板 | `linear-gradient(180deg, #FEFDFA, #FBF8F1)` | 极淡米白 |
| 桌面（页面底） | `--canvas-bg` = `linear-gradient(168deg, #F7F4ED, #F1EDE3)` | 极淡米色 |

要换整体色调，只改 `--canvas-bg`（页面底）与 `.panel` 的 background 两处。
不要再给面板加暖灰渐变——上一版就是渐变末尾落到 `#F5F3EC`，在大片空白处看着像"灰"。

## 十二、节点「负责 Agent」

- 字段：`node.agents: string[]`，只对 `owner === "agent"` 生效，切到 human 时清空
- 画布侧：`action_canvas.js` 的 `agentPickerHtml()` 渲染芯片，`getAgents()` 由 `app.js` 注入（取 `STATE.overview.agents`）
- 服务端：`action_graph._clean_agents()` 清洗（去空、去重、上限 5、只保留 ALLOWED_AGENTS 内的）
- 派单：`llm_service` 在 scoped 与整卡两条路径都会拼【步骤负责人约束（硬性）】
- 节点内展示：`.node-agents`（11px，accent-soft 底），随选择即时重绘
- 清单一律以 `config.ALLOWED_AGENTS` 为准，未知名字在归一化时丢弃，不做静默保留
