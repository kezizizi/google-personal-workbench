# STYLE.md · 个人工作台前端风格规范

> 这份文档是**所有在本仓库改前端的 Agent 的共识基准**。
> 它不是设计灵感，而是当前 `workbench/static/` 里已经落地的取值清单：写新组件前先查这里，照抄变量，不要重新发明。
> 最后更新：2026-12-01 ｜ 权威实现在 `workbench/static/styles.css` 与 `workbench/static/tokens.md`

---

## 0. 三条硬规矩

1. **零构建**：不加 npm 包、不引框架、不用 Web 字体、不跑打包。样式是手写 CSS + 内联 SVG，脚本是原生 ESM。
2. **只用 token**：颜色、圆角、间距、阴影、字号一律引用 `var(--…)`。样式表里除 `:root` 定义外不应出现裸 hex（画布模块已于 2026-12-01 并入 token，只剩**两处登记在案的受控例外**——卡点三角的半透明红投影与放大画布的整屏遮罩，见第 9.2 节；除这两处外，剩下的写死值全部只是阴影透明度里的中性黑 / 白，不是选色，普查口径见 9.2）。
3. **少即是多**：能靠留白和字重解决的，不要加边框、加图标、加色块。任何"看起来更丰富"的加法，先问一句它是否承担了信息。

---

## 1. 风格定位

参照 AlignUI 的 **Pragmatic Minimalism**，落到这套系统上是四条：

| 原则 | 具体表现 |
|---|---|
| 中性打底 | 底色是米色 / 灰阶，不用彩色背景块 |
| 描边极轻 | 分隔靠 1px `--border-soft`，不靠粗线、不靠阴影堆叠 |
| 强调色克制 | 品牌蓝**只**给"选中、链接、进度、焦点环" |
| 实心按钮用炭黑 | 主按钮是 `#2E2E2E`，不是高饱和蓝 |

一句话判断标准：**界面里最亮的那块应该是内容，不是装饰。**

---

## 2. 颜色

### 2.1 中性色阶（唯一色彩来源）

| token | 值 | 用途 |
|---|---|---|
| `--gray-0` | `#FFFFFF` | 卡片、抽屉、弹窗 |
| `--gray-25` | `#FCFCFC` | 极浅填充 |
| `--gray-50` | `#F7F7F7` | 输入框默认底 |
| `--gray-100` | `#F5F5F5` | `--surface-alt`，次级块 |
| `--gray-150` | `#EEEEEE` | `--border-soft`，内部分隔 |
| `--gray-200` | `#E8E8E8` | `--border`，容器描边 |
| `--gray-300` | `#E0E0E0` | 深一档分隔 |
| `--gray-400` | `#CCCCCC` | `--border-strong`，hover 描边 |
| `--gray-500` | `#9A9EA6` | 色阶本身（浅填充、禁用态描边）；**不再承担文字色** |
| `--gray-600` | `#717784` | 色阶本身；**不再承担文字色** |
| `--gray-700` | `#575B63` | 色阶；同时是 `--text-muted` 的取值（见 2.1.1） |
| `--gray-800` | `#3D3D3D` | 主按钮 hover |
| `--gray-900` | `#2E2E2E` | 色阶最深处；同时是 `--text` 的取值 |

### 2.1.1 文字色（按对比度单独校准，不等于灰阶档）

**灰阶档位是按视觉节奏排的，文字色是按对比度单独校准的，两者不再一一对应。** 具体说：`--text-muted` 不再等于 `gray-600`，`--text-faint` 不再等于 `gray-500`，**`gray-500` / `gray-600` 已经彻底不承担文字色**，不要再用它们写正文、注释、分类名、时间、来源。

| 文字 token | 值 | 对白底 | 对 `--surface-alt` `#F5F5F5` | 对 `--border-soft` `#EEEEEE` |
|---|---|---|---|---|
| `--text`（正文） | `#2E2E2E` | 13.58:1 | 12.46:1 | 11.70:1 |
| `--text-muted`（次要文字） | `#575B63` | 6.81:1 | 6.25:1 | 5.87:1 |
| `--text-faint`（辅助文字） | `#6B7078` | 4.98:1 | 4.57:1 | 4.30:1 |

口径：**对白底 / 对浅灰底**（`#F5F5F5`、`#EEEEEE` 是文字实际会压上去的两层灰底）。

- 前两档在三层底上都过 4.5:1，随便放。
- 辅助文字**只差最后一格**：压在 `#EEEEEE`（`--border-soft`）上只有 4.30:1，不达标。需要压在 `#EEEEEE` 上时改用 `--text-muted`。**注意是"压在 #EEEEEE 上"这一种放法不达标**，辅助文字压白底（4.98:1）和压 `#F5F5F5`（4.57:1）都是过的——判断时先看它底下那一层到底是什么，别看错层。
- 米白面板（面板渐变 `#FEFDFA → #FBF8F1`）上：正文 12.80–13.35:1、次要 6.42–6.70:1、辅助 4.70–4.90:1，三档都过。

