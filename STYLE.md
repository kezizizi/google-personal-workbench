# STYLE.md · 个人工作台前端风格规范

> 这份文档是**所有在本仓库改前端的 Agent 的共识基准**：它描述的是当前 React 前端（`src/`）里已经落地的取值与写法。写新组件前先查这里，照抄 token 与组件，不要重新发明。
> 权威实现在 [`src/index.css`](src/index.css) 的 `:root`（唯一 token 层）与 [`tailwind.config.cjs`](tailwind.config.cjs)（token → 工具类映射）；基础控件在 [`src/components/ui/`](src/components/ui)。

---

## 0. 四条硬规矩

1. **只做构建型前端**：样式是 Tailwind 工具类 + `src/index.css` 的 CSS 变量；不新增 `.css` 文件、不引 Web 字体、不加 npm 依赖（见 AGENTS.md 与工单约定）。
2. **只用 token**：颜色、圆角、投影一律走 CSS 变量或 `tailwind.config.cjs` 里映射好的工具类；除 `src/index.css` 的 `:root` 段外，组件里不写裸 hex。token 没被映射成工具类时，用任意值写法 `bg-[var(--surface-stone)]`，而不是就地取色。
3. **先复用 `ui/` 控件**：按钮、输入、下拉、开关、勾选、对话框、抽屉、提示、Tabs、Toast 都已封装在 `src/components/ui/`；不要为单个页面手搓第二套。
4. **少即是多**：能靠留白和字重解决的，不要加边框、加图标、加色块。任何"看起来更丰富"的加法，先问一句它是否承担了信息。

---

## 1. 风格定位

**Soft Sage & Warm Paper**：鼠尾草晨雾的画布、暖沙的次级面、暖雪花石膏的纸面卡片，配一档低饱和森林绿强调色。落到四条：

| 原则 | 具体表现 |
|---|---|
| 纸面打底 | 主卡片是暖白 `--surface-paper`，浮层是纯白 `--surface-paper-elevated`，画布是鼠尾草→暖沙的渐变 |
| 描边极轻 | 分隔靠 `--border-hairline`（约 8% 深色），不靠粗线、不靠阴影堆叠 |
| 强调色克制 | 森林绿 `--accent-forest` **只**给主操作、激活态、焦点环、进行中徽章 |
| 主按钮用绿、不用高饱和 | 主按钮是 `--accent-forest` 实底 + 白字，悬停转 `--accent-forest-hover` |

一句话判断标准：**界面里最亮的那块应该是内容，不是装饰。**

---

## 2. 颜色 token

全部定义在 `src/index.css` 的 `:root`。组件请优先用 `tailwind.config.cjs` 映射出的工具类（见 2.6）。

### 2.1 画布与表面层级

| token | 值 | 用途 | 工具类 |
|---|---|---|---|
| `--bg-canvas-start` | `#eef2ee` | 页面渐变起点（鼠尾草晨雾） | — |
| `--bg-canvas-end` | `#f4f1ea` | 页面渐变终点、`--background`（暖沙丝绸） | `bg-background` |
| `--surface-paper` | `#fcfbf8` | 主卡片 / 面板（暖雪花石膏） | `bg-card` |
| `--surface-paper-elevated` | `#ffffff` | 浮层 / 弹窗 / 输入聚焦底 | `bg-popover` |
| `--surface-sand` | `#f4f1ea` | 次级内嵌区、Tabs 底、悬停底 | `bg-secondary` |
| `--surface-stone` | `#eceae3` | 输入框默认底 | `bg-muted` / `bg-input` |
| `--surface-dock` | `rgba(252,251,248,.88)` | 底部 Dock 毛玻璃底 | `bg-dock` |

`body` 的背景是 `linear-gradient(145deg, var(--bg-canvas-start), var(--bg-canvas-end) 55%) fixed`，写在 `@layer base` 里，不要在组件里重复设置页面底色。

### 2.2 品牌与强调色

| token | 值 | 用途 | 工具类 |
|---|---|---|---|
| `--accent-forest-rgb` | `62 107 88` | 森林绿分量，供 `rgb(... / <alpha>)` 使用 | `ring`、`accent`(浅底) |
| `--accent-forest` | `rgb(62 107 88)` | 主操作底、激活态描边、进度 | `bg-primary` / `text-primary` |
| `--accent-forest-hover` | `#315646` | 主按钮悬停 | `hover:bg-primary-hover` |
| `--accent-forest-fg` | `#ffffff` | 主按钮文字 | `text-primary-foreground` |
| `--accent-sage-soft` | `rgb(226 237 231)` | 选中底、柔和徽章底、进行中 | `bg-accent` |
| `--accent-sage-text` | `#2a4d3e` | 进行中徽章文字 | `text-accent-foreground` |

