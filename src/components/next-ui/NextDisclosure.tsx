import type { DetailsHTMLAttributes, HTMLAttributes, ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";

export interface NextDisclosureProps extends Omit<DetailsHTMLAttributes<HTMLDetailsElement>, "title"> {
  /** 折叠标题；折叠时必须保留当前生效配置摘要（DESIGN.md §5.8）。 */
  title: ReactNode;
  /** 标题后的计数，例如记录条数。 */
  count?: number;
  /** 计数单位，默认「条」。 */
  countUnit?: string;
  /** 标题行里的摘要小标签等附加内容。 */
  summary?: ReactNode;
  /** 透传到 <summary>（data-feature 有的挂在 summary 上）。 */
  summaryProps?: HTMLAttributes<HTMLElement>;
  /** 紧凑样式：用于时间线事件等嵌在内容里的小折叠。 */
  compact?: boolean;
  children: ReactNode;
}

/** 折叠区：原生 <details>，标题行带箭头，可显示计数与摘要。 */
export function NextDisclosure({ title, count, countUnit = "条", summary, summaryProps, compact, className, children, ...props }: NextDisclosureProps) {
  const { className: summaryClass, ...summaryRest } = summaryProps ?? {};
  return (
    <details className={cn("next-disclosure", compact && "is-compact", className)} {...props}>
      <summary className={cn("next-disclosure-summary", summaryClass)} {...summaryRest}>
        <span className="next-disclosure-title">
          <span>{title}</span>
          {count !== undefined && <span className="next-disclosure-count">（{count} {countUnit}）</span>}
          {summary}
        </span>
        <ChevronDown className="next-disclosure-chevron size-4" aria-hidden="true" />
      </summary>
      <div className="next-disclosure-body">{children}</div>
    </details>
  );
}
