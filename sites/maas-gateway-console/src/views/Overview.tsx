import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react"
import { Link } from "react-router-dom"
import {
  ArrowLeftRight,
  Coins,
  Gauge,
  Hash,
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
import { RouteDonut } from "@/components/charts"
import {
  api,
  ApiError,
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

function MetricShell({
  index,
  label,
  icon,
  iconClass,
  value,
  unit,
  sub,
}: {
  index: number
  label: string
  icon: ReactNode
  iconClass: string
  value: string
  unit?: string
  sub: string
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
      <p className="mt-1 text-[11px] text-muted-foreground">{sub}</p>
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

  const loadAll = useCallback(async (showToast = false) => {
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
  }, [toast])

  useEffect(() => {
    void loadAll(false)
  }, [loadAll, dataVersion])

  const totalCost = useMemo(
    () => billing.reduce((acc, item) => acc + Number(item.total_cost), 0),
    [billing],
  )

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

  return (
    <>
      <PageHeader
        eyebrow="MAAS GATEWAY · LIVE CONTROL PLANE"
        title="控制台总览"
        desc={
          stats
            ? `已纳管 ${models.length} 个模型，累计处理 ${stats.total_requests.toLocaleString()} 次请求，网关平均附加开销 ${stats.avg_gateway_overhead_ms.toFixed(2)} ms。`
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
              {Number(warningCenter.cc.monthly_budget).toFixed(2)}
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

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricShell
          index={0}
          label="累计请求"
          icon={<TrendingUp className="size-4" />}
          iconClass="bg-info-bg text-info"
          value={(stats?.total_requests ?? 0).toLocaleString()}
          sub={`错误率 ${((stats?.error_rate ?? 0) * 100).toFixed(2)}% · Fallback ${((stats?.fallback_rate ?? 0) * 100).toFixed(2)}%`}
        />
        <MetricShell
          index={1}
          label="Token 总用量"
          icon={<Hash className="size-4" />}
          iconClass="bg-[#f2edff] text-[#7d57cc]"
          value={totalTokens.toLocaleString()}
          sub={`Prompt ${(stats?.total_prompt_tokens ?? 0).toLocaleString()} / Completion ${(stats?.total_completion_tokens ?? 0).toLocaleString()}`}
        />
        <MetricShell
          index={2}
          label="累计费用"
          icon={<Coins className="size-4" />}
          iconClass="bg-warning-bg text-warning"
          value={`¥${totalCost.toFixed(4)}`}
          sub={`涉及 ${billing.length} 个计费模型`}
        />
        <MetricShell
          index={3}
          label="平均 TTFT / 网关开销"
          icon={<Gauge className="size-4" />}
          iconClass="bg-success-bg text-success"
          value={stats?.avg_ttft_ms != null ? stats.avg_ttft_ms.toFixed(1) : "—"}
          unit={stats?.avg_ttft_ms != null ? "ms" : undefined}
          sub={`网关开销 ${(stats?.avg_gateway_overhead_ms ?? 0).toFixed(2)} ms · 总延迟 ${(stats?.avg_total_latency_ms ?? 0).toFixed(1)} ms`}
        />
      </div>

      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-[1fr_1.1fr]">
        <Panel
          title="模型健康度"
          subtitle="来自 /admin/v1/models 实时快照"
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
              {models.slice(0, 6).map((m) => (
                <Link
                  key={m.model_id}
                  to="/models"
                  className="flex items-center gap-2.5 border-t border-border py-3 first:border-t-0 transition-colors hover:bg-accent/30"
                >
                  <ModelLogo
                    tone={m.provider === "deepseek" ? "deep" : "qwen"}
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
                    <small className="text-[8px] text-muted-foreground">基线 TTFT</small>
                  </div>
                  <Pill tone={statusTone[m.health_status]}>
                    {statusLabel[m.health_status]}
                  </Pill>
                </Link>
              ))}
            </div>
          )}
        </Panel>

        <Panel
          title="路由分布"
          subtitle="按实际选用模型请求占比"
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
      </div>

      <div className="mt-4">
        <Panel
          title="最近请求事件"
          subtitle="来自 /admin/v1/traces（点击查看全链路详情）"
          action={
            <Link to="/traces" className="text-[11px] font-bold text-primary hover:underline">
              查看全部 Trace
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
              {traces.map((t) => {
                const hasSafety = t.safety_events.length > 0
                const Icon = hasSafety ? ShieldAlert : ArrowLeftRight
                return (
                  <button
                    key={t.trace_id}
                    type="button"
                    onClick={() => openTrace(t.trace_id)}
                    className="flex w-full items-center gap-2.5 border-t border-border px-0 py-2.5 text-left transition-colors hover:bg-accent/30 first:border-t-0"
                  >
                    <span
                      className={cn(
                        "grid size-7 shrink-0 place-items-center rounded-md",
                        hasSafety || t.status_code >= 400
                          ? "bg-destructive-bg text-destructive"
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
                      HTTP {t.status_code}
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
