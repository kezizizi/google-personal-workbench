# 样式 token 层（styles.css 顶部）

参照 AlignUI 的设计纪律落地：**中性灰阶打底、描边极轻、层次靠色阶不靠阴影、强调色只留给"当前/可点"**。
组件里不再出现裸色值与随手圆角，一律引用下面的变量。

## 一、色阶

| 组 | 变量 | 用途 |
|---|---|---|
| 中性 | `--gray-0 … --gray-900` | 唯一的色彩来源，共 13 档 |
| 表面 | `--bg` / `--surface` / `--surface-alt` / `--surface-sunken` | 页面底 → 卡片 → 次级块 → 凹陷区 |
| 表面渐层 | `--panel-bg` / `--toolbar-bg` | 面板底的微渐层 / 主栏工具条底的微渐层；**两条渐变取值不同，不可互换**（见 §十一） |
| 遮罩 | `--overlay-scrim` | 抽屉与弹窗背后压暗的半透明层 `rgba(28, 28, 28, 0.3)`，用在 `.drawer-backdrop`（六处） |
| 文本 | `--text` / `--text-muted` / `--text-faint` / `--text-inverse` | 对白底与 `#F5F5F5` 底三档全部 ≥ 4.5:1（实测见下表）；**按对比度单独校准，不等同于任何一档灰阶** |
| 描边 | `--border-soft` / `--border` / `--border-strong` | 内部分隔 / 容器 / hover |
| 品牌 | `--accent` `--accent-soft` `--accent-border` `--accent-ring` | 只用于选中、链接、进度、焦点环 |
| 实心按钮 | `--btn-primary-bg` / `--btn-primary-hover` | 炭黑，不用高饱和色（Align 的做法） |
| 语义 | `--danger` `--warn` `--ok` `--info` `--violet`（各带 `-soft`/`-border`） | 状态与告警 |
| 特例 | `--warn-bg` `--warn-strong` | 兼容旧引用、同步指示点 |

### 文本三档的实测对比度（2026-12-01 校准）

灰阶档位是**按视觉节奏**排的，文字色是**按对比度**单独校准的，**两者不再一一对应**：`--text-muted` 不再取 `gray-600`，`--text-faint` 不再取 `gray-500`（`gray-500` 已不承担文字色）。

| 文字 token | 值 | 对白底 | 对 `#F5F5F5` | 对 `#EEEEEE` |
|---|---|---|---|---|
| `--text` | `#2E2E2E` | 13.58:1 | 12.46:1 | 11.70:1 |
| `--text-muted` | `#575B63` | 6.81:1 | 6.25:1 | 5.87:1 |
| `--text-faint` | `#6B7078` | 4.98:1 | 4.57:1 | 4.30:1 |

口径：**对白底 / 对浅灰底**（`#F5F5F5` 是 `--surface-alt`，`#EEEEEE` 是 `--border-soft`，文字实际会压上去的两层灰底）。

- 辅助文字**不得压在 `#EEEEEE`（`--border-soft`）上**：那里只有 4.30:1，不达标，改用 `--text-muted`。压白底（4.98:1）和压 `#F5F5F5`（4.57:1）都是过的，别把这三层底混为一谈。
- 米白面板（`#FEFDFA → #FBF8F1`）上：正文 12.80–13.35:1、次要 6.42–6.70:1、辅助 4.70–4.90:1，都过。
- 改前实测（**已废弃**）：`gray-600` `#717784` 白底 4.49:1、`#EEEEEE` 底 3.87:1；`gray-500` `#9A9EA6` 白底 2.69:1。原先这里写"三档全部满足 AA"，与实测不符，已改。
- **复核（2026-12-01）**：上表十格数字按 WCAG 相对亮度公式重算过，与表内逐格相符；三档取值就是 `--text` / `--text-muted` / `--text-faint` 的落地值。判定口径与边界见 `STYLE.md` 第 2.1.1 节，两处必须同步改。

## 二、形状与节奏

- 圆角只有五档：`--radius-xs` 6 / `--radius-sm` 8 / `--radius` 10 / `--radius-lg` 12 / `--radius-full` 胶囊。
  面板与卡片用 `lg`，控件用 `sm`，徽章用 `xs`，药丸用 `full`。
- 间距只走 `--space-1 … --space-8`（4/6/8/10/12/16/20/24）。
- 阴影只三档：`--shadow-xs`（容器）/ `--shadow-sm`（卡片 hover）/ `--shadow-md`（浮层），另有 `--shadow-ring` 焦点环。

## 三、字体与动效

