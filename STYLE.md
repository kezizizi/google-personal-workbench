# STYLE.md · 个人工作台前端风格规范

设计体系基准：https://claude.ai/artifact/S4rUMtP3834wgbErhe9R4h

> 这份文档是**所有在本仓库改前端的 Agent 的共识基准**，描述当前 React 前端（`src/`）已经落地的取值与写法。写新组件前先查这里，照抄 token 与组件，不要另起一套。
>
> 权威实现：[`src/index.css`](src/index.css) 的 `:root`（唯一 token 层：颜色、圆角、投影、字号、层级、骨架尺寸）、[`tailwind.config.cjs`](tailwind.config.cjs)（token → 工具类映射，且**只暴露设计体系里的档位**）、[`src/components/ui/`](src/components/ui/)（基础控件，每个控件一个文件，统一从 `@/components/ui` 引用）。
>
> 设计方向是 **Notion**：暖纸画布、白色面板、发丝描边、一档蓝色。取值来自设计来源文件的提取，source 里没有而我们需要的档位在 `index.css` 中标注为「推导」。

---

## 0. 四条硬规矩

1. **只做构建型前端**：样式是 Tailwind 工具类 + `src/index.css` 的 CSS 变量；不新增 `.css` 文件、**不引网页字体**、**不做深色主题**、不加 npm 依赖。
2. **只用 token**：颜色、圆角、字号、投影、骨架尺寸一律走 CSS 变量或 `tailwind.config.cjs` 暴露的工具类。组件里不写裸 hex / rgba；写了不存在的档位（如 `text-3xl`、`rounded-2xl`、`bg-sage`）不会悄悄生成默认值，而是直接没有样式——这是有意的。
3. **先复用 `ui/` 控件**：按钮、输入、下拉、开关、勾选、对话框、抽屉、提示、Tabs、Toast 都在 `src/components/ui/`；不要为单个页面手搓第二套。
4. **少即是多**：能靠留白和字重解决的，不要加边框、加图标、加色块。蓝色只给动作与位置。

---

## 1. 风格定位

| 原则 | 具体表现 |
|---|---|
| 暖纸打底 | 页面与侧栏是 `canvas`（`#f6f5f4`），卡片、面板、输入框、浮层是纯白 `card` |
| 描边而不是阴影 | 静置面板只有 1px `hairline` 描边；投影只有两档（`shadow-raised` 卡片悬停、`shadow-overlay` 浮层） |
| 蓝色只给动作与位置 | `primary`（`#0075de`）只用于**主操作**（区域页头的「新建」、一个容器里的确认动作，如候选的「确认：建为日程」）、链接、移动端当前区域和焦点环；状态、筛选、图标按钮不用蓝色 |
| 状态用「软底 + 深字」 | 进行中/完成 = 绿，阻塞/出错 = 橙，待拍板/待核验 = 紫，其余中性灰 |
| 分类色只上图标与圆点 | 卡片不再整片染色，分类用 `category-ink` 给图标和小圆点着色 |

判断标准：**界面里最亮的那块应该是内容，不是装饰。**

---

## 2. 颜色

全部写成 RGB 分量（`--c-*: r g b`），工具类是 `rgb(var(--c-x) / <alpha-value>)`，所以 `bg-primary/10` 这类透明度写法有效。

### 2.1 表面与墨色

| 工具类 | token | 值 | 用途 |
|---|---|---|---|
| `bg-canvas` / `bg-background` | `--c-canvas` | `#f6f5f4` | 页面、侧栏、嵌入块底色 |
| `bg-card` / `bg-popover` / `bg-input` | `--c-surface` | `#ffffff` | 卡片、面板、输入框、浮层 |
| `bg-fill` | `--c-fill` | 推导 | 悬停行、选中导航行、中性徽章底 |
| `text-foreground` / `text-ink` | `--c-ink` | `#000000` | 标题与正文（`body` 以 95% 呈现） |
| `text-ink-secondary` | `--c-ink-secondary` | `#31302e` | 次要正文 |
| `text-ink-muted` / `text-muted-foreground` | `--c-ink-muted` | `#615d59` | 辅助说明、时间戳（白底 6.5:1） |
| `text-ink-faint` | `--c-ink-faint` | `#a39e98` | **只用于占位文字与禁用态，不承载信息** |
| `border-hairline` | `--c-hairline` | `#e6e6e6` | 面板描边、分隔线 |
| `border-strong` | `--c-input-border` | `#dddddd` | 输入框描边、悬停描边 |