> **复核记录（2026-12-01）**：上表三档取值与 `--text` / `--text-muted` / `--text-faint` 的落地值一致（`#2E2E2E` / `#575B63` / `#6B7078`），十格数字按 WCAG 相对亮度公式（`(L1+0.05)/(L2+0.05)`，色值先做 sRGB 线性化）重算过，与表内逐格相符。改这三档的取值必须同时改 `workbench/static/tokens.md` 的同一张表。

> 改前实测（**已废弃，别照抄**）：`gray-600` `#717784` 白底 4.49:1——恰好卡在 4.5 门槛之下，压 `#EEEEEE` 只有 3.87:1；`gray-500` `#9A9EA6` 白底 2.69:1。后者一直被用来显示分类名、时间、来源这类真实信息，是实打实的不达标，不是理论问题。

### 2.2 底色分层（卡片之外那层不再是灰）

| 层 | 取值 | 说明 |
|---|---|---|
| 卡片 | `#FFFFFF` | 纯白，靠 1px 描边 + 轻投影浮起 |
| 面板 | `--panel-bg` = `linear-gradient(180deg, #FEFDFA, #FBF8F1)` | 极淡米白；两列面板共用（见 2.2.1） |
| 主栏工具条 | `--toolbar-bg` = `linear-gradient(180deg, #FFFFFF, #FDFBF6)` | 比面板再亮一档，只用在 `.main-toolbar`（见 2.2.1） |
| 桌面（页面底） | `--canvas-bg` = `linear-gradient(168deg, #F7F4ED, #F1EDE3)` + 左上柔光 | 极淡米色 |
| 输入框 | `--surface-input` = `#F6F6F3` | 聚焦转白 |
| 抽屉 / 弹窗遮罩 | `--overlay-scrim` = `rgba(28, 28, 28, 0.3)` | 压在内容之上的压暗层（见 2.2.1） |

> **不要**用"灰阶差"做层次。历史教训：面板曾用暖灰渐变（末尾 `#F5F3EC`），在大片空白处看着像脏灰，被连续否掉两轮。层次一律用米度差 + 描边 + 轻投影。

### 2.2.1 表面微渐层与遮罩：三个收进变量层的取值（2026-12-01 补记）

上一轮把样式表里最后几处写死的表面底色与遮罩收进了变量层，新增三个变量。它们都是"一处决定、全站沿用"的取值，所以进 token 层，不留在组件里：

| token | 取值 | 管什么 · 用在哪 |
|---|---|---|
| `--panel-bg` | `linear-gradient(180deg, #FEFDFA 0%, #FBF8F1 100%)` | 面板底色的微渐层。用在 `.panel`——左栏面板（`section.col-left.panel`）与主栏面板（`section.col-main.panel`）**两列共用同一个底** |
| `--toolbar-bg` | `linear-gradient(180deg, #FFFFFF 0%, #FDFBF6 100%)` | 主栏工具条底色的微渐层。只用在 `.main-toolbar`，即主栏面板顶部那条工具条（它同时挂 `.panel-header`，但本条写在后面，压住了那里的 `--surface`），比面板底再亮一档，跟下面的卡片区拉开距离 |
| `--overlay-scrim` | `rgba(28, 28, 28, 0.3)` | 抽屉与弹窗背后压暗的那层半透明遮罩。用在 `.drawer-backdrop`，`index.html` 里共六处：事务详情、简报、AI 助手、分类、导入、来源详情 |

**`--panel-bg` 与 `--toolbar-bg` 是两条不同的渐变，不是同一个值的两种写法，不可互换**：

- 面板底从米白 `#FEFDFA` 起步、落到 `#FBF8F1`（偏暖、偏米）；工具条底从纯白 `#FFFFFF` 起步、落到 `#FDFBF6`（更白、更冷）。
- 两端取值都不同，换过来用会直接改掉这两处的明度关系：工具条会沉进面板、面板会发白。要调其中一处就改它自己那个变量，别去动另一个。
- 之所以不合成一个变量：它们服务的是两种表面（一大块面板底、一条工具条底），本来就不该同色；合成一个就会出现"改了面板、工具条跟着变"的连锁。同理，也不要把 `--canvas-bg`（桌面层）跟这两个混起来——那是更外一层。

**为什么这三个是变量而不是随手写死**：面板底与工具条底决定了整屏的"米度"，是本节这张表里的一等决策，写死在组件里迟早走散（面板改了、工具条没跟上这种）。遮罩则压在所有内容之上，浓淡全站只能有一个答案，散着写就没法统一调——现在改 `--overlay-scrim` 一处，六个抽屉一起变。

`--overlay-scrim` **已经是 token，不占**第 9.2 节受控例外的名额；放大画布那层盖满整屏的遮罩是另一回事（取值与用途都不同，见 9.2）。

### 2.3 品牌蓝（克制使用）

