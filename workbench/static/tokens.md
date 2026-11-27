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
