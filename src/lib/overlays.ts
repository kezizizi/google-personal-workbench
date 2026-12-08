type Definition = { title: string; kind: "sheet" | "dialog"; wide?: boolean; requires?: "overview" | "terminal" };

const definitions = {
  brief: { title: "每日简报", kind: "sheet" },
  assistant: { title: "AI 助手", kind: "sheet" },
  import: { title: "智能导入", kind: "sheet" },
  candidates: { title: "候选卡", kind: "dialog", wide: true },
  sync: { title: "手动 Google 同步", kind: "dialog" },
  settings: { title: "设置", kind: "dialog", wide: true },
  create: { title: "新建事务", kind: "dialog", requires: "overview" },
  category: { title: "管理分类", kind: "dialog", requires: "overview" },
  schedule: { title: "编辑日程", kind: "dialog", requires: "overview" },
  terminal: { title: "助手终端", kind: "dialog", wide: true, requires: "terminal" },
  setup: { title: "开始使用个人工作台", kind: "dialog", wide: true },
} satisfies Record<string, Definition>;

export type Overlay = keyof typeof definitions;

export function overlayDefinition(id: Overlay | undefined, available: Partial<Record<NonNullable<Definition["requires"]>, boolean>>) {
  const definition: Definition | undefined = id === undefined ? undefined : definitions[id];
  if (!definition || (definition.requires && !available[definition.requires])) return undefined;
  const { requires, ...presentation } = definition;
  return presentation;
}