**禁止**：整片绿色背景、彩色渐变按钮、把绿色当装饰画在标题上。

### 2.3 语义色

| 语义 | token | 值 | 工具类 |
|---|---|---|---|
| 卡点 / 阻塞 / 危险 | `--accent-clay` / `--accent-clay-soft` / `--accent-clay-text` | `#c86d4b` / `#fbeee9` / `#96482c` | `text-destructive` / `bg-clay-soft` / `text-clay` |
| 待拍板 / 待核验 / 提示 | `--accent-amber-soft` / `--accent-amber-text` / `--accent-amber-dot` | `#f7f0dc` / `#7a5c1e` / `#d4a437` | `bg-amber-soft` / `text-amber` / `bg-amber` |

规则：**soft 打底 + 深色写字**是默认组合。不要用主色做整条背景。

### 2.4 文字层级

| token | 值 | 场景 | 工具类 |
|---|---|---|---|
| `--text-moss` | `#1f2a24` | 主标题 / 正文 | `text-foreground` |
| `--text-slate` | `#4c5750` | 次要信息 / 负责人 / 说明 | `text-slate` |
| `--text-muted` | `#6f7a73` | 辅助说明 / 时间戳 / 占位文案 | `text-muted-foreground` |

三档之外不要自造第四种灰。输入占位统一 `placeholder:text-muted-foreground`。

### 2.5 分类柔和梯度

分类卡片的浅色底来自一组 RGB 分量 token（`--cat-sage-rgb`、`--cat-moss-rgb`、`--cat-mist-rgb`、`--cat-amber-rgb`、`--cat-sand-rgb`、`--cat-clay-rgb`、`--cat-lavender-rgb`、`--cat-rose-rgb`）。可选分类色与默认值在 [`src/lib/icons.ts`](src/lib/icons.ts) 的 `CATEGORY_COLORS` / `categoryTintToken`，组件通过 `--card-tint-rgb` 注入后由 `.card-tint` / `.focus-spotlight` 使用。不要手工挑颜色。

### 2.6 Tailwind 映射（`tailwind.config.cjs`）

`tailwind.config.cjs` 只把上面这些变量映射成工具类，本身不再定义任何数值：

- 颜色：`background` `foreground` `card` `popover` `primary` `primary-foreground` `primary-hover` `secondary` `muted` `muted-foreground` `accent-foreground` `destructive` `destructive-foreground` `border` `input` `slate` `clay` `clay-soft` `amber` `amber-soft` `dock`；`accent` 与 `ring` 走带透明度分量的 `rgb(var(--…) / <alpha-value>)`。
- 圆角：`rounded-panel` `rounded-card` `rounded-node` `rounded-input` `rounded-pill`，取值见第 4 节。
- 投影：`shadow-paper` `shadow-paper-hover` `shadow-dock`。
- 字体：`font-sans` → `--font-ui`，`font-mono` → `--font-terminal`。

新增一个视觉取值时，先加进 `src/index.css` 的 `:root`，必要时再在 `tailwind.config.cjs` 映射；不要只在某个组件里写死。

---

## 3. 形状、投影与动效

| 类别 | token | 值 |
|---|---|---|
| 圆角 | `--radius-panel` | 24px（大面板 / 右侧栏模块） |
| | `--radius-card` | 20px（行动卡 / 日程卡片） |
| | `--radius-node` | 14px（Action Graph 节点 / 内嵌焦点条） |
| | `--radius-input` | 12px（输入框 / 次级按钮 / 下拉项） |
| | `--radius-pill` | 9999px（胶囊标签 / Dock / 主按钮） |
| 投影 | `--shadow-paper` | 卡片静置的轻投影 |
| | `--shadow-paper-hover` | 卡片悬停的抬升投影 |
| | `--shadow-dock` | 浮层 / 下拉内容 / Dock 的重投影 |

**禁止**再出现 5px / 7px / 9px 这类随手圆角，或自造第四档阴影。

动效由 `src/index.css` 定义：`animate-pop-in`(180ms)、`animate-dialog-in`(200ms)、`animate-sheet-in`(220ms)、`animate-toast-in`(200ms)，缓动统一 `cubic-bezier(0.22, 1, 0.36, 1)`。`@media (prefers-reduced-motion: reduce)` 会把动画与过渡压到 0.01ms，并关掉 `.tilt-card` 的 3D 变换。新增位移动画时**不要绕过这条媒体查询**。

