import { createElement } from "react";
import {
  BookOpen, Briefcase, Calendar, Clock, Code2, Compass, Flag, Flame, Folder, Globe,
  Heart, Layers, Leaf, Lightbulb, MessageSquare, PenTool, Star, StickyNote, Target, Trophy,
  type LucideIcon,
} from "lucide-react";

export interface CategoryIconDef {
  id: string;
  label: string;
  icon: LucideIcon;
}

export const CATEGORY_ICONS: CategoryIconDef[] = [
  { id: "briefcase", label: "工作", icon: Briefcase },
  { id: "book", label: "学习", icon: BookOpen },
  { id: "code", label: "开发", icon: Code2 },
  { id: "calendar", label: "日程", icon: Calendar },
  { id: "target", label: "目标", icon: Target },
  { id: "star", label: "重点", icon: Star },
  { id: "flame", label: "冲刺", icon: Flame },
  { id: "pen", label: "写作", icon: PenTool },
  { id: "folder", label: "资料", icon: Folder },
  { id: "globe", label: "外联", icon: Globe },
  { id: "heart", label: "生活", icon: Heart },
  { id: "clock", label: "规划", icon: Clock },
  { id: "bulb", label: "灵感", icon: Lightbulb },
  { id: "flag", label: "党务", icon: Flag },
  { id: "trophy", label: "成果", icon: Trophy },
  { id: "compass", label: "探索", icon: Compass },
  { id: "note", label: "备忘", icon: StickyNote },
  { id: "layers", label: "项目", icon: Layers },
  { id: "chat", label: "沟通", icon: MessageSquare },
  { id: "leaf", label: "日常", icon: Leaf },
];

const iconMap = new Map(CATEGORY_ICONS.map(item => [item.id, item.icon]));

const fallbackByCategory = (idOrName?: string): LucideIcon => {
  const key = (idOrName || "").toLowerCase();
  if (key.includes("study") || key.includes("学") || key.includes("研")) return BookOpen;
  if (key.includes("work") || key.includes("工") || key.includes("职")) return Briefcase;
  if (key.includes("life") || key.includes("生")) return Heart;
  if (key.includes("党") || key.includes("团")) return Flag;
  if (key.includes("台") || key.includes("code")) return Layers;
  return Leaf;
};

export const CATEGORY_COLORS = [
  { id: "sage", label: "鼠尾草", varName: "--cat-sage-rgb" },
  { id: "moss", label: "青苔绿", varName: "--cat-moss-rgb" },
  { id: "mist", label: "晨雾蓝", varName: "--cat-mist-rgb" },
  { id: "amber", label: "暖杏黄", varName: "--cat-amber-rgb" },
  { id: "sand", label: "暖沙米", varName: "--cat-sand-rgb" },
  { id: "clay", label: "陶土橙", varName: "--cat-clay-rgb" },
  { id: "lavender", label: "淡丁香", varName: "--cat-lavender-rgb" },
  { id: "rose", label: "浅蔷薇", varName: "--cat-rose-rgb" },
] as const;

const colorVarMap = new Map<string, string>(CATEGORY_COLORS.map(item => [item.id, item.varName]));

export function categoryTintToken(color?: string, fallbackIndex = 0): string {
  if (color && colorVarMap.has(color)) return `var(${colorVarMap.get(color)})`;
  const idx = Math.abs(fallbackIndex) % CATEGORY_COLORS.length;
  return `var(${CATEGORY_COLORS[idx].varName})`;
}

export function CategoryIcon({ icon, categoryId, className = "size-3.5 shrink-0" }: {
  icon?: string; categoryId?: string; className?: string;
}) {
  const Icon = (icon && iconMap.get(icon)) || fallbackByCategory(categoryId);
  return createElement(Icon, { className, "aria-hidden": true });
}