| token | 值 | 用在哪 |
|---|---|---|
| `--accent` | `#1F5EFF` | 链接、选中边框、进度、owner 标签 |
| `--accent-hover` | `#1A4FE0` | hover / 选中文字 |
| `--accent-soft` | `#EEF3FF` | 选中底、标签底 |
| `--accent-border` | `#C7D7FE` | 蓝色系卡片描边 |
| `--accent-ring` | `rgba(31,94,255,.16)` | 焦点环 / 选中光晕 |

**禁止**：整片蓝色背景、彩色渐变按钮、把蓝色当装饰画在标题上。

### 2.4 语义色（各带 soft / border 两档）

| 语义 | 主色 | soft | border | 场景 |
|---|---|---|---|---|
| danger | `#B42318` | `#FEF3F2` | `#FDA29B` | 逾期、卡点、删除 |
| warn | `#B54708` | `#FFFAEB` | `#FEDF89` | 待拍板、同步中 |
| ok | `#0F7B3E` | `#ECFDF3` | `#ABEFC6` | 完成、成功 |
| info | `#0B6BCB` | `#EFF8FF` | `#B2DDFF` | 进行中、即将到期 |
| violet | `#5B34C9` | `#F4F0FF` | — | 待核验 |

规则：**soft 打底 + 主色写字**是默认组合；需要更强辨识时再补 1px border。不要用主色做整条背景。

---

## 3. 文字

| token | 值 | 场景 |
|---|---|---|
| `--fs-20` | 20px / 600 | 抽屉标题 |
| `--fs-15` | 15px / 600 | 面板标题、卡片标题 |
| `--fs-14` | 14px / 400 | 正文基准（body） |
| `--fs-13` | 13px / 400–500 | 表单、卡片下一步、列表框 |
| `--fs-12` | 12px / 500 | 次要说明、标签页、徽章 |
| `--fs-11` | 11px / 500–600 | **元信息专用**：计数、分组标题、时间、来源（边界见下） |

- 字距：正文 `--track-label`(0.01em)；标题 `--track-tight`(-0.01em)；全大写小标题 `--track-wide`(0.04em)
- 行高：正文 1.5；标题 1.35–1.4
- 数字统一 `font-variant-numeric: tabular-nums`（时间、计数、ID）
- 字体栈只有一个：`-apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif`
- **对比度红线**：11–12px 的文字不得压在彩色底上（历史 bug：浅紫底 + 细字，直接读不清）。正文 ≥ 4.5:1，三档实测见 2.1.1

**11px 这一档的适用边界（2026-12-01 定）**：

| 允许 | 禁止 |
|---|---|
| 计数、分组标题、时间、来源、owner 这类**极简元信息** | 任何需要阅读的**正文**、**按钮文字**、**表单标签**、**表头** |

- **按钮和一切可点控件的文字最小 12px**，不许用 11px。
- 11px 是**有意为之**的选择：把"扫一眼的字"和"要读的字"拉开层次，不是遗漏、不是没来得及改。
- 因此外部工具（Lighthouse、设计审查插件）报的"字号偏小"，**对这一档按豁免处理**。要改之前先确认它是不是元信息；是元信息就不动。

**当前还没满足 12px 下限的地方（2026-12-01 核过样式表，如实记账，别当成规矩本身写错了）**：

| 位置 | 现状 | 说明 |
|---|---|---|
| `workbench/static/styles.css` `.tl-add-btn` | `font-size: 11px` | 左栏"加一条"按钮，是可点控件，按规矩应当是 `--fs-12` |
| `workbench/static/styles.css` `.node-owner` / `.node-status` | `font-size: 11px`，`cursor: pointer` | 画布节点头上的负责人 / 状态小徽章，点一下会切换取值，所以也算可点控件 |

这两处是**已知欠账**（不是豁免）：动它们之前先确认 `--fs-12` 会不会撑破左栏那一行、会不会让节点头换行，确认过再改。第 9 节把这两个徽章写成 `--fs-11`，指的是同一处，两节以本表为准。

### 3.1 标签写法（这条被用户点名要求过）

- **不要方括号**：`[背景]` `[目标]` `[卡点]` 已全部废弃
- 写法是"**主词 + 浅色说明**"：`背景<span class="label-hint">一句话说明来源</span>`
- 说明文字用 `--text-faint`、11px、常规字重
- 冗余说明（"改动会写回 Google" 这类）直接不要，用户明确要求删掉

---

## 4. 形状与节奏

| 类别 | 档位 |
|---|---|
| 圆角 | `--radius-xs` 6 / `--radius-sm` 8 / `--radius` 10 / `--radius-lg` 12 / `--radius-full` 999 |
| 间距 | `--space-1` 4 / `-2` 6 / `-3` 8 / `-4` 10 / `-5` 12 / `-6` 16 / `-7` 20 / `-8` 24 |
| 阴影 | `--shadow-xs` 容器 / `--shadow-sm` hover / `--shadow-md` 浮层 / `--shadow-ring` 焦点环 |
| 动效 | `--dur-1` 120ms（微交互）/ `--dur-2` 200ms（位移、展开）/ `--ease` = cubic-bezier(.2,.8,.3,1) |

