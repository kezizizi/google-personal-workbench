# STYLE.md · 个人工作台前端风格规范

> 这份文档是**所有在本仓库改前端的 Agent 的共识基准**。
> 它不是设计灵感，而是当前 `workbench/static/` 里已经落地的取值清单：写新组件前先查这里，照抄变量，不要重新发明。
> 最后更新：2026-11-28 ｜ 权威实现在 `workbench/static/styles.css` 与 `workbench/static/tokens.md`

---

## 0. 三条硬规矩

1. **零构建**：不加 npm 包、不引框架、不用 Web 字体、不跑打包。样式是手写 CSS + 内联 SVG，脚本是原生 ESM。
2. **只用 token**：颜色、圆角、间距、阴影、字号一律引用 `var(--…)`。样式表里除 `:root` 定义外不应出现裸 hex（画布模块是已知例外，见第 9 节）。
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
| `--gray-500` | `#9A9EA6` | `--text-faint`，辅助文字 |
| `--gray-600` | `#717784` | `--text-muted`，次要文字 |
| `--gray-700` | `#575B63` | 次级操作文字 |
| `--gray-800` | `#3D3D3D` | 主按钮 hover |
| `--gray-900` | `#2E2E2E` | `--text`，正文；主按钮底 |

### 2.2 底色分层（卡片之外那层不再是灰）

| 层 | 取值 | 说明 |
|---|---|---|
| 卡片 | `#FFFFFF` | 纯白，靠 1px 描边 + 轻投影浮起 |
| 面板 | `linear-gradient(180deg, #FEFDFA, #FBF8F1)` | 极淡米白 |
| 桌面（页面底） | `--canvas-bg` = `linear-gradient(168deg, #F7F4ED, #F1EDE3)` + 左上柔光 | 极淡米色 |
| 输入框 | `--surface-input` = `#F6F6F3` | 聚焦转白 |

> **不要**用"灰阶差"做层次。历史教训：面板曾用暖灰渐变（末尾 `#F5F3EC`），在大片空白处看着像脏灰，被连续否掉两轮。层次一律用米度差 + 描边 + 轻投影。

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
| `--fs-11` | 11px / 500–600 | 计数、分组标题、极简元信息 |

- 字距：正文 `--track-label`(0.01em)；标题 `--track-tight`(-0.01em)；全大写小标题 `--track-wide`(0.04em)
- 行高：正文 1.5；标题 1.35–1.4
- 数字统一 `font-variant-numeric: tabular-nums`（时间、计数、ID）
- 字体栈只有一个：`-apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif`
- **对比度红线**：11–12px 的文字不得压在彩色底上（历史 bug：浅紫底 + 细字，直接读不清）。正文 ≥ 4.5:1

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

现状：画布模块（`action_canvas.js` + `styles.css` 后段）由另一个 agent 维护，**颜色还是独立的一套 slate/blue 调色板，尚未并入 token**。改动时：

| 元素 | 当前取值 |
|---|---|
| 节点底（Agent） | `#EFF6FF` 底 / `#93C5FD` 边 |
| 节点底（人） | `#FEF2F2` 底 / `#FCA5A5` 边 |
| 节点圆角 / 投影 | 10px / `0 2px 7px rgba(15,23,42,.08)` |
| 选中 | `0 0 0 2.5px #1F5EFF` + 外发光 |
| 连线 | `#64748B` 2px；选中 `#1F5EFF` 3px；预览虚线 5-4 |
| 画布底 | `#FAFCFF` + 20px 点阵 `#CBD5E1` |
| 端口 | 12px 圆点，2px 蓝边，hover 放大 1.15 |

规则：
- **不要在这块再扩散新的 hex**。要改风格，先把颜色换成 `var(--…)`，再谈取值。
- 节点内文字 13px，owner / status 徽章 11px，间距 8px。
- 三档结构固定：节点头（owner + status）→ 正文 → 端口。
- 同一功能的按钮只留一个（工具栏那个），inspector 里不再重复。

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
- [ ] 跑过 `python workbench/tests/smoke_test.py`（`WORKBENCH_MODE=test`）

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

改完自测：

```powershell
$env:WORKBENCH_MODE='test'; python workbench/server.py        # 记下打印的端口
$env:WORKBENCH_PORT='<端口>'; python workbench/tests/smoke_test.py
```

看到 `SMOKE_TEST_ALL_PASSED` 再提交。**不要**在任务分支用 `WORKBENCH_MODE=production`。