墨色只有三档可读灰（`ink` / `ink-secondary` / `ink-muted`），不要自造第四种。

### 2.2 蓝色与语义色

| 工具类 | 值 | 用途 |
|---|---|---|
| `bg-primary` / `text-primary` / `hover:bg-primary-hover` / `bg-primary-soft` | `#0075de` / `#005bab` | 主操作、链接、焦点环（`ring`）、选中与拖放目标底色 |
| `text-success` / `bg-success-soft` / `bg-success-dot` | 加深绿 / 浅绿 / `#1aae39` | 进行中、已完成 |
| `text-danger` / `bg-danger-soft` / `bg-danger-dot` | 加深橙 / 浅橙 / `#dd5b00` | 阻塞、错误、删除 |
| `text-attention` / `bg-attention-soft` / `bg-attention-dot` | `#391c57` / 浅紫 / `#d6b6f6` | 待拍板、待核验、提示 |

规则：**soft 打底 + 深色写字**是默认组合；圆点用 `*-dot`。不要用主色做整条背景。

### 2.3 分类色

八个分类 id（`sage` `moss` `mist` `amber` `sand` `clay` `lavender` `rose`）存在用户数据里，**id 不改**，只改 `--cat-*-rgb` 指向的取值。它们只通过 `CategoryIcon`、`category-ink`、`categoryTintToken` 使用。`icons.ts` 里的这些字符串是分类 id，不是色名。

---

## 3. 形状、投影与动效

| 类别 | 工具类 | 值 | 用途 |
|---|---|---|---|
| 圆角 | `rounded-xs`（默认 `rounded`） | 4px | 输入框、勾选框、行内标签 |
| | `rounded-sm` | 5px | 菜单项、列表行、侧栏导航行 |
| | `rounded-md` | 8px | 按钮、小卡片、内嵌块 |
| | `rounded-lg` | 12px | 卡片、面板（`surface-panel` / `surface-card`） |
| | `rounded-xl` | 16px | 大容器、对话框 |
| | `rounded-full` | 9999px | 徽章、开关、圆形图标按钮 |
| 投影 | `shadow-raised` | Level 1 | 卡片悬停 |
| | `shadow-overlay` | Level 2 | 下拉、对话框、抽屉、Toast |
| 层级 | `z-overlay` / `z-popover` / `z-toast` / `z-drag`（`--z-*`，50/60/70/80） | | 导航与页头用 `z-30` / `z-40`，永远低于浮层 |

动效在 `src/index.css`：`animate-pop-in`(180ms) `animate-dialog-in`(200ms) `animate-sheet-in`(220ms) `animate-toast-in`(200ms) `animate-page-in`(200ms)，缓动统一 `cubic-bezier(0.22, 1, 0.36, 1)`；`prefers-reduced-motion` 下全部关闭。

---

## 4. 文字与间距

- **字体**：只用系统字体（`--font-ui`，含 PingFang SC / HarmonyOS Sans SC / MiSans / Microsoft YaHei UI / Noto Sans SC），等宽用 `--font-mono`。不加载网页字体（`Inter` 只是优先尝试本机已有的字体）。
- **字号阶梯**（`tailwind.config.cjs` 整体替换，只有这些档）：

| 工具类 | 大小 / 行高 | 用途 |
|---|---|---|
| `text-xs` | 12 / 1.4 | 徽章、辅助说明、窄屏导航标签 |
| `text-sm` | 14 / 1.5 | 控件与列表基准 |
| `text-base` | 15 / 1.6 | 正文（`body`） |
| `text-md` | 16 / 1.6 | 品牌名、强调正文 |
| `text-lg` | 20 / 1.4 | 对话框与抽屉标题 |
| `text-xl` | 22 / 1.3 | 页面一级标题（区域页头） |
| `text-2xl` | 26 / 1.25 | 卡片详情页标题（`page-title`） |

  区块标题 `section-title` 是 `text-md font-semibold`，比页面标题低一档。不要写 `text-[13px]` 这类一次性字号；真需要新档位，先加进 `:root`（`--text-*` / `--leading-*`）并更新本表。