分配：面板与卡片用 `lg`，控件与输入用 `sm`，徽章用 `xs`，药丸用 `full`。
**禁止**再出现 5px / 7px / 9px 这类随手值。

### 4.1 动效与"减少动态效果"（2026-12-01 修正一处失效样式）

位移动画（抽屉滑入、画布端口脉冲）在系统开了"减少动态效果"（`prefers-reduced-motion: reduce`）时必须关掉，`styles.css` 里靠一条 `@media` 覆盖。

**这次修掉的失效样式**：抽屉那条 `@media (prefers-reduced-motion: reduce) { .drawer-backdrop, .drawer-panel { animation: none; } }` 原先写在这两条自身的 `animation: wbFade …` / `animation: wbSlideIn …` **之前**。两者权重相同，同权重下后写者胜，于是后面那条动画把 `animation: none` 压掉了——这条规则因此**一直是死代码**：开了"减少动态效果"，抽屉照样从右侧滑入、遮罩照样淡入。现在这条 `@media` 已经挪到 `.drawer-panel` 的动画声明之后（`styles.css` 里带一句注释说明为什么要放这个位置）。

> **写这类覆盖规则的一条硬要求**：要"关掉"另一条同权重声明，**必须写在被覆盖的声明之后**，否则就是死代码——不报错、控制台不警告、看上去也像写了，只是不生效，排查起来很费时间（同第 13.1 节那条"引用了不存在的变量"属于同一类静默失效）。同文件里画布那条 `@media (prefers-reduced-motion: reduce) { .canvas-node.is-connecting .node-port { animation: none; } }` 就写在它的 `animation: port-pulse …` 之后，是正确写法，照它写。

---

## 5. 图标

实现在 `workbench/static/icons.js`（ES module，33 个手写 SVG）。

```js
import { WB_ICON, WB_CAT_ICON } from "/icons.js";
WB_ICON("calendar")            // 16px 默认
WB_ICON("check", "icon-sm")    // 14px
WB_CAT_ICON.academic           // 分类 → 图标名映射（"book"）
```

- 规格：24 网格 / stroke 1.6 / 圆头圆角 / `fill:none` / 颜色吃 `currentColor`
- 尺寸只有三档：16（默认）、14（`.icon-sm`）、18（`.icon-lg`）
- 静态标记（顶栏、面板标题、抽屉标签页）直接内联同样的 SVG，不绕 JS
- 规则：
  - **有文字的按钮不必再加图标**，加了就是噪音
  - **同一屏不重复用同一个图标**
  - 分类图标走 `WB_CAT_ICON`：党务 flag / 学业 book / 辅团 users / 求职 briefcase / 工作台 grid / 生活 heart / 全部 layers / 已完成 archive
- 核对全部图标：浏览器打开 `/_icon-sheet.html`

---

## 6. 组件清单

| 组件 | 关键取值 | 备注 |
|---|---|---|
| 顶栏 `.topbar` | 高 52px，`surface` 88% + blur(10px)，底部 `border-soft` | sticky；右侧按钮成组、有描边 |
| 面板 `.panel` | `radius-lg`，米白渐变，`border`，轻投影 | 内层不能再用灰底 |
| 面板头 `.panel-header` | padding 12/16，白底，底部 `border-soft` | 标题 15/600 + 面板图标 |
| 分类标签 `.tab-btn` | 药丸，12/500；active = `#2E2E2E` 底 + 白字 | 带分类图标 + 计数 |
| 卡片 `.card` | `radius-lg`，白底，padding 16，hover 上浮 1px + `shadow-sm` | 结构见 6.1 |
| 主按钮 `.btn-primary` | `#2E2E2E` 底 / 白字，`radius-sm`，13/500 | hover `#3D3D3D` |
| 次按钮 `.btn-subtle` | 白底 + `border`，hover 转 `surface-alt` | |
| 幽灵按钮 `.btn-ghost` | 透明底，`gray-700` 字 | 顶栏那三个改成了有描边版 |
| 危险按钮 `.btn-danger-ghost` | 透明底 + `danger` 字 + `danger-border` | 只用于删除类 |
| 输入 `input/select/textarea` | `radius-sm`，`surface-input` 底，13px；聚焦转白 + `shadow-ring` | |
| 状态药丸 `.pill` | 11/500，`radius-full`，soft 底 + 主色字 | 映射见 6.2 |
| 到期徽章 `.due-badge` | 11/600，`radius-xs`，tabular-nums，带 1px border | overdue 红 / soon 蓝 |
| 卡点条 `.card-blocker` | danger-soft + danger-border，12/500 | 前置 "▲" |
| 空状态 `.empty-state` | 虚线框，居中，13px `text-faint`，无实心底 | 不做插画 |
| Toast `.toast` | ok / warn / danger 实心底 + 白字 | 3 秒自消 |
| 折叠区 `.collapse-box` | `border` + `gray-25` 底，summary 12/500 | 计数用小胶囊 |

### 6.1 卡片结构（顺序固定）

