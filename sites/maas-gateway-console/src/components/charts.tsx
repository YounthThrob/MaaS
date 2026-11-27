import { cn } from "cn"
import type { billingStack, routeDistribution } from "@/data/mock"

/* ------------------------------------------------------------------ */
/* 迷你柱状图                                                          */
/* ------------------------------------------------------------------ */

export function SparkBars({ values }: { values: number[] }) {
  return (
    <div className="flex h-full items-end gap-1">
      {values.map((v, i) => (
        <i
          key={i}
          className={cn(
            "flex-1 rounded-t-[2px]",
            i >= values.length - 2 ? "bg-info" : "bg-[#d9e4ff]",
          )}
          style={{ height: `${v}%` }}
        />
      ))}
    </div>
  )
}

/* ------------------------------------------------------------------ */
/* 迷你折线图                                                          */
/* ------------------------------------------------------------------ */

export function SparkLine() {
  return (
    <svg
      viewBox="0 0 180 44"
      preserveAspectRatio="none"
      className="h-full w-full overflow-visible"
      aria-hidden
    >
      <path
        className="fill-none stroke-[#7b59c7]"
        strokeWidth={2}
        d="M2 36 C28 28,32 34,52 25 S82 10,100 20 S132 32,178 5"
      />
      <path
        className="fill-[#eee8ff]"
        d="M2 36 C28 28,32 34,52 25 S82 10,100 20 S132 32,178 5 L178 44 L2 44Z"
      />
    </svg>
  )
}

/* ------------------------------------------------------------------ */
/* 单值环形                                                           */
/* ------------------------------------------------------------------ */

export function SparkDonut({ percent }: { percent: number }) {
  return (
    <span
      className="relative block size-12 rounded-full"
      style={{
        background: `conic-gradient(#e2a93f ${percent}%, #f3f0e9 0)`,
      }}
    >
      <span className="absolute inset-[7px] rounded-full bg-card" />
    </span>
  )
}

/* ------------------------------------------------------------------ */
/* 多段环形                                                           */
/* ------------------------------------------------------------------ */

function buildConic(segments: { color: string; percent: number }[]) {
  let cursor = 0
  const stops = segments.map((s) => {
    const from = cursor
    cursor += s.percent
    return `${s.color} ${from}% ${cursor}%`
  })
  return `conic-gradient(${stops.join(", ")})`
}

export function RouteDonut({
  segments,
}: {
  segments: typeof routeDistribution
}) {
  return (
    <span
      className="relative block size-28 rounded-full"
      style={{ background: buildConic(segments) }}
    >
      <span className="absolute inset-4 rounded-full bg-card" />
    </span>
  )
}

/* ------------------------------------------------------------------ */
/* 请求趋势面积图                                                      */
/* ------------------------------------------------------------------ */

export function AreaTrend() {
  return (
    <div className="relative h-[222px] pt-2 pr-0 pb-5 pl-8">
      <div className="absolute top-2 bottom-6 left-0 flex flex-col justify-between font-mono text-[9px] text-muted-foreground">
        <span>12k</span>
        <span>9k</span>
        <span>6k</span>
        <span>3k</span>
        <span>0</span>
      </div>
      <svg
        viewBox="0 0 760 220"
        preserveAspectRatio="none"
        className="h-full w-full overflow-visible"
        role="img"
        aria-label="24 小时请求趋势图"
      >
        <defs>
          <linearGradient id="area-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="#5754d6" stopOpacity="0.28" />
            <stop offset="1" stopColor="#5754d6" stopOpacity="0.02" />
          </linearGradient>
        </defs>
        <g stroke="#eceef2" strokeWidth="1" strokeDasharray="3 4">
          <line x1="0" y1="10" x2="760" y2="10" />
          <line x1="0" y1="60" x2="760" y2="60" />
          <line x1="0" y1="110" x2="760" y2="110" />
          <line x1="0" y1="160" x2="760" y2="160" />
          <line x1="0" y1="210" x2="760" y2="210" />
        </g>
        <path
          fill="url(#area-fill)"
          d="M0 173 C40 168,60 180,95 158 S150 124,190 145 S252 127,285 113 S350 135,385 102 S445 78,480 91 S530 70,570 76 S625 48,665 65 S720 47,760 28 L760 220 L0 220Z"
        />
        <path
          fill="none"
          stroke="#5754d6"
          strokeWidth="2.5"
          d="M0 173 C40 168,60 180,95 158 S150 124,190 145 S252 127,285 113 S350 135,385 102 S445 78,480 91 S530 70,570 76 S625 48,665 65 S720 47,760 28"
        />
        <path
          fill="none"
          stroke="#dc6470"
          strokeWidth="1.5"
          d="M0 205 C95 204,120 198,190 202 S300 197,380 203 S480 194,550 201 S650 198,760 199"
        />
      </svg>
      <div className="absolute right-0 bottom-0 left-8 flex justify-between font-mono text-[9px] text-muted-foreground">
        <span>00:00</span>
        <span>04:00</span>
        <span>08:00</span>
        <span>12:00</span>
        <span>16:00</span>
        <span>20:00</span>
        <span>24:00</span>
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ */
/* 账单堆叠柱状图                                                      */
/* ------------------------------------------------------------------ */

export function StackedBars({ data }: { data: typeof billingStack }) {
  return (
    <div className="flex h-[240px] items-end justify-around border-b border-border px-6 pt-5">
      {data.map((d) => (
        <div
          key={d.day}
          className="relative flex h-full w-11 items-end justify-center gap-0.5"
        >
          <span
            className="w-3 rounded-t-[3px] bg-chart-1"
            style={{ height: `${d.a}%` }}
          />
          <i
            className="w-3 rounded-t-[3px] bg-chart-2 not-italic"
            style={{ height: `${d.b}%` }}
          />
          <b
            className="w-3 rounded-t-[3px] bg-chart-3"
            style={{ height: `${d.c}%` }}
          />
          <small className="absolute -bottom-5 font-mono text-[9px] text-muted-foreground">
            {d.day}
          </small>
        </div>
      ))}
    </div>
  )
}
