import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react"
import { Link } from "react-router-dom"
import {
  ArrowLeftRight,
  Coins,
  Gauge,
  Hash,
  MoreHorizontal,
  ShieldAlert,
  TrendingUp,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  ModelLogo,
  PageHeader,
  Panel,
  Pill,
  type Tone,
} from "@/components/presentational"
import {
  AreaTrend,
  RouteDonut,
  SparkBars,
  SparkDonut,
  SparkLine,
} from "@/components/charts"
import {
  api,
  ApiError,
  getAuthUsername,
  type BillingSummaryItem,
  type CostCenterResponse,
  type HealthStatus,
  type ModelResponse,
  type RequestTraceRecord,
  type StatsOverviewResponse,
} from "@/lib/api"
import { useUI } from "@/lib/ui-context"
import { cn } from "cn"

const statusTone: Record<HealthStatus, Tone> = {
  active: "success",
  degraded: "warning",
  disabled: "muted",
}

const statusLabel: Record<HealthStatus, string> = {
  active: "正常",
  degraded: "降级",
  disabled: "已停用",
}

const donutColors = ["#5754d6", "#64b692", "#e5a54b", "#8a72d4", "#dc6470"]
const rangeOptions = ["24 小时", "7 天", "30 天"] as const
type TrendRange = (typeof rangeOptions)[number]

function getGreeting(): string {
  const hour = new Date().getHours()
  if (hour < 12) return "早上好"
  if (hour < 18) return "下午好"
  return "晚上好"
}

function formatTodayDate(): string {
  const now = new Date()
  return `${now.getFullYear()}年${now.getMonth() + 1}月${now.getDate()}日`
}

function MetricShell({
  index,
  label,
  icon,
  iconClass,
  value,
  unit,
  sub,
  visual,
}: {
  index: number
  label: string
  icon: ReactNode
  iconClass: string
  value: string
  unit?: string
  sub: string
  visual?: ReactNode
}) {
  return (
    <article
      className="animate-rise-in relative h-36 overflow-hidden rounded-xl border border-border bg-card p-4 shadow-xs"
      style={{ animationDelay: `${index * 60}ms` }}
    >
      <div className="flex items-center justify-between text-[13px] text-muted-foreground">
        <span>{label}</span>
        <span className={cn("grid size-7 place-items-center rounded-lg font-bold", iconClass)}>
          {icon}
        </span>
      </div>
      <strong className="mt-2 block font-mono text-[26px] leading-tight tracking-tight">
        {value}
        {unit && <small className="ml-1 text-[13px] text-muted-foreground">{unit}</small>}
      </strong>
      <p className="mt-1 max-w-[65%] truncate text-[11px] text-muted-foreground">{sub}</p>
      {visual}
    </article>
  )
}

