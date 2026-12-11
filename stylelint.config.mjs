import stylelint from "stylelint";

const { createPlugin, utils } = stylelint;

const noNonPreMonospace = createPlugin("workbench/no-non-pre-monospace", (enabled) => {
  return (root, result) => {
    if (!enabled) return;
    root.walkDecls("font-family", (decl) => {
      if (!/\b(monospace|ui-monospace|consolas|courier)\b/i.test(decl.value)) return;
      const rule = decl.parent;
      const selector = rule && rule.type === "rule" ? rule.selector : "";
      if (/\bpre\b/i.test(selector) && !/\b(code|kbd|samp|body)\b/i.test(selector)) return;
      utils.report({
        message: "Monospace fonts are only allowed on <pre> log output blocks (DESIGN.md 3.1).",
        node: decl,
        result,
        ruleName: "workbench/no-non-pre-monospace",
      });
    });
  };
});

const noHardcodedHex = createPlugin("workbench/no-hardcoded-hex", (enabled) => {
  return (root, result) => {
    if (!enabled) return;
    root.walkDecls((decl) => {
      if (!/#[0-9a-f]{3,8}\b/i.test(decl.value)) return;
      const rule = decl.parent;
      const selector = rule && rule.type === "rule" ? rule.selector : "";
      const isTokenDef =
        decl.prop.startsWith("--") && (selector.includes(":root") || selector.includes(".ui-shell-next") || selector.includes("[data-theme="));
      if (isTokenDef) return;
      utils.report({
        message: `Hardcoded hex color "${decl.value}" bypasses design tokens (DESIGN.md 8).`,
        node: decl,
        result,
        ruleName: "workbench/no-hardcoded-hex",
      });
    });
  };
});

export default {
  plugins: [noNonPreMonospace, noHardcodedHex],
  rules: {
    "declaration-property-value-disallowed-list": {
      transition: ["/\\ball\\b/i"],
      "font-weight": ["500", "600"],
    },
    "workbench/no-non-pre-monospace": true,
    "workbench/no-hardcoded-hex": true,
  },
};