```
标题 + 状态药丸
到期徽章 + 来源名        （仅绑定了日程/待办时出现）
下一步：owner 标签 + 步骤文本，可多行（最多 3 条，超出折叠为"另有 N 个起点"）
卡点条                   （仅有卡点时）
─────────────
分类（带图标）  |  操作：删除 / 完成 / 派单   （hover 才出现）
```

"下一步"不是取数组第一条，而是**按 action_graph 算真实起点**（没有其他未完成步骤指向它的那些），改连线后即时刷新。

### 6.2 状态映射

| 状态 key | 中文 | 颜色 |
|---|---|---|
| `in_progress` / `active` | 进行中 | info（蓝） |
| `needs_decision` | 待拍板 | warn（黄） |
| `needs_verification` | 待核验 | violet（紫） |
| `blocked` | 卡住 | danger（红） |
| `pending` | 待启动 | 灰 |
| `done` / `archived` | 已完成 | ok（绿） |

**永远不要把状态 key 直接显示成英文**（历史 bug：卡片右上角曾显示 "active"）。

---

## 7. 抽屉（事务详情）

- 宽度 `66.66vw`，下限 720px、上限 1160px；从右侧滑入 200ms（`prefers-reduced-motion` 自动关）
- 头部：卡号（`code-tag`，**双击复制**）+ 标题 20/600 + 绑定信息 chip
- 标签页：下划线式（active 用 2px 深色下边框，不用色块）
- 正文：`.drawer-grid` 两列分区，宽屏并排、窄于 1180px 回单列
- 分区 `.drawer-section`：`图标 + 标题`，卡片式描边，**右上角不放注释**
- 绑定信息条：`图标 + 类型 | 名称 + 到期徽章 + 位置 + 双向同步`，名称与位置各自截断，不要把一句话塞成一串
- Agent 模型与强度：每个 Agent 一条竖排长条（名称+将直发 → 模型 → 思考强度），字段带小标题，不做四列并排
- 底部操作栏 sticky：白底 + 上边框 + 轻投影，随时可保存
- 两个标签页共用同一套分区语法：`.drawer-grid` + `.drawer-section`，头部是「图标 + 标题」
- 智能派单页六块：本次派单范围（蓝描边提示限定）→ 执行 Agent → 派单通道 → 补充要求 → 提示词 → 派单历史
- 提示词框固定高度 220–360px（`field-sizing: fixed`），不要让它把整页撑开
- 其他抽屉（简报 / AI 助手）保持 720–740px，只继承外壳与动效

---

## 8. 左栏时间轴

- 条目 `.tl-item`：`radius-sm`，hover `surface-alt`
- **选中态** `.is-selected`：`accent` 描边 + `accent-soft` 底 + 3px 焦点环，标题转 `accent-hover` 加粗
- 点击先给选中反馈，再开面板；关闭 / Esc / 切条目都会清掉
- 可键盘操作：`Tab` 聚焦、`Enter` / `Space` 等同点击

---

## 9. 图与画布（步骤关系图）

**这块的配色已于 2026-12-01 并入 token**——原先那套独立的 slate/blue 调色板已废弃。下面是**目标规矩**（不是现状快照），改画布一律照它取值，全部走 `var(--…)`：

| 元素 | 取值（token） | 说明 |
|---|---|---|
| 节点底 / 描边（**Agent 负责**） | `--accent-soft` 底 + `--accent-border` 描边 | 主色浅染底 + 主色系描边 |
| 节点底 / 描边（**人负责**） | `--surface-alt` 底 + `--border` 描边 | 中性色系；**不允许用红色**，红色只留给卡点与危险态 |
| 选中 | `--accent` 描边 + `--shadow-ring` 焦点环 | 与全站选中语言同一套 |
| 连线 | `--text-muted`（次要文字色一档），2px | 不再用 slate `#64748B` |
| 画布底 | `--surface-alt` + `--border-soft` 点阵 | 次级表面色 + 边框色点阵 |
| 圆角 / 投影 | `--radius`（10px） / `--shadow-xs` | 禁止随手值 |
| 端口 | 12px 圆点，`--accent` 描边，hover 放大 1.15 | |

规则：
- **这块以后不许再扩散新的写死颜色。** 历史遗留的那套 slate/blue 已清理，不要以"画布特殊"为由再加 hex。
- 节点内文字 `--fs-13`，owner / status 徽章 `--fs-11`（这一档现在仍是 11px，见第 3 节的欠账表），间距 `--space-3`。
- 三档结构固定：节点头（owner + status）→ 正文 → 端口。
- 同一功能的按钮只留一个（工具栏那个），inspector 里不再重复。

> 历史取值（2026-12-01 之前的 slate/blue 一套，**已废弃，别再照抄**）：节点 `#EFF6FF` / `#93C5FD`，人节点 `#FEF2F2` / `#FCA5A5`，连线 `#64748B`，画布底 `#FAFCFF` + `#CBD5E1` 点阵，选中 `#1F5EFF`。

### 9.1 步骤的「负责 Agent」（2026-11-28 新增）