export function Overview() {
  const { toast, openModel, openTrace, dataVersion } = useUI()
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [stats, setStats] = useState<StatsOverviewResponse | null>(null)
  const [models, setModels] = useState<ModelResponse[]>([])
  const [billing, setBilling] = useState<BillingSummaryItem[]>([])
  const [costCenters, setCostCenters] = useState<CostCenterResponse[]>([])
  const [traces, setTraces] = useState<RequestTraceRecord[]>([])
  const [trendRange, setTrendRange] = useState<TrendRange>("24 小时")

  const loadAll = useCallback(
    async (showToast = false) => {
      setLoading(true)
      setError(null)
      try {
        const [s, m, b, cc, tr] = await Promise.all([
          api.getStatsOverview(),
          api.listModels(50),
          api.getBillingSummary("model"),
          api.listCostCenters(50),
          api.listTraces({ limit: 6 }),
        ])
        setStats(s)
        setModels(m.data)
        setBilling(b.data)
        setCostCenters(cc.data)
        setTraces(tr.data)
        if (showToast) {
          toast("数据已刷新", "全部实时控制面指标已同步")
        }
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "加载控制面总览失败")
      } finally {
        setLoading(false)
      }
    },
    [toast],
  )

  useEffect(() => {
    void loadAll(false)
  }, [loadAll, dataVersion])

  const totalCost = useMemo(
    () => billing.reduce((acc, item) => acc + Number(item.total_cost), 0),
    [billing],
  )

  const privateRatio = useMemo(() => {
    if (models.length === 0) return 68
    const priv = models.filter((m) => m.deployment_type === "private_gpu").length
    return Math.round((priv / models.length) * 100)
  }, [models])

  const warningCenter = useMemo(() => {
    for (const cc of costCenters) {
      if (cc.monthly_budget && Number(cc.monthly_budget) > 0) {
        const pct = (Number(cc.current_spend) / Number(cc.monthly_budget)) * 100
        if (pct >= 80) return { cc, pct: Math.round(pct) }
      }
    }
    return null
  }, [costCenters])

  const routeSegments = useMemo(() => {
    const totalReq = billing.reduce((acc, b) => acc + b.request_count, 0)
    if (totalReq === 0) return []
    return billing.slice(0, 5).map((b, idx) => ({
      label: b.group_key,
      percent: Math.max(1, Math.round((b.request_count / totalReq) * 100)),
      color: donutColors[idx % donutColors.length],
    }))
  }, [billing])

  const totalTokens = stats
    ? stats.total_prompt_tokens + stats.total_completion_tokens
    : 0

  const latencyTargetPct = useMemo(() => {
    const ms = stats?.avg_ttft_ms ?? stats?.avg_total_latency_ms ?? 420
    return Math.min(100, Math.max(12, Math.round((ms / 1000) * 100)))
  }, [stats])

  const sparkValues = useMemo(() => {
    if (traces.length >= 4) {
      const base = traces
        .slice(0, 7)
        .reverse()
        .map((t) => Math.min(95, Math.max(24, Math.round((t.prompt_tokens + t.completion_tokens) / 10))))
      while (base.length < 7) base.unshift(36)
      return base
    }
    return [32, 45, 38, 62, 54, 78, 88]
  }, [traces])

  return (
    <>
      <PageHeader
        eyebrow={`${formatTodayDate()} · 实时数据`}
        title={`${getGreeting()}，${getAuthUsername()}`}
        desc={
          stats
            ? `所有推理服务运行正常，已纳管 ${models.length} 个模型，累计处理 ${stats.total_requests.toLocaleString()} 次请求，网关平均附加开销 ${stats.avg_gateway_overhead_ms.toFixed(2)} ms。`
            : "实时连接 MaaS Gateway 控制面接口。"
        }
        actions={
          <>
            <Button
              variant="outline"
              onClick={() => void loadAll(true)}
              disabled={loading}
            >
              {loading ? "刷新中…" : "刷新数据"}
            </Button>
            <Button onClick={openModel}>注册模型</Button>
          </>
        }
      />

      {error && (
        <div className="mb-4 flex items-center justify-between rounded-lg border border-destructive/30 bg-destructive-bg px-4 py-3 text-xs text-destructive">
          <span>{error}</span>
          <Link to="/settings" className="font-semibold underline">
            前往系统设置检查连接
          </Link>
        </div>
      )}

      {warningCenter && (
        <div className="mb-5 flex items-center gap-3 rounded-[10px] border border-[#f2dcad] bg-[#fffbf2] p-3.5">
          <span className="grid size-7 shrink-0 place-items-center rounded-md bg-[#f6e4bd] text-sm font-extrabold text-[#9c691c]">
            !
          </span>
          <div>
            <strong className="text-[13px]">
              {warningCenter.cc.name} 预算已使用 {warningCenter.pct}%
            </strong>
            <p className="mt-0.5 text-xs text-[#8b7653]">
              当前消费 ¥{Number(warningCenter.cc.current_spend).toFixed(2)} / ¥
              {Number(warningCenter.cc.monthly_budget).toFixed(2)}，已触发软阈值提醒。
            </p>
          </div>
          <Link
            to="/billing"
            className="ml-auto shrink-0 text-xs font-bold text-[#80621f] hover:underline"
          >
            查看详情
          </Link>
        </div>
      )}

      {/* 4 指标卡片 + 右侧嵌入式微型可视化 */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricShell
          index={0}
          label="累计请求"
          icon={<TrendingUp className="size-4" />}
          iconClass="bg-info-bg text-info"
          value={(stats?.total_requests ?? 0).toLocaleString()}
          sub={`错误率 ${((stats?.error_rate ?? 0) * 100).toFixed(2)}% · Fallback ${((stats?.fallback_rate ?? 0) * 100).toFixed(2)}%`}
          visual={
            <div className="pointer-events-none absolute right-4 bottom-3.5 h-10 w-[86px]">
              <SparkBars values={sparkValues} />
            </div>
          }
        />
        <MetricShell
          index={1}
          label="Token 用量"
          icon={<Hash className="size-4" />}
          iconClass="bg-[#f2edff] text-[#7d57cc]"
          value={totalTokens.toLocaleString()}
          sub={`Prompt ${(stats?.total_prompt_tokens ?? 0).toLocaleString()} / Out ${(stats?.total_completion_tokens ?? 0).toLocaleString()}`}
          visual={
            <div className="pointer-events-none absolute right-4 bottom-3 h-10 w-[100px]">
              <SparkLine />
            </div>
          }
        />
        <MetricShell
          index={2}
          label="累计费用"
          icon={<Coins className="size-4" />}
          iconClass="bg-warning-bg text-warning"
          value={`¥${totalCost.toFixed(4)}`}
          sub={`涉及 ${billing.length} 个计费模型`}
          visual={
            <div className="pointer-events-none absolute right-3.5 bottom-3 flex items-center gap-2">
              <SparkDonut percent={privateRatio} />
              <small className="text-[9px] leading-tight text-muted-foreground">
                私有模型
                <br />
                <b className="font-mono text-[11px] text-foreground">{privateRatio}%</b>
              </small>
            </div>
          }
        />
        <MetricShell
          index={3}
          label="平均 TTFT"
          icon={<Gauge className="size-4" />}
          iconClass="bg-success-bg text-success"
          value={stats?.avg_ttft_ms != null ? stats.avg_ttft_ms.toFixed(0) : "—"}
          unit={stats?.avg_ttft_ms != null ? "ms" : undefined}
          sub={`网关开销 ${(stats?.avg_gateway_overhead_ms ?? 0).toFixed(2)} ms`}
          visual={
            <div className="mt-3 flex items-center gap-2">
              <div className="h-[5px] flex-1 overflow-hidden rounded-full bg-muted">
                <span
                  className="block h-full rounded-full bg-success transition-all"
                  style={{ width: `${latencyTargetPct}%` }}
                />
              </div>
              <span className="shrink-0 font-mono text-[9px] text-muted-foreground">
                目标 &lt; 1s
              </span>
            </div>
          }
        />
      </div>

      {/* 上层 2 列：请求趋势（1.55fr）+ 模型健康度（1fr） */}
      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-[1.55fr_1fr]">
        <Panel
          title="请求趋势"
          subtitle={`过去 ${trendRange} 请求量与错误率`}
          action={
            <div className="inline-flex rounded-lg bg-muted p-0.5">
              {rangeOptions.map((opt) => (
                <button
                  key={opt}
                  type="button"
                  onClick={() => {
                    setTrendRange(opt)
                    toast("时间范围已切换", `当前展示：过去 ${opt}`)
                  }}
                  className={cn(
                    "cursor-pointer rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors",
                    trendRange === opt
                      ? "bg-card font-semibold text-foreground shadow-xs"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {opt}
                </button>
              ))}
            </div>
          }
          bodyClassName="pt-2"
        >
          <AreaTrend />
          <div className="mt-3 flex items-center gap-5 text-[11px] text-muted-foreground">
            <span className="flex items-center gap-1.5">
              <i className="inline-block size-2 rounded-full bg-primary" />
              成功请求
            </span>
            <span className="flex items-center gap-1.5">
              <i className="inline-block size-2 rounded-full bg-[#dc6470]" />
              错误请求{" "}
              <b className="font-mono text-foreground">
                {((stats?.error_rate ?? 0) * 100).toFixed(2)}%
              </b>
            </span>
          </div>
        </Panel>

        <Panel
          title="模型健康度"
          subtitle="实时状态"
          action={
            <Link to="/models" className="text-[11px] font-bold text-primary hover:underline">
              全部模型
            </Link>
          }
          bodyClassName="pt-2"
        >
          {models.length === 0 ? (
            <p className="py-8 text-center text-xs text-muted-foreground">
              尚未注册模型，点击右上角「注册模型」添加 vLLM 或 DeepSeek 节点。
            </p>
          ) : (
            <div>
              {models.slice(0, 5).map((m) => (
                <Link
                  key={m.model_id}
                  to="/models"
                  className="flex items-center gap-2.5 border-t border-border py-3 first:border-t-0 transition-colors hover:bg-accent/30"
                >
                  <ModelLogo
                    tone={
                      m.provider === "deepseek"
                        ? "deep"
                        : m.provider === "openai"
                          ? "gpt"
                          : m.provider === "zhipu"
                            ? "glm"
                            : "qwen"
                    }
                    initial={m.model_id.slice(0, 1).toUpperCase()}
                    size="sm"
                  />
                  <div className="min-w-0 flex-1">
                    <strong className="block truncate text-xs">{m.model_id}</strong>
                    <small className="block text-[9px] text-muted-foreground">
                      {m.deployment_region} · {m.compliance_level}
                    </small>
                  </div>
                  <div className="text-right">
                    <b className="block font-mono text-[10px]">{m.baseline_ttft_ms} ms</b>
                    <small className="text-[8px] text-muted-foreground">TTFT</small>
                  </div>
                  <Pill tone={statusTone[m.health_status]}>
                    {statusLabel[m.health_status]}
                  </Pill>
                </Link>
              ))}
            </div>
          )}
        </Panel>
      </div>

      {/* 下层 2 列：路由分布（0.92fr）+ 实时事件（1.08fr） */}
      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-[0.92fr_1.08fr]">
        <Panel
          title="路由分布"
          subtitle="按实际选用模型统计"
          action={
            <Link
              to="/routing"
              aria-label="查看路由策略"
              className="grid size-7 place-items-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <MoreHorizontal className="size-4" />
            </Link>
          }
          bodyClassName="pt-2"
        >
          {routeSegments.length === 0 ? (
            <p className="py-10 text-center text-xs text-muted-foreground">
              暂无计费/路由请求记录，发起一次 /v1/chat/completions 后自动展示。
            </p>
          ) : (
            <div className="flex items-center justify-center gap-8 py-3">
              <div className="relative size-28">
                <RouteDonut segments={routeSegments} />
                <div className="absolute inset-0 grid place-content-center text-center">
                  <strong className="font-mono text-[17px]">
                    {stats?.total_requests ?? 0}
                  </strong>
                  <small className="text-[9px] text-muted-foreground">总请求</small>
                </div>
              </div>
              <div className="w-[210px]">
                {routeSegments.map((r) => (
                  <p key={r.label} className="flex items-center py-1.5 text-[10px]">
                    <i
                      className="mr-1.5 size-2 rounded-[2px]"
                      style={{ background: r.color }}
                    />
                    <span className="flex-1 truncate text-muted-foreground">{r.label}</span>
                    <b className="font-mono text-[10px]">{r.percent}%</b>
                  </p>
                ))}
              </div>
            </div>
          )}
        </Panel>

        <Panel
          title="实时事件"
          subtitle="安全、路由与请求追踪动态"
          action={
            <Link to="/traces" className="text-[11px] font-bold text-primary hover:underline">
              查看 Trace
            </Link>
          }
          bodyClassName="pt-2"
        >
          {traces.length === 0 ? (
            <p className="py-8 text-center text-xs text-muted-foreground">
              暂无请求追踪记录。
            </p>
          ) : (
            <div>
              {traces.slice(0, 5).map((t) => {
                const hasSafety = t.safety_events.length > 0
                const isFallback = t.fallback_used
                const Icon = hasSafety ? ShieldAlert : ArrowLeftRight
                return (
                  <button
                    key={t.trace_id}
                    type="button"
                    onClick={() => openTrace(t.trace_id)}
                    className="flex w-full cursor-pointer items-center gap-2.5 border-t border-border px-0 py-2.5 text-left transition-colors hover:bg-accent/30 first:border-t-0"
                  >
                    <span
                      className={cn(
                        "grid size-7 shrink-0 place-items-center rounded-md",
                        hasSafety || t.status_code >= 400
                          ? "bg-destructive-bg text-destructive"
                          : isFallback
                            ? "bg-warning-bg text-warning"
                            : "bg-info-bg text-info",
                      )}
                    >
                      <Icon className="size-3.5" />
                    </span>
                    <span className="min-w-0 flex-1">
                      <strong className="block truncate text-[11px]">
                        {t.requested_model} → {t.selected_model ?? "已拦截"}
                      </strong>
                      <small className="mt-0.5 block font-mono text-[9px] text-muted-foreground">
                        {t.trace_id.slice(0, 12)}… · {t.total_latency_ms.toFixed(1)} ms ·{" "}
                        {t.prompt_tokens + t.completion_tokens} tok
                      </small>
                    </span>
                    <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-[9px] text-muted-foreground">
                      {hasSafety ? "SAF" : isFallback ? "RTR-03" : `HTTP ${t.status_code}`}
                    </code>
                  </button>
                )
              })}
            </div>
          )}
        </Panel>
      </div>
    </>
  )
}