- 字号 `--fs-11 … --fs-20`，字重 `--fw-regular/medium/semibold`，字距 `--track-tight/label/wide`。
- `--fs-11` 是**元信息专用档**（计数、分组标题、时间、来源），不得用于正文、按钮文字、表单标签、表头；按钮与一切可点控件最小 12px。边界与豁免口径见 `STYLE.md` 第 3 节。
- 动效统一 `var(--dur-1|--dur-2) var(--ease)`，不要各写各的 0.12s/0.15s。
- `prefers-reduced-motion: reduce` 下用一条 `@media` 关掉位移动画。**这条覆盖必须写在被覆盖的 `animation` 声明之后**：同权重下后写者胜，写在前面等于没写。2026-12-01 就修掉过一处这样的失效规则（抽屉那条 `animation: none` 原先写在滑入动画之前，一直没生效），缘由、正确写法与自查口径见 `STYLE.md` 第 4.1 节。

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
- 写死颜色的两处受控例外（卡点三角的半透明红投影、放大画布的整屏遮罩）仍在 `styles.css` 里，理由与收敛方向见 `STYLE.md` 第 9.2 节；它们对应的 `--shadow-danger` / `--scrim` 两档 token **尚未建立**。
- **普查结论（2026-12-01）**：除上面这两处，`styles.css` 根变量段之外已经**没有"真正的着色决策"式的写死颜色，也没有第三处**。剩下的 `rgba(...)` 全部落在 `box-shadow` / `filter: drop-shadow` 的透明度里（中性黑 / 中性白，如 `rgba(28,28,28,.05)`、`rgba(255,255,255,.9)`），那只是阴影的强度参数，不是选色，不用搬进 token。所以"除了这两处还有若干处"这类旧印象作废，别再照着它去找。
- 抽屉背后那层遮罩**已经是 token**（`--overlay-scrim`，`rgba(28,28,28,.3)`），别跟上面那处整屏遮罩例外混为一谈：取值不同（`#0008` ≈ `rgba(0,0,0,.53)`），用途也不同（压暗但看得见后面 vs 盖住整屏只剩画布）。

> **已解决（2026-12-01 核实后从本清单移除）**：窄屏下卡片横向溢出。原先这里写着"窄屏（<900px）`.workspace` 仍是固定两列 `minmax(310px,355px) 1fr`，卡片会横向溢出，属既有问题"——与代码不符：`styles.css` 里已有 `@media (max-width: 960px) { .workspace { grid-template-columns: 1fr; } }`，主区域在窄屏会切成单列。打开页面把窗口拉窄即可看到。这条欠账已经还了，不要再照着它干活。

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
| 面板 | `--panel-bg` = `linear-gradient(180deg, #FEFDFA, #FBF8F1)` | 极淡米白；左栏面板与主栏面板共用同一个底 |
| 主栏工具条 | `--toolbar-bg` = `linear-gradient(180deg, #FFFFFF, #FDFBF6)` | 比面板底再亮一档，只用在 `.main-toolbar`。**与上一行是两条不同的渐变（起止都不同），不可互换** |
| 桌面（页面底） | `--canvas-bg` = `linear-gradient(168deg, #F7F4ED, #F1EDE3)` | 极淡米色 |
| 抽屉 / 弹窗遮罩 | `--overlay-scrim` = `rgba(28, 28, 28, 0.3)` | 压在内容之上的压暗层，用在 `.drawer-backdrop`（六处抽屉与弹窗共用） |

要换整体色调，只改 `:root` 里这三个变量：`--canvas-bg`（页面底）、`--panel-bg`（面板）、`--toolbar-bg`（主栏工具条）；组件不用动。遮罩浓淡改 `--overlay-scrim` 一处即全局生效（放大画布那层整屏遮罩不在此列，见 §五）。
不要再给面板加暖灰渐变——上一版就是渐变末尾落到 `#F5F3EC`，在大片空白处看着像"灰"。
别把 `--panel-bg` 与 `--toolbar-bg` 合成一个变量：它们服务的是两种表面（大块面板底 vs 一条工具条底），本来就不同色，合并了就会互相牵连。

## 十二、节点「负责 Agent」

- 字段：`node.agents: string[]`，只对 `owner === "agent"` 生效，切到 human 时清空
- 画布侧：`action_canvas.js` 的 `agentPickerHtml()` 渲染芯片，`getAgents()` 由 `app.js` 注入（取 `STATE.overview.agents`）
- 服务端：`action_graph._clean_agents()` 清洗（去空、去重、上限 5、只保留 ALLOWED_AGENTS 内的）
- 派单：`llm_service` 在 scoped 与整卡两条路径都会拼【步骤负责人约束（硬性）】
- 节点内展示：`.node-agents`（11px，accent-soft 底），随选择即时重绘
- 清单一律以 `config.ALLOWED_AGENTS` 为准，未知名字在归一化时丢弃，不做静默保留

## 十三、动 token 层的两条硬检查

- **对账**：改完跑一次「引用与定义对账」（命令、三种判定与实跑输出见 `STYLE.md` 第 13.1 节）。卡验收的只有一条——"引用了未定义变量、且没带兜底"必须为空；带兜底的引用要逐条确认兜底是否还需要，没人引用的定义记下来就行。
- **写死值**：加任何裸色值之前先看 `STYLE.md` 第 9.2 节的受控例外表。只有登记在案的两处（卡点三角的半透明红投影、放大画布的整屏遮罩）算例外，其余一律走 `var(--…)`；要加新例外，先补 token 再说。注意口径：除这两处外，全文剩下的写死值只是 `box-shadow` / `drop-shadow` 里的阴影透明度（中性黑 / 白），不算"着色决策"，别把它们当成新例外往表里加。