- 节点 owner 选 **Agent 负责** 后，inspector 出现「负责 Agent（可多选）」芯片组，列表来自 `/api/overview` 的 `agents`
- 数据结构：`node.agents: string[]`（最多 5 个，去重）；切回「人负责」时自动清空
- 节点方框内直接显示已选 Agent（`node-agents` 小标签），点选即时刷新
- 只允许可选清单内的 Agent：服务端 `_clean_agents()` 按 `config.ALLOWED_AGENTS` 过滤，大小写归一，未知名字直接丢弃
- 画布任何改动都会同时刷新：节点、卡片、派单范围条（`onChange` 里调 `renderDispatchScope()`）
- 卡片「下一步」在 Agent 标签后追加 `owner-agents` 小胶囊，显示前两个名字，超出显示 `+N`
- 派单范围条显示 `Agent[Codex、Muse] 负责`，一眼看清这一步交给谁
- **派单提示词会生成【步骤负责人约束（硬性）】**：逐条列出「步骤 → Agent」，并写明未列出的 Agent 不得代做、不得改写该步产物；跨 Agent 交接要写交接点
- 服务端归一化在 `action_graph.normalize_action_graph`，别在别处另造字段

### 9.2 受控例外：这两处写死颜色是**有意留的**（2026-12-01 登记）

画布模块并进 token 之后，`styles.css` 的画布段只剩下面两处写死的颜色值。**它们不是漏改，是登记在案的例外**——后来人看到别再"顺手清理"掉，也别拿它们当先例。

| 位置 | 写法 | 用途 | 为什么现在留着 |
|---|---|---|---|
| `workbench/static/styles.css` 的 `.node-blocker-tri` | `filter: drop-shadow(0 1px 2px #7f1d1d70)` | 节点右上角那个卡点三角的投影 | token 层的红色只有实色（`--danger` 及其 `-soft` / `-border`），没有"半透明危险色阴影"这一档。投影要的是同一颗红压低透明度的版本（`#7f1d1d70` ≈ `rgba(127,29,29,.44)`），套 `--danger` 会得到一个不透明阴影 |
| `workbench/static/styles.css` 的 `.canvas-fullscreen` | `box-shadow: 0 0 0 100vmax #0008` | 放大画布时盖住整屏的半透明黑遮罩 | token 层现在有 `--overlay-scrim`（抽屉背后那层，`rgba(28,28,28,.3)`），但跟这里要的不是一回事：抽屉遮罩要"压暗、还看得见后面"，放大画布要"盖住整屏、只剩画布"，浓度差了近一倍、色相也不同（`#0008` ≈ `rgba(0,0,0,.53)` 是纯黑），套 `--overlay-scrim` 会明显偏浅偏暖。所以这一处仍按例外留着，收敛方向见下面第 2 条 |

- 口径**只管颜色**：这两处之外的画布取值仍必须全部走 `var(--…)`，也不许以它们为理由再新增 hex。圆角、间距、字号照旧没有任何例外。
- **全表普查结论（2026-12-01）**：`styles.css` 根变量段之外，"**真正的着色决策**"式的写死颜色**就是上表这两处，没有第三处**。其余出现的 `rgba(...)` 全部落在 `box-shadow` / `filter: drop-shadow` 的透明度里（如 `rgba(28,28,28,.05)`、`rgba(255,255,255,.9)` 这类中性黑 / 中性白），它们是**阴影的强度参数**，不是选色——按第 0 节第 2 条不算例外（该走 token 的那几种阴影已经由 `--shadow-xs/sm/md` 覆盖）。所以"除了这两处还有若干处写死颜色"这类旧印象作废，别再照着它去找。
- 以后要收敛，方向是**加 token，不是就地换值**：token 层补一档危险色阴影（`--shadow-danger`，取 `rgba(127,29,29,.44)`）和一档整屏遮罩（`--scrim`，取 `rgba(0,0,0,.53)`；若届时确认整屏遮罩与抽屉那档 `--overlay-scrim` 可以同值，就直接复用 `--overlay-scrim`、不再单独建档），再把这两处换成 `var(--shadow-danger)` / `var(--scrim)`，这样遮罩浓淡与危险投影就能一处调全局。
- 真要加这两档，**必须同时改三处**：`styles.css` 的 `:root`、`workbench/static/tokens.md` 的形状与节奏一节、以及本表。改完跑一次第 13.1 节的对账。
- 数量以每次改样式表时统计的"`styles.css` 根变量段之外还剩几处写死颜色"为准。**如果统计出第三处，就是回归**，按第 0 节第 2 条修掉，不要往本表里加新行。

**数据图表**：目前没有。若新增（分析看板等），按此约定：
- 系列色只用 `--accent` / `--info` / `--ok` / `--violet` / `--warn`，最多 5 条
- 网格线 `--border-soft`，坐标轴文字 `--text-faint` 11px
- 允许单色渐变填充（如折线渐变），禁止彩虹色和多层阴影
- 数值标签 tabular-nums，单位不重复出现在每个点

---

## 10. 交互与反馈

