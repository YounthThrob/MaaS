import { useCallback, useEffect, useState, type ReactNode } from "react"
import { RefreshCw } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { PageHeader, Pill } from "@/components/presentational"
import {
  api,
  ApiError,
  type RouteSLA,
  type RoutingPolicyConfig,
  type SLAWeights,
} from "@/lib/api"
import { useUI } from "@/lib/ui-context"
import { cn } from "cn"

const SLA_META: { key: RouteSLA; title: string; desc: string }[] = [
  { key: "balanced", title: "Balanced（均衡）", desc: "默认策略 · 综合平衡质量、延迟与成本" },
  { key: "low_cost", title: "Low Cost（低成本）", desc: "优先选用低单价或私有零边际成本模型" },
  { key: "low_latency", title: "Low Latency（低延迟）", desc: "优先选用 TTFT 最低的高速节点" },
  { key: "high_quality", title: "High Quality（高质量）", desc: "优先选用高 quality_tier 旗舰模型" },
]

export function Routing() {
  const { toast, dataVersion } = useUI()
  const [config, setConfig] = useState<RoutingPolicyConfig | null>(null)
  const [activeSla, setActiveSla] = useState<RouteSLA>("balanced")
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadPolicy = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await api.getRoutingPolicy()
      setConfig(res)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "加载路由策略失败")
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadPolicy()
  }, [loadPolicy, dataVersion])

  function updateWeight(field: keyof SLAWeights, rawValue: string) {
    if (!config) return
    const num = Math.max(0, Number(rawValue) || 0)
    setConfig({
      ...config,
      sla_weights: {
        ...config.sla_weights,
        [activeSla]: {
          ...config.sla_weights[activeSla],
          [field]: num,
        },
      },
    })
  }

  async function handleSave() {
    if (!config) return
    setSaving(true)
    try {
      const updated = await api.updateRoutingPolicy(config)
      setConfig(updated)
      toast("路由策略已热更新", "SLA 加权打分参数已立即生效")
    } catch (err) {
      toast("保存失败", err instanceof ApiError ? err.message : "请求失败", "error")
    } finally {
      setSaving(false)
    }
  }

  const currentWeights = config?.sla_weights[activeSla]
  const weightSum = currentWeights
    ? currentWeights.quality + currentWeights.latency + currentWeights.cost
    : 1

  return (
    <>
      <PageHeader
        eyebrow="MODEL ROUTER · RTR-01—04"
        title="路由策略"
        desc="在线调整各 SLA 档位的质量 / 延迟 / 成本加权打分权重，热更新生效。"
        actions={
          <div className="flex gap-2">
            <Button variant="outline" onClick={() => void loadPolicy()} disabled={loading}>
              <RefreshCw className={cn("mr-1.5 size-3.5", loading && "animate-spin")} />
              刷新
            </Button>
            <Button onClick={() => void handleSave()} disabled={saving || !config}>
              {saving ? "保存中…" : "保存策略"}
            </Button>
          </div>
        }
      />

      {error && (
        <div className="mb-4 rounded-lg border border-destructive/30 bg-destructive-bg px-4 py-3 text-xs text-destructive">
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[270px_1fr]">
        <div className="flex flex-col gap-2.5">
          {SLA_META.map((item) => (
            <button
              key={item.key}
              type="button"
              onClick={() => setActiveSla(item.key)}
              className={cn(
                "flex items-start gap-2.5 rounded-[10px] border border-border bg-card p-3.5 text-left transition-shadow",
                item.key === activeSla &&
                  "border-primary/40 shadow-[0_0_0_2px_rgba(87,84,214,0.08)]",
              )}
            >
              <span className="mt-1 size-1.5 shrink-0 rounded-full bg-success" />
              <span className="min-w-0 flex-1">
                <strong className="block text-xs">{item.title}</strong>
                <p className="mt-1 text-[10px] text-muted-foreground">{item.desc}</p>
              </span>
              {item.key === "balanced" && (
                <span className="rounded bg-accent px-1.5 py-0.5 text-[8px] font-semibold text-accent-foreground">
                  默认
                </span>
              )}
            </button>
          ))}
        </div>

        <div className="rounded-xl border border-border bg-card p-5 shadow-xs">
          <div className="flex items-center justify-between border-b border-border pb-4">
            <div>
              <h2 className="font-mono text-lg font-semibold">X-Maas-SLA: {activeSla}</h2>
              <p className="mt-0.5 text-[11px] text-muted-foreground">
                通过 PUT /admin/v1/policies/routing 热加载至 RouterService
              </p>
            </div>
            <Pill tone="success">实时生效</Pill>
          </div>

          {currentWeights ? (
            <div>
              <Step
                n="01"
                title="硬过滤（Hard Filter）"
                desc="状态 = active · Key 白名单校验 · 上下文窗口 >= 估算 Token · 所需能力（Tools / JSON Schema / Streaming）"
              />
              <Step
                n="02"
                title="合规边界（Compliance Gate）"
                desc="候选模型 compliance_level 必须 >= 请求 X-Maas-Compliance；Fallback 严禁降级合规等级"
              />
              <Step
                n="03"
                title="加权打分（SLA Weighted Scoring）"
                desc="修改下方非负权重后点击「保存策略」实时生效（自动按总和归一化）"
              >
                <div className="mt-3 space-y-3">
                  {(
                    [
                      { key: "quality", label: "质量 (quality)" },
                      { key: "latency", label: "延迟 (latency)" },
                      { key: "cost", label: "成本 (cost)" },
                    ] as const
                  ).map((w) => {
                    const val = currentWeights[w.key]
                    const pct = weightSum > 0 ? Math.round((val / weightSum) * 100) : 0
                    return (
                      <div key={w.key} className="flex items-center gap-3">
                        <span className="w-28 text-[11px] text-muted-foreground">{w.label}</span>
                        <Input
                          type="number"
                          step="0.05"
                          min="0"
                          max="10"
                          value={val}
                          onChange={(e) => updateWeight(w.key, e.target.value)}
                          className="h-8 w-24 font-mono text-xs"
                        />
                        <div className="h-[6px] flex-1 rounded-full bg-muted">
                          <div
                            className="h-full rounded-full bg-primary/75 transition-all"
                            style={{ width: `${pct}%` }}
                          />
                        </div>
                        <b className="w-10 text-right font-mono text-[11px]">{pct}%</b>
                      </div>
                    )
                  })}
                </div>
              </Step>
              <Step
                n="04"
                title="自动 Fallback"
                desc="首选模型出现 5xx / 429 / 连接超时时，按得分次序自动切换至同等合规等级候选模型（默认最多重试 2 次）"
                last
              />
            </div>
          ) : (
            <p className="py-10 text-center text-xs text-muted-foreground">
              {loading ? "正在加载路由策略…" : "无法获取策略配置"}
            </p>
          )}
        </div>
      </div>
    </>
  )
}

function Step({
  n,
  title,
  desc,
  children,
  last,
}: {
  n: string
  title: string
  desc: string
  children?: ReactNode
  last?: boolean
}) {
  return (
    <div className={cn("flex gap-3.5 py-4", !last && "border-b border-border")}>
      <span className="grid size-7 shrink-0 place-items-center rounded-md bg-accent font-mono text-[9px] font-extrabold text-accent-foreground">
        {n}
      </span>
      <div className="min-w-0 flex-1">
        <strong className="block text-xs">{title}</strong>
        <p className="mt-1 text-[10px] text-muted-foreground">{desc}</p>
        {children}
      </div>
    </div>
  )
}