---

## 4. 文字与排版

- 字体：`--font-ui`（`HarmonyOS Sans SC` / `MiSans` / `PingFang SC` / `Microsoft YaHei UI` / `Noto Sans SC` …），等宽终端用 `--font-terminal`（`JetBrains Mono` / `Cascadia Code` / `Consolas`）。
- 字号用 Tailwind 档位，不新建档：
  - `text-lg font-semibold tracking-tight`：弹窗/区块标题。
  - `text-sm`：正文与控件基准（按钮 `default`、输入、列表）。
  - `text-xs`：徽章、辅助说明、面板内联标签；按钮 `sm` 也是 `text-xs`。
  - `text-[11px]`：只用于极简元信息（底部 Dock 在窄屏下的标签、卡片工作区的步骤序号徽章、右栏分组的计数与来源行、日期时间选择器的辅助标签，见 `App.tsx` / `CardWorkspace.tsx` / `Inbox.tsx` / `ui/datetime.tsx`），不要用于正文或按钮。
- 数字用 `tabular-nums`（计数、时间、ID）。
- 标题可用 `tracking-tight`；正文按需 `tracking-[0.01em]`、`leading-[1.7]`（见 `Textarea`）。
- **对比度**：正文与说明文字不得压在彩色软底上用更浅的同色系字；软底一律配深色文字（如 `bg-clay-soft text-clay`、`bg-amber-soft text-amber`）。

---

## 5. 图标