| 场景 | 规范 |
|---|---|
| hover | 卡片上浮 1px + `shadow-sm`；按钮换底色；行内操作从 `opacity:0` 淡入 |
| 选中 | 蓝色描边 + 3px 光圈（`.is-selected` / `.highlighted` 同一套语言） |
| 键盘 | 全局 `:focus-visible` 统一焦点环；`Enter`/`Space` 触发；`Esc` 关闭浮层 |
| 禁用 | `opacity: .45`（画布按钮）/ `.55`（通用按钮），`cursor: not-allowed` |
| 异步 | 按钮进 busy 态并改文案（"保存中…"），不要只转圈不写字 |
| 复制 | 双击可复制的元素给 `cursor: copy`；剪贴板失败要兜底选中文本 + 提示 |
| 提示 | 成功 success、需注意 warn、失败 error；不写"操作成功"这种空话，要写具体对象 |

**交互入口唯一**：同一功能只留一个入口。历史教训：画布上同时有"对此派单"按钮和"选中即设范围"两套入口，被要求删掉一个。

---

## 11. 文案

- 中文全角标点；时间保持 `11-27 09:00` 的原格式
- 按钮用动词短语："新建事务""保存修改""删除卡片"，不用"确定/提交"
- 状态用中文，不暴露 key
- 说明性文字能删就删；保留了就必须提供信息（"Agent 直接在此目录内读写"有用，"改动会写回 Google"被认为是废话已删）
- 不用感叹号、不用 emoji、不用语气词

---

## 12. 反模式（都是这几轮真实踩过的）

1. 面板/卡片底色用灰阶做层次 → 大片空白像脏灰
2. 写裸 hex（`#fff`、`#1f5eff`）→ 一律走 token
3. 随手圆角 5/7/9px → 只有四档 + 胶囊
4. 主按钮高饱和蓝 → 炭黑
5. 彩色底 + 浅色细字 → 对比度不足
6. 分区右上角加说明注释 → 已明确要求删除
7. 标签带方括号 `[背景]` → 用"主词 + 浅色说明"
8. 同一功能两个入口 → 只留一个
9. 直接显示英文状态 key → 必须中文映射
10. 为了"好看"加装饰图标 / 图标重复 → 图标只承担辨识
11. 工具栏 `flex-wrap` 随手换行导致右侧空一条带 → 换行要有明确分区策略
12. **引用了从未定义过的变量**（`var(--muted)` / `var(--ink)` 这类，本仓库真出现过三处）→ 整条声明**静默失效**、颜色退回继承值。界面不报错、控制台不警告，只是悄悄变得不对，排查起来极费时间。改完样式表必须跑一次「引用与定义对账」（见第 13 节）

---

## 13. 新组件自检清单

- [ ] 颜色、圆角、间距、字号全部走 `var(--…)`，没有裸值
- [ ] 底色符合三层：卡片白 / 面板米白 / 桌面米色
- [ ] 文字三档：主 `--text`、次 `--text-muted`、辅 `--text-faint`，没有第四种灰
- [ ] 交互态齐全：hover / focus-visible / disabled / 选中
- [ ] 键盘可达（Tab 能到、Enter 能触发、Esc 能退）
- [ ] 空数据有 `.empty-state`，不是一片白
- [ ] 图标不重复、有文字的按钮不加图标
- [ ] 中文状态、无英文 key、无方括号标签
- [ ] 窄屏（≈1180px）下不塌：抽屉回单列、卡片不横向溢出
- [ ] 跑过「引用与定义对账」：**没有"引用了未定义变量、且没带兜底"的条目**；带兜底的条目已逐条确认过兜底是否还需要；没被引用的定义已记下（见 13.1）
- [ ] 跑过 `python3.12 workbench/tests/smoke_test.py`，末行 `SMOKE_TEST_ALL_PASSED`（两个终端都要 `WORKBENCH_MODE=test`，服务端另带 `WORKBENCH_TEST_ALLOW_LLM=1`，见第 14 节）

### 13.1 引用与定义对账（2026-12-01 新增的硬检查）

样式表里只要有一处 `var(--x)` 引用了从未定义过的 `--x`，整条声明就静默失效、颜色退回继承值——不报错、不警告，只是悄悄变错。所以**改完样式表必须跑一遍**对账。

**但不要一律当成违规**：把引用和定义求个差集就要求"必须为空"，按字面永远过不了，因为仓库里确实有合法写法会落在差集里。判定按三种情况分开：

| # | 情况 | 判定 | 要做什么 |
|---|---|---|---|
| 1 | 引用了不存在的变量、**且没带兜底**（`var(--x)`） | **违规，必须修** | 补上定义，或换成已存在的 token。**只有这一种会让声明静默失效**，也是唯一卡验收的判定 |
| 2 | 引用了不存在的变量、**但带了兜底**（`var(--x, #575b63)`） | **不违规** | 兜底顶着，渲染出来是兜底值，不会静默失效。但要在**同一次改动里**确认一句：这个兜底还需要吗？需要就留并写明理由，不需要就补上定义或换掉引用 |
| 3 | 定义了却从没被引用（有 `--x: …`，但没有任何 `var(--x)`） | **不算违规** | 清理时顺手指出来即可，不必当场删——它可能正是给下一件组件准备的 |

