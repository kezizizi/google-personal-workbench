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
    },
    borderRadius: {
      none: "0", DEFAULT: "var(--radius-xs)", xs: "var(--radius-xs)", sm: "var(--radius-sm)", md: "var(--radius-md)",
      lg: "var(--radius-lg)", xl: "var(--radius-xl)", full: "var(--radius-full)",
    },
    boxShadow: { none: "none", raised: "var(--shadow-raised)", overlay: "var(--shadow-overlay)" },
    // 字号阶梯（Notion）：xs eyebrow · sm caption · base body-sm · md body-md · lg title · xl heading-3 · 2xl heading-2
    fontSize: {
      xs: ["12px", { lineHeight: "1.4" }],
      sm: ["14px", { lineHeight: "1.5" }],
      base: ["15px", { lineHeight: "1.6" }],
      md: ["16px", { lineHeight: "1.6" }],
      lg: ["20px", { lineHeight: "1.4" }],
      xl: ["22px", { lineHeight: "1.3" }],
      "2xl": ["26px", { lineHeight: "1.25" }],
    },
    fontFamily: { sans: ["var(--font-ui)"], mono: ["var(--font-mono)"] },
    extend: {
      zIndex: { overlay: "50", popover: "60", toast: "70", drag: "80" },
      maxWidth: { page: "var(--page-max)", narrow: "var(--page-narrow)" },
      width: { sidebar: "var(--sidebar-width)" },
      spacing: { tabbar: "var(--tabbar-height)" },
    },
  },
};
