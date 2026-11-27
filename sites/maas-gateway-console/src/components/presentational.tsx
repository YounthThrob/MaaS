import type { ReactNode } from "react"
import { cn } from "cn"
import type { Compliance, Health, ModelTone } from "@/data/mock"

/* ------------------------------------------------------------------ */
/* 排版：页眉与眉标                                                    */
/* ------------------------------------------------------------------ */

export function Eyebrow({
  children,
  className,
}: {
  children: ReactNode
  className?: string
}) {
  return (
    <p
      className={cn(
        "font-mono text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted-foreground/80",
        className,
      )}
    >
      {children}
    </p>
  )
}

export function PageHeader({
  eyebrow,
  title,
  desc,
  actions,
}: {
  eyebrow?: string
  title: string
  desc?: string
  actions?: ReactNode
}) {
  return (
    <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
      <div>
        {eyebrow && <Eyebrow>{eyebrow}</Eyebrow>}
        <h1 className="mt-1 text-[26px] font-semibold leading-tight tracking-tight text-foreground">
          {title}
        </h1>
        {desc && <p className="mt-1.5 text-sm text-muted-foreground">{desc}</p>}
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2.5">{actions}</div>}
    </div>
  )
}

/* ------------------------------------------------------------------ */
/* 面板                                                               */
/* ------------------------------------------------------------------ */

export function Panel({
  title,
  subtitle,
  action,
  className,
  bodyClassName,
  children,
}: {
  title?: string
  subtitle?: string
  action?: ReactNode
  className?: string
  bodyClassName?: string
  children: ReactNode
}) {
  return (
    <section
      className={cn(
        "rounded-xl border border-border bg-card shadow-xs",
        className,
      )}
    >
      {(title || action) && (
        <div className="flex items-start justify-between gap-4 px-5 pt-5">
          <div>
            {title && <h2 className="text-[15px] font-semibold">{title}</h2>}
            {subtitle && (
              <p className="mt-1 text-[11px] text-muted-foreground">{subtitle}</p>
            )}
          </div>
          {action}
        </div>
      )}
      <div className={cn("px-5 pb-5 pt-4", bodyClassName)}>{children}</div>
    </section>
  )
}

/* ------------------------------------------------------------------ */
/* 状态与标签                                                         */
/* ------------------------------------------------------------------ */

export type Tone = "success" | "warning" | "danger" | "muted" | "info" | "brand"

const toneClasses: Record<Tone, string> = {
  success: "bg-success-bg text-success",
  warning: "bg-warning-bg text-warning",
  danger: "bg-destructive-bg text-destructive",
  muted: "bg-muted text-muted-foreground",
  info: "bg-info-bg text-info",
  brand: "bg-accent text-accent-foreground",
}

const toneDotClasses: Record<Tone, string> = {
  success: "bg-success",
  warning: "bg-warning",
  danger: "bg-destructive",
  muted: "bg-muted-foreground",
  info: "bg-info",
  brand: "bg-primary",
}

export function Pill({
  tone,
  children,
  className,
}: {
  tone: Tone
  children: ReactNode
  className?: string
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold",
        toneClasses[tone],
        className,
      )}
    >
      <i className={cn("size-1.5 rounded-full", toneDotClasses[tone])} />
      {children}
    </span>
  )
}

const complianceClasses: Record<Compliance, string> = {
  L3: "bg-[#f1edff] text-[#674ac8]",
  L2: "bg-[#eaf5ff] text-[#3476b9]",
  L1: "bg-[#edf7f3] text-[#268368]",
}

export function ComplianceBadge({
  level,
  label,
}: {
  level: Compliance
  label: string
}) {
  return (
    <span
      className={cn(
        "inline-flex rounded-md px-1.5 py-1 font-mono text-[10px] font-bold",
        complianceClasses[level],
      )}
    >
      {level} {label}
    </span>
  )
}

export function TagList({ items }: { items: string[] }) {
  return (
    <div className="flex flex-wrap gap-1">
      {items.map((item) => (
        <span
          key={item}
          className="rounded border border-border bg-muted/60 px-1.5 py-0.5 text-[10px] text-secondary-foreground"
        >
          {item}
        </span>
      ))}
    </div>
  )
}

/* ------------------------------------------------------------------ */
/* 模型标识                                                           */
/* ------------------------------------------------------------------ */

const logoToneClasses: Record<ModelTone, string> = {
  qwen: "bg-[#eeeaff] text-[#674ac8]",
  deep: "bg-[#e9f3ff] text-[#3577c7]",
  glm: "bg-[#e8f8f2] text-[#198a67]",
  gpt: "bg-[#edf0f2] text-[#3f4d56]",
}

export function ModelLogo({
  tone,
  initial,
  size = "md",
}: {
  tone: ModelTone
  initial: string
  size?: "sm" | "md"
}) {
  return (
    <span
      className={cn(
        "grid shrink-0 place-items-center rounded-lg font-extrabold",
        size === "md" ? "size-8 text-[13px]" : "size-7 text-[11px]",
        logoToneClasses[tone],
      )}
    >
      {initial}
    </span>
  )
}

/* ------------------------------------------------------------------ */
/* 健康状态映射                                                       */
/* ------------------------------------------------------------------ */

export const healthTone: Record<Health, Tone> = {
  healthy: "success",
  degraded: "warning",
  revoked: "muted",
}

export const healthLabel: Record<Health, string> = {
  healthy: "正常",
  degraded: "降级",
  revoked: "已撤销",
}
