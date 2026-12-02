/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: Object.fromEntries(Object.entries({
        background:"background", foreground:"foreground", card:"card", popover:"popover",
        primary:"primary", "primary-foreground":"primary-foreground", "primary-hover":"accent-forest-hover",
        secondary:"secondary", muted:"muted", "muted-foreground":"muted-foreground",
        "accent-foreground":"accent-foreground", destructive:"destructive",
        "destructive-foreground":"destructive-foreground", border:"border", input:"input",
        slate:"text-slate", clay:"accent-clay-text", "clay-soft":"accent-clay-soft",
        amber:"accent-amber-text", "amber-soft":"accent-amber-soft", dock:"surface-dock",
      }).map(([name, token]) => [name, `var(--${token})`]).concat([
        ["accent", "rgb(var(--accent-sage-soft-rgb) / <alpha-value>)"],
        ["ring", "rgb(var(--accent-forest-rgb) / <alpha-value>)"],
      ])),
      borderRadius: Object.fromEntries(["panel","card","node","input","pill"].map(name => [name, `var(--radius-${name})`])),
      boxShadow: { paper:"var(--shadow-paper)", "paper-hover":"var(--shadow-paper-hover)", dock:"var(--shadow-dock)" },
      fontFamily: { sans:["var(--font-ui)"], mono:["var(--font-terminal)"] },
    },
  },
};