命令（一条，三类分别打印）：

```powershell
python3.12 -c "import io,re;css=''.join(io.open(p,encoding='utf-8').read() for p in ('workbench/static/styles.css','workbench/static/onboarding.css'));defs=set(re.findall(r'(--[A-Za-z0-9_-]+)\s*:',css));refs=[(m.group(1),m.group(2)==',') for m in re.finditer(r'var\(\s*(--[A-Za-z0-9_-]+)\s*(,|\))',css)];print('A. UNDEFINED_NO_FALLBACK:',sorted({n for n,f in refs if n not in defs and not f}));print('B. UNDEFINED_WITH_FALLBACK:',sorted({n for n,f in refs if n not in defs and f}));print('C. DEFINED_NOT_REFERENCED:',sorted(defs-{n for n,_ in refs}))"
```

实跑输出（2026-12-01，同一天在另一位执行者改 `styles.css` 前后各跑一次，两次都原样贴）：

```text
# 第一次（改到一半）
A. UNDEFINED_NO_FALLBACK: []
B. UNDEFINED_WITH_FALLBACK: ['--text-secondary']
C. DEFINED_NOT_REFERENCED: ['--gray-300']

# 第二次（把 --text-faint 从 var(--gray-500) 换成实测色值之后）
A. UNDEFINED_NO_FALLBACK: []
B. UNDEFINED_WITH_FALLBACK: ['--text-secondary']
C. DEFINED_NOT_REFERENCED: ['--gray-300', '--gray-500']
```

- **A 必须为空**——这是唯一的通过条件。B、C 只要求"看到了、处理过了"，不要求为空。
- 这两次实跑正好说明 C 为什么不能当违规：第二次比第一次多出 `--gray-500`，只是因为 `--text-faint` 不再引用它了，`--gray-500` 作为色阶的一档仍然留着备用。这种条目会随改动来去，报了不用慌，**也说明 C 的条目数不能拿来当门槛**。
- 本次 B 的 `--text-secondary` 全仓只有一处：`workbench/static/onboarding.css` 的 `color: var(--text-secondary, #575b63);`。`--text-secondary` 从来没有定义过，所以实际渲染出来的就是兜底值 `#575b63`，正好等于 `--text-muted` 的取值——不会静默失效，按第 2 类处理：**兜底仍然需要，先留着**；将来要收敛，把那个引用换成 `var(--text-muted)` 就行（值一样，只是去掉一个不存在的变量名），别再去定义一个新的 `--text-secondary`。
- B、C 里具体是哪个名字会随样式表变（A 也必须始终为空）。看的是三类各自的判定，不是记住这几个名字。

---

## 14. 文件地图

| 文件 | 作用 |
|---|---|
| `workbench/static/styles.css` | 唯一样式表，顶部是 token 层 |
| `workbench/static/tokens.md` | token 与组件的实现细节笔记（比本文更"工程"） |
| `workbench/static/icons.js` | 33 个内联 SVG 图标 + 分类映射 |
| `workbench/static/_icon-sheet.html` | 图标放大核对页（开发用） |
| `workbench/static/app.js` | 原生 ESM 主脚本（渲染、交互、API） |
| `workbench/static/action_canvas.js` | 步骤关系画布模块 |
| `workbench/static/index.html` | 单页结构 |

改完自测（**完整步骤、各项作用和期望输出见 [`DEVELOPMENT.md` 第 6 节](DEVELOPMENT.md#6-常用运维与验证命令powershell)**）：

```powershell
# 终端 1：起隔离测试实例（必须带那个开关，否则自测会在第 6 项挂掉）
$env:WORKBENCH_MODE = "test"; $env:WORKBENCH_PORT = "18791"; $env:WORKBENCH_TEST_ALLOW_LLM = "1"
python3.12 workbench/server.py          # 记下打印的端口

# 终端 2：同一个 worktree、同一个端口、同一个解释器
$env:WORKBENCH_MODE = "test"; $env:WORKBENCH_PORT = "18791"
python3.12 workbench/tests/smoke_test.py
```

看到最后一行 `SMOKE_TEST_ALL_PASSED` 再提交。

- 解释器写 `python3.12`（本机 `C:\Users\gzk16\.local\bin\python3.12.exe`）：本机默认的 `python` 是 3.9.13，两个解释器对这轮自测的实际差别见 DEVELOPMENT.md 第 6 节，不要想当然。
- 两个终端**都必须**设 `WORKBENCH_MODE=test`：测试脚本自己要按这个变量解析数据目录，不设的话它会去动正式的数据目录，第 7 项直接失败。
- `WORKBENCH_TEST_ALLOW_LLM=1` 是给测试实例开"允许本地生成派单提示词"的开关，不设的话第 6 项那个接口回 403。
- **不要**在任务分支用 `WORKBENCH_MODE=production`，也不要用 19065。
