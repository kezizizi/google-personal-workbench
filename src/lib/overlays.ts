type Definition = { title: string; kind: "sheet" | "dialog"; wide?: boolean; requires?: "overview" };

/** 浮层只剩两类：随手打开的侧边面板（简报、助手），以及短表单与确认对话框。其余内容都是固定区域里的页面。 */
const definitions = {
  brief: { title: "每日简报", kind: "sheet" },
  assistant: { title: "AI 助手", kind: "sheet" },
  create: { title: "新建事务", kind: "dialog", requires: "overview" },
  category: { title: "管理分类", kind: "dialog", requires: "overview" },
  schedule: { title: "编辑日程", kind: "dialog", requires: "overview" },
  setup: { title: "开始使用个人工作台", kind: "dialog", wide: true },
} satisfies Record<string, Definition>;

export type Overlay = keyof typeof definitions;

export function overlayDefinition(id: Overlay | undefined, available: Partial<Record<NonNullable<Definition["requires"]>, boolean>>) {
  const definition: Definition | undefined = id === undefined ? undefined : definitions[id];
  if (!definition || (definition.requires && !available[definition.requires])) return undefined;
  const { requires, ...presentation } = definition;
  return presentation;
}
