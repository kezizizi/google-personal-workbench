/** @type {import('tailwindcss').Config} */
// token → 工具类映射。这里不定义任何数值，全部指向 src/index.css 的 :root。
const rgb = token => `rgb(var(--c-${token}) / <alpha-value>)`;

module.exports = {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    // 颜色、圆角、投影、字号整体替换：只剩设计体系里的档位，写错档位不会悄悄生成默认值。
    colors: {
      transparent: "transparent", current: "currentColor", inherit: "inherit",
      background: rgb("canvas"), canvas: rgb("canvas"),
      card: rgb("surface"), popover: rgb("surface"), input: rgb("surface"),
      fill: rgb("fill"), muted: rgb("fill"), secondary: rgb("canvas"),
      foreground: rgb("ink"), ink: { DEFAULT: rgb("ink"), secondary: rgb("ink-secondary"), muted: rgb("ink-muted"), faint: rgb("ink-faint") },
      "muted-foreground": rgb("ink-muted"), "secondary-foreground": rgb("ink"),
      border: rgb("hairline"), hairline: rgb("hairline"), strong: rgb("input-border"),
      primary: { DEFAULT: rgb("primary"), hover: rgb("primary-active"), foreground: rgb("on-primary"), soft: rgb("primary-soft") },
      accent: { DEFAULT: rgb("primary-soft"), foreground: rgb("primary-active") },
      ring: rgb("primary"),
      success: { DEFAULT: rgb("success"), soft: rgb("success-soft"), dot: rgb("success-dot") },
      danger: { DEFAULT: rgb("danger"), soft: rgb("danger-soft"), dot: rgb("danger-dot") },
      attention: { DEFAULT: rgb("attention"), soft: rgb("attention-soft"), dot: rgb("attention-dot") },
      destructive: { DEFAULT: rgb("danger"), foreground: rgb("on-primary") },
      next: {
        canvas: "var(--next-bg-canvas)",
        surface: "var(--next-bg-surface)",
        soft: "var(--next-bg-surface-soft)",
        fill: "var(--next-bg-fill)",
        selected: "var(--next-bg-selected)",
        weekend: "var(--next-bg-weekend)",
        backdrop: "var(--next-bg-backdrop)",
        anchor: {
          DEFAULT: "var(--next-bg-anchor)",
          hover: "var(--next-bg-anchor-hover)",
          active: "var(--next-bg-anchor-active)",
          foreground: "var(--next-text-on-anchor)",
        },
        text: {
          primary: "var(--next-text-primary)",
          secondary: "var(--next-text-secondary)",
          muted: "var(--next-text-muted)",
          placeholder: "var(--next-text-placeholder)",
          disabled: "var(--next-text-disabled)",
          link: "var(--next-text-link)",
        },
        danger: {
          bg: "var(--next-danger-bg)",
          text: "var(--next-danger-text)",
          solid: "var(--next-danger-solid)",
        },
        border: {
          subtle: "var(--next-border-subtle)",
          control: "var(--next-border-control)",
          focus: "var(--next-border-focus)",
          bar: "var(--next-border-selected-bar)",
        },
        lilac: { soft: "var(--next-lilac-soft)", dot: "var(--next-lilac-dot)", text: "var(--next-lilac-text)" },
        cat: {
          slate: "var(--next-cat-slate)",
          teal: "var(--next-cat-teal)",
          sky: "var(--next-cat-sky)",
          indigo: "var(--next-cat-indigo)",
          plum: "var(--next-cat-plum)",
          ochre: "var(--next-cat-ochre)",
          terracotta: "var(--next-cat-terracotta)",
          olive: "var(--next-cat-olive)",
        },
      },
    },
    borderRadius: {
      none: "0", DEFAULT: "var(--radius-xs)", xs: "var(--radius-xs)", sm: "var(--radius-sm)", md: "var(--radius-md)",
      lg: "var(--radius-lg)", xl: "var(--radius-xl)", full: "var(--radius-full)",
      "next-sm": "var(--next-radius-sm)", "next-md": "var(--next-radius-md)",
      "next-lg": "var(--next-radius-lg)", "next-xl": "var(--next-radius-xl)", "next-pill": "var(--next-radius-pill)",
    },
    boxShadow: {
      none: "none", raised: "var(--shadow-raised)", overlay: "var(--shadow-overlay)",
      "next-card": "var(--next-shadow-card)", "next-raised": "var(--next-shadow-raised)", "next-overlay": "var(--next-shadow-overlay)",
    },
    // 字号阶梯（Notion）：xs eyebrow · sm caption · base body-sm · md body-md · lg title · xl heading-3 · 2xl heading-2
    fontSize: Object.fromEntries(["xs", "sm", "base", "md", "lg", "xl", "2xl"].map(step =>
      [step, [`var(--text-${step})`, { lineHeight: `var(--leading-${step})` }]])),
    fontFamily: {
      sans: ["var(--font-ui)"], mono: ["var(--font-mono)"],
      "next-display": ["var(--next-font-display)"], "next-sans": ["var(--next-font-sans)"],
    },
    extend: {
      zIndex: { overlay: "var(--z-overlay)", popover: "var(--z-popover)", toast: "var(--z-toast)", drag: "var(--z-drag)" },
      minHeight: { scroll: "var(--scroll-height)" },
      maxHeight: { scroll: "var(--scroll-height)", canvas: "var(--canvas-height)", dialog: "var(--dialog-height)" },
      maxWidth: { page: "var(--page-max)", narrow: "var(--page-narrow)" },
      width: { sidebar: "var(--sidebar-width)", "next-sidebar": "var(--next-sidebar-width)" },
      gridTemplateColumns: {
        desk: "var(--desk-list-width) minmax(0, 1fr)", aside: "minmax(0, 1fr) var(--aside-width)",
        calendar: "var(--calendar-side-width) minmax(0, 1fr)", shell: "var(--sidebar-width) minmax(0, 1fr)",
        "next-shell": "var(--next-sidebar-width) minmax(0, 1fr)",
      },
      spacing: { tabbar: "var(--tabbar-height)", "next-tabbar": "var(--next-tabbar-height)" },
    },
  },
};