- **间距**：8px 基准，直接用 Tailwind 默认刻度 `1/2/3/4/6/7/8`；不写 `p-[13px]`。
- 数字用 `tabular-nums`（计数、时间、ID）。
- **对比度**：软底一律配深色文字（`bg-danger-soft text-danger`），不用同色系浅字。

---

## 5. 信息架构：五个固定区域

地址是唯一的导航状态（哈希路由，见 [`src/lib/routes.ts`](src/lib/routes.ts)，由 `routes.test.mjs` 覆盖）：

| 区域 | 地址 | 内容 |
|---|---|---|
| 看板 | `#/` | 行动卡与分类筛选 |
| 日历 | `#/calendar` | 日/周/月视图、迷你月历、分类可见性、全天活动和待办（过多折叠为「N 项待处理任务」）、按小时排列的活动；时间格上拖动新建、拖动移动、拖下边缘改时长（15 分钟吸附） |
| 收件箱 | `#/inbox` | 待我处理的队列（按条目类型筛选；本期只有候选卡，每条一步确认为日程、行动卡或追加到某张卡，可批量确认与忽略）+ 智能导入 |
| 派单 | `#/dispatch[/卡片/会话]` | 派单工作台与助手实时看台（旧地址 `#/workspace/…` 保留为别名） |
| 设置 | `#/settings[/标签]` | 设置各标签页。「旧数据迁移」只处理旧版 JSON 迁移（v2.0 曾一次性导入 Google 数据，v2.1 起设置页不再含任何 Google 区块） |

- **卡片详情页**：`#/card/<id>[?dispatch]`，属于看板；页头只有「返回看板」，页面主体是卡片工作区，不是浮层。
- **导航**：宽屏是左侧栏（`w-sidebar`，品牌、五个区域、连接状态），窄屏变成底部标签栏（`h-tabbar`，五个图标 + 标签）。同一个 `<nav aria-label="工作台区域">`，只靠响应式类切换，不渲染两份。收件箱的待确认数量在区域名旁。
- **页头**：左侧区域标题（`h1`），右侧是本区域的操作（看板：搜索、状态、新建；日历：新建日程），最右是「每日简报」「AI 助手」两个图标按钮——它们在任何页面都能打开。
- **版心**：`max-w-page`（1200px）居中；单栏内容页用 `max-w-narrow`（880px）；两栏版式 `grid-cols-aside`、外壳 `grid-cols-shell`、派单 `grid-cols-desk`；内嵌滚动区 `max-h-scroll`，行动图 `max-h-canvas`，对话框 `max-h-dialog`——都映射到 `:root` 的骨架尺寸。
- **仍保留的一次性尺寸**（组件内部、只出现一两处，不是设计档位）：行动图画布最小高度 `min-h-[340px]`、卡片文本框 `min-h-[152px]`、字段最小宽 `min-w-[220px]`、微信规则网格列、聊天气泡 `max-w-[92%]`、Radix 弹层宽高变量。新增同类尺寸请先看能否复用上面的 token。
- **对话框只用于短确认与短表单**（新建事务、管理分类、编辑日程、首次设置向导）；侧边抽屉用于简报与助手；其余内容都是区域页面。覆盖层在 [`src/lib/overlays.ts`](src/lib/overlays.ts) 登记（`kind`、`wide`、`requires`），**页面不是覆盖层**，不要往里登记。
- 空状态、载入态用 `Notice`，不要留白屏。窄屏（约 390px）不横向溢出，两栏塌成单列。

---

## 6. 组件清单（`src/components/ui/`）

每个控件一个文件，`index.ts` 是唯一入口。