图标统一用 [lucide-react](https://lucide.dev)（已在依赖里），不要手写 SVG、不要把图标当装饰。

- 分类图标走 [`src/lib/icons.ts`](src/lib/icons.ts) 的 `CategoryIcon`：按 `category.icon` 取 lucide 图标，缺失时按 `categoryId` / 名称回退，仍无匹配用 `Leaf`。
- 常规图标按 `size-3.5`（内联）、`size-4`（常规）取；按钮里图标与文字间距由 `Button` 的 `gap-2` 统一。
- 规则：**有文字的按钮不必再加图标**；**同一屏不重复用同一个图标**；纯装饰图标加 `aria-hidden`。

---

## 6. 组件清单（`src/components/ui/`）

| 组件 | 关键取值 | 备注 |
|---|---|---|
| `Button` | `rounded-pill`；`primary`/`secondary`/`ghost`；`default`(min-h-9 text-sm) / `sm`(min-h-8 text-xs) / `icon`(h-8 w-8) | 统一 `focus-visible:ring-2 ring-ring`、`active:scale-[0.98]`、`disabled:opacity-50` |
| `Input` | `h-9 rounded-input bg-input px-3 text-sm` | 聚焦 `ring-2 ring-ring` |
| `Textarea` | `rounded-input border bg-[--surface-paper-elevated] shadow-paper` | 悬停转 `--border-subtle`，聚焦转 `--border-focus` |
| `Select` | `h-9 rounded-input bg-input` | 单选用 Radix 弹层、多选/optgroup 回退原生 select；弹层 `rounded-input shadow-dock` |
| `Switch` / `Checkbox` | `rounded-pill` / `rounded` | 选中态 `data-[state=checked]:bg-primary` |
| `Badge` | `rounded-pill px-2.5 py-1 text-xs`；tone `neutral`/`sage`/`clay`/`amber` | 状态徽章见第 8 节 |
| `Separator` / `ScrollArea` | `bg-border` / `rounded-pill` 滚动条 | |
| `Dialog` / `Sheet` | 遮罩 `bg-[color-mix(...foreground 22%...,transparent)] backdrop-blur-[2px]`；对话框居中 `rounded-panel max-w-lg`，`wide` 时 `max-w-3xl`；Sheet 右侧 `max-w-xl animate-sheet-in` | 关闭按钮 `Button size="icon" variant="ghost"`；关闭后焦点归还触发元素 |
| `Tooltip` | 深底浅字 `rounded-input bg-foreground text-xs` | 无延迟（`delayDuration={0}`） |
| `Tabs` | 列表底 `rounded-input bg-secondary p-1`，触发项复用 `Button` | |
| `Toast` | `rounded-card bg-[--surface-dock] shadow-dock backdrop-blur-md` | 三种 tone：success/info/error；3.2 秒自消 |

页面级复用件在 [`src/components/shared.tsx`](src/components/shared.tsx)：`Status`（卡片状态徽章）、`Notice`（错误/提示条）、`Field`（带标签的表单行）、`useAction`（busy/operation/error 的异步动作封装，按钮文案要跟 busy 态一起改）。

`src/index.css` 里还有几个语义类，按用途直接用：`.paper-panel`（大面板）、`.paper-card`（卡片）、`.focus-spotlight`（聚焦卡放大光晕）、`.card-tint`（分类浅梯度）、`.tilt-card`（3D 倾斜 + 高光，配合 `data-tilting`）、`.flow-graph`（步骤图点阵底）。

---

## 7. 布局语言

- 顶栏 + `<main className="mx-auto max-w-[1440px] px-4 pb-28 pt-5 sm:px-7">`：主体两栏 `lg:grid-cols-[minmax(0,1fr)_430px] xl:grid-cols-[minmax(0,1fr)_480px]`，左栏行动卡、右栏日程待办与会话。
- 底部 Dock 是固定浮层：`fixed bottom-6 left-1/2 -translate-x-1/2 rounded-pill bg-dock shadow-dock backdrop-blur-md`；窄屏只留图标，宽屏图标 + 文字。
- 覆盖层不是页面：用 `Dialog` / `Sheet`，标题与结构由 [`src/lib/overlays.ts`](src/lib/overlays.ts) 的 `overlayDefinition` 声明（`kind`、`wide`、`requires`），新增覆盖层先登记再实现，不要在组件里散写。
- 空状态、载入态用 `Notice`，不要留白屏。
- 窄屏（约 390px）：卡片不横向溢出，Dock 左右各留安全边距，两栏塌成单列。

---

## 8. 状态与文案

- 永远不要把状态 key 直接显示成英文。中文映射在 [`src/lib/model.ts`](src/lib/model.ts)：
  - 卡片状态 `cardStates`（`pending` 待启动、`in_progress` 进行中、`needs_decision` 待拍板、`needs_verification` 待核验、`blocked` 阻塞、`done` 已完成、`archived` 已归档、`deprecated` 已停用）。
  - 会话状态 `sessionStates`、步骤状态 `stepStates` 同理。
- 状态徽章颜色（`Status`）：`blocked` → clay，`needs_*` → amber，`in_progress`/`done` → sage，其余 neutral。
- 文案：中文全角标点；按钮用动词短语（"新建""保存""删除"）；提示写具体对象，不写"操作成功"这种空话；不用感叹号、不用 emoji、不用语气词。

---

## 9. 反模式（都是真实踩过的）

1. 颜色/圆角/投影写裸值 → 一律走 token 或映射工具类。
2. 新增第二个 `.css` 文件或手写一套组件 → 样式进 `index.css` 的 token，控件用 `ui/`。
3. 有文字还加装饰图标 / 同屏重复同图标。
4. 直接显示英文状态 key。
5. 彩色软底配同色系浅字 → 对比度不足。
6. 同一功能两个入口 → 只留一个。
7. 为"更好看"给面板/卡片叠多层阴影或加渐变装饰。
8. 忘了 `prefers-reduced-motion`：新位移动画要确认被全局媒体查询覆盖。
9. 在组件里裸写 `fetch` → 一律走 `src/lib/api.ts`（它负责 CSRF 与错误）。
10. 引用从未定义过的 CSS 变量（`var(--x)` 无兜底）→ 整条声明静默失效，界面只是悄悄变错。

---

## 10. 新组件自检清单

- [ ] 颜色、圆角、投影全部来自 `src/index.css` 的 token 或 `tailwind.config.cjs` 映射，没有裸 hex。
- [ ] 复用了 `src/components/ui/` 的控件，没有手搓第二套按钮/弹窗/输入。
- [ ] 覆盖层已登记进 `src/lib/overlays.ts`。
- [ ] 状态显示中文，颜色符合第 8 节映射。
- [ ] 交互态齐全：hover / focus-visible / disabled / active；异步按钮有 busy 文案。
- [ ] 键盘可达：Tab 能到、Enter/Space 能触发、Esc 关浮层；对话框关闭后焦点归还触发元素。
- [ ] 空数据/载入有 `Notice`，不是白屏。
- [ ] 窄屏（约 390px）不横向溢出。
- [ ] 跑过 `npm run typecheck` 与 `npm run build`，两者均通过。

```powershell
npm run typecheck
npm run build
```

浏览器验收与完整回归见 [DEVELOPMENT.md](DEVELOPMENT.md) 第 7 节。
