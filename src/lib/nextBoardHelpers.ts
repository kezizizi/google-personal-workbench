import { closedCardStates, type Category, type Project } from "./model.ts";

export interface NextCategoryColorDef {
  id: "slate" | "teal" | "sky" | "indigo" | "plum" | "ochre" | "terracotta" | "olive";
  label: string;
  cssVar: string;
}

export const NEXT_CATEGORY_COLORS: readonly NextCategoryColorDef[] = [
  { id: "slate", label: "石板灰", cssVar: "--next-cat-slate" },
  { id: "teal", label: "松石青", cssVar: "--next-cat-teal" },
  { id: "sky", label: "晴空蓝", cssVar: "--next-cat-sky" },
  { id: "indigo", label: "靛青", cssVar: "--next-cat-indigo" },
  { id: "plum", label: "梅紫", cssVar: "--next-cat-plum" },
  { id: "ochre", label: "赭石黄", cssVar: "--next-cat-ochre" },
  { id: "terracotta", label: "陶土橙", cssVar: "--next-cat-terracotta" },
  { id: "olive", label: "橄榄绿", cssVar: "--next-cat-olive" },
];

const LEGACY_TO_NEXT_COLOR: Record<string, NextCategoryColorDef["id"]> = {
  sage: "teal",
  moss: "olive",
  mist: "sky",
  amber: "ochre",
  sand: "slate",
  clay: "terracotta",
  lavender: "indigo",
  rose: "plum",
};

const NEXT_COLOR_MAP = new Map<string, string>(
  NEXT_CATEGORY_COLORS.map((item) => [item.id, item.cssVar]),
);

export function resolveNextCategoryColorId(color?: string, fallbackIndex = 0): NextCategoryColorDef["id"] {
  if (color && NEXT_COLOR_MAP.has(color)) return color as NextCategoryColorDef["id"];
  if (color && LEGACY_TO_NEXT_COLOR[color]) return LEGACY_TO_NEXT_COLOR[color];
  return NEXT_CATEGORY_COLORS[Math.abs(fallbackIndex) % NEXT_CATEGORY_COLORS.length].id;
}

export function nextCategoryColorVar(color?: string, fallbackIndex = 0): string {
  const id = resolveNextCategoryColorId(color, fallbackIndex);
  return `var(${NEXT_COLOR_MAP.get(id)!})`;
}

export function nextGreeting(hour: number): string {
  if (hour < 5) return "夜深了。";
  if (hour < 12) return "早上好。";
  if (hour < 18) return "下午好。";
  return "晚上好。";
}

/**
 * 看板顶部摘要：数字与收件箱同源（overview.inbox_types，总和 = 侧栏徽标 = 收件箱「待处理」）。
 * 待核验指收件箱里待确认的核验进展，不是状态为「待核验」的行动卡。
 * 旧后端没有 inbox_types 时，退回只有 candidate_count 的总数。
 */
export function pendingSummaryData(
  inboxTypes: { type: string; label: string; count: number }[] | undefined,
  total = 0,
): {
  total: number;
  verificationCount: number;
  candidateCount: number;
  parts: string[];
} {
  const rows = (inboxTypes || []).filter((row) => row.count > 0);
  const countOf = (type: string) => rows.find((row) => row.type === type)?.count || 0;
  const order = ["verification", "candidate"];
  const sorted = [...rows].sort((a, b) => {
    const left = order.indexOf(a.type);
    const right = order.indexOf(b.type);
    return (left < 0 ? order.length : left) - (right < 0 ? order.length : right);
  });
  const sum = rows.reduce((acc, row) => acc + row.count, 0);
  const parts = sorted.map((row) => `${row.count} 条${row.label}`);
  const fallback = inboxTypes ? 0 : Math.max(0, total || 0);
  if (fallback > 0) parts.push(`${fallback} 条待处理`);
  return {
    total: inboxTypes ? sum : fallback,
    verificationCount: countOf("verification"),
    candidateCount: countOf("candidate"),
    parts,
  };
}

export function isClosedCard(card: Project): boolean {
  return closedCardStates.includes(card.status);
}

export function orderCards(cards: Project[], order: string[]): Project[] {
  const byId = new Map(cards.map((card) => [card.id, card]));
  const first = order.flatMap((id) => (byId.has(id) ? [byId.get(id)!] : []));
  const orderSet = new Set(order);
  return [...first, ...cards.filter((card) => !orderSet.has(card.id))];
}

export function filterAndGroupBoardCards(params: {
  projects: Project[];
  categories: Category[];
  pins: string[];
  ongoingOrdering: string[];
  category: string;
  status: string;
  query: string;
}): {
  activePins: Project[];
  ongoingList: Project[];
} {
  const { projects, categories, pins, ongoingOrdering, category, status, query } = params;
  const needle = query.trim().toLocaleLowerCase();
  const categoryIds = new Set(categories.map((item) => item.id));

  const filtered = projects.filter((card) => {
    const matchesCategory =
      category === "@done"
        ? isClosedCard(card)
        : !isClosedCard(card) &&
          (category === "@all" ||
            (category === "@none" ? !categoryIds.has(card.category) : card.category === category));
    if (!matchesCategory) return false;
    if (status && card.status !== status) return false;
    if (!needle) return true;
    const haystack = [
      card.name,
      card.goal,
      card.background,
      ...(card.completed || []),
      ...(card.owners || []),
      ...(card.next_actions || []),
    ]
      .filter(Boolean)
      .join(" ")
      .toLocaleLowerCase();
    return haystack.includes(needle);
  });

  if (category === "@done") {
    return { activePins: [], ongoingList: filtered };
  }

  const pinSet = new Set(pins);
  const activePins = orderCards(
    filtered.filter((card) => pinSet.has(card.id) && !isClosedCard(card)),
    pins,
  ).slice(0, 3);
  const activePinSet = new Set(activePins.map((card) => card.id));
  const remainder = filtered.filter((card) => !activePinSet.has(card.id));
  const ongoingList = orderCards(remainder, ongoingOrdering);
  return { activePins, ongoingList };
}