| 文件 | 组件 | 关键取值 |
|---|---|---|
| `button.tsx` | `Button` / `buttonVariants` | `rounded-md`；`primary`（蓝底白字，一屏一个）/`secondary`（白底描边）/`ghost`；`default`(min-h-9 text-sm) / `sm`(min-h-8 text-xs) / `icon`(size-8) |
| `input.tsx` `textarea.tsx` `select.tsx` | `Input` `Textarea` `Select` | 共用 `field-styles.ts`：白底、`border-strong`、`rounded`，聚焦转蓝描边 + 淡蓝光圈；`Select` 单选走 Radix 弹层 |
| `switch.tsx` `checkbox.tsx` | `Switch` `Checkbox` | 选中态 `data-[state=checked]:bg-primary` |
| `badge.tsx` | `Badge` | `rounded-full text-xs`；tone：`neutral` `info` `success` `attention` `danger` |
| `separator.tsx` `scroll-area.tsx` | `Separator` `ScrollArea` | `bg-hairline` |
| `dialog.tsx` | `Dialog` `Sheet` | 居中对话框 `rounded-xl`，`wide` 时更宽；Sheet 右侧滑入；Esc 关闭并归还焦点 |
| `tooltip.tsx` | `Tooltip` | 深底浅字，无延迟 |
| `tabs.tsx` | `Tabs` | 下划线式：当前项墨色字 + 墨色下划线 |
| `toast.tsx` | `ToastProvider` `useToast` | 三种 tone：success / info / error；3.2 秒自消 |
| `datetime.tsx` | `DatePicker` `TimePicker` | 弹层 `z-popover` |

页面级复用件在 [`src/components/shared.tsx`](src/components/shared.tsx)：`Status`（卡片状态徽章）、`Notice`、`Field`、`useAction`。`src/index.css` 的语义类：`surface-panel`、`surface-card`、`section-title`、`page-title`、`flow-graph`、`category-ink`。

---

## 7. 状态与文案

- 不把状态 key 直接显示成英文；中文映射在 [`src/lib/model.ts`](src/lib/model.ts)（`cardStates`、`sessionStates`、`stepStates`）。
- 状态徽章（`Status`）：`blocked` → danger，`needs_*` → attention，`in_progress`/`done` → success，其余 neutral。
- 文案：中文全角标点；按钮用动词短语（「新建」「保存」「删除」）；提示写具体对象；不用感叹号、emoji、语气词。
- 图标统一用 lucide-react：内联 `size-3.5`，常规 `size-4`；有文字的按钮不必再加图标；纯装饰图标加 `aria-hidden`。

---

## 8. 反模式

1. 颜色/圆角/投影/字号写裸值，或写设计体系里没有的档位。
2. 新增第二个 `.css` 文件、引网页字体、做深色主题。
3. 同一容器里出现第二个蓝色主按钮，或用蓝色表示状态、筛选。
4. 把页面做成对话框（设置、导入、候选卡都是区域页面）。
5. 同一功能两个入口 → 只留一个。
6. 为「更好看」叠多层阴影、加渐变装饰、给卡片整片染分类色。
7. 直接显示英文状态 key。
8. 在组件里裸写 `fetch` → 一律走 `src/lib/api.ts`。
9. 引用从未定义的 CSS 变量（`var(--x)` 无兜底）。

---

## 9. 新组件自检清单

- [ ] 颜色、圆角、字号、投影都来自 token 工具类，没有裸 hex 和 `[Npx]`（骨架尺寸除外，且走 `var(--…)`）。
- [ ] 复用了 `@/components/ui` 的控件；新控件一个文件并在 `ui/index.ts` 导出。
- [ ] 新内容属于五个区域之一；只有短确认/短表单才登记为覆盖层。
- [ ] `primary` 按钮只给区域主操作或容器内唯一的确认动作；筛选与图标按钮用 `ghost` / `secondary`。
- [ ] 交互态齐全：hover / focus-visible / disabled / active；异步按钮有 busy 文案。
- [ ] 键盘可达：Tab 能到、Enter/Space 能触发、Esc 关浮层。
- [ ] 窄屏（约 390px）不横向溢出。
- [ ] 跑过 `npm run typecheck`、`npm test`、`npm run build`，均通过。

```powershell
npm run typecheck
npm test
npm run build
```

浏览器验收与完整回归见 [DEVELOPMENT.md](DEVELOPMENT.md) 第 7 节。
