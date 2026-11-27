import { useCallback, useEffect, useMemo, useState } from "react"
import { RefreshCw, Search } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import {
  ComplianceBadge,
  ModelLogo,
  PageHeader,
  Pill,
  TagList,
  type Tone,
} from "@/components/presentational"
import {
  api,
  ApiError,
  type ComplianceLevel,
  type HealthStatus,
  type ModelResponse,
} from "@/lib/api"
import { useUI } from "@/lib/ui-context"
import { cn } from "cn"
import type { Compliance, ModelTone } from "@/data/mock"

function providerTone(provider: string): ModelTone {
  const p = provider.toLowerCase()
  if (p.includes("deepseek")) return "deep"
  if (p.includes("openai")) return "gpt"
  if (p.includes("glm") || p.includes("zhipu")) return "glm"
  return "qwen"
}

function mapCompliance(level: ComplianceLevel): { code: Compliance; label: string } {
  if (level === "L3_CONFIDENTIAL") return { code: "L3", label: "机密" }
  if (level === "L2_INTERNAL") return { code: "L2", label: "内部" }
  return { code: "L1", label: "公开" }
}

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

export function Models() {
  const { openModel, toast, dataVersion } = useUI()
  const [items, setItems] = useState<ModelResponse[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [tab, setTab] = useState<"all" | "private_gpu" | "public_api">("all")
  const [query, setQuery] = useState("")

  const loadModels = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await api.listModels(100)
      setItems(res.data)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "加载模型列表失败")
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadModels()
  }, [loadModels, dataVersion])

  const counts = useMemo(
    () => ({
      all: items.length,
      private_gpu: items.filter((m) => m.deployment_type === "private_gpu").length,
      public_api: items.filter((m) => m.deployment_type === "public_api").length,
    }),
    [items],
  )

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return items.filter((m) => {
      if (tab !== "all" && m.deployment_type !== tab) return false
      if (!q) return true
      return (
        m.model_id.toLowerCase().includes(q) ||
        m.upstream_model.toLowerCase().includes(q) ||
        m.provider.toLowerCase().includes(q) ||
        m.deployment_region.toLowerCase().includes(q)
      )
    })
  }, [items, tab, query])

  async function handleHealthcheck(modelId: string) {
    try {
      const res = await api.healthcheckModel(modelId)
      toast(
        "健康检查完成",
        res.healthy
          ? `${modelId} 正常（${res.latency_ms != null ? `${Math.round(res.latency_ms)} ms` : "OK"}）`
          : `${modelId} 异常：${res.error ?? res.health_status}`,
        res.healthy ? "success" : "error",
      )
      await loadModels()
    } catch (err) {
      toast("健康检查失败", err instanceof ApiError ? err.message : "请求失败", "error")
    }
  }

  async function handleDelete(modelId: string) {
    try {
      await api.deleteModel(modelId)
      toast("模型已删除", `${modelId} 已从注册表移除`)
      await loadModels()
    } catch (err) {
      toast("删除失败", err instanceof ApiError ? err.message : "请求失败", "error")
    }
  }

  const tabs = [
    { key: "all", label: "全部", count: counts.all },
    { key: "private_gpu", label: "私有部署", count: counts.private_gpu },
    { key: "public_api", label: "公有 API", count: counts.public_api },
  ] as const

  return (
    <>
      <PageHeader
        eyebrow="MODEL REGISTRY · REG-01—06"
        title="模型中心"
        desc="统一管理私有推理节点与外部云模型，支持热更新与实时健康探测。"
        actions={
          <div className="flex gap-2">
            <Button variant="outline" onClick={() => void loadModels()} disabled={loading}>
              <RefreshCw className={cn("mr-1.5 size-3.5", loading && "animate-spin")} />
              刷新
            </Button>
            <Button onClick={openModel}>注册模型</Button>
          </div>
        }
      />

      {error && (
        <div className="mb-4 rounded-lg border border-destructive/30 bg-destructive-bg px-4 py-3 text-xs text-destructive">
          {error}（请确认网关已启动，或在「系统设置」检查 Admin Token）
        </div>
      )}

      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <div className="flex gap-1">
          {tabs.map((t) => (
            <button
              key={t.key}
              onClick={() => setTab(t.key)}
              className={cn(
                "rounded-lg px-2.5 py-2 text-xs text-muted-foreground transition-colors",
                tab === t.key && "bg-card font-semibold text-primary shadow-xs",
              )}
            >
              {t.label}{" "}
              <span className="ml-0.5 text-[9px] text-muted-foreground">{t.count}</span>
            </button>
          ))}
        </div>
        <label className="flex h-8 items-center gap-2 rounded-lg border border-border bg-card px-2.5 text-muted-foreground">
          <Search className="size-3.5" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索 model_id / provider"
            className="w-44 bg-transparent text-xs outline-none placeholder:text-muted-foreground"
          />
        </label>
      </div>

      <div className="overflow-x-auto rounded-xl border border-border bg-card shadow-xs">
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead>模型</TableHead>
              <TableHead>部署</TableHead>
              <TableHead>能力</TableHead>
              <TableHead>合规等级</TableHead>
              <TableHead>基线 TTFT / 单价</TableHead>
              <TableHead>状态</TableHead>
              <TableHead className="w-10" />
            </TableRow>
          </TableHeader>
          <TableBody>
            {filtered.length === 0 ? (
              <TableRow>
                <TableCell colSpan={7} className="py-10 text-center text-xs text-muted-foreground">
                  {loading ? "正在加载模型列表…" : "暂无匹配的纳管模型"}
                </TableCell>
              </TableRow>
            ) : (
              filtered.map((m) => {
                const comp = mapCompliance(m.compliance_level)
                const capTags = [
                  m.capabilities.chat && "Chat",
                  m.capabilities.streaming && "Streaming",
                  m.capabilities.tool_calling && "Tools",
                  m.capabilities.json_schema && "JSON",
                  m.capabilities.vision && "Vision",
                  m.capabilities.reasoning && "Reasoning",
                ].filter(Boolean) as string[]

                return (
                  <TableRow key={m.model_id}>
                    <TableCell>
                      <div className="flex items-center gap-2.5">
                        <ModelLogo
                          tone={providerTone(m.provider)}
                          initial={m.model_id.slice(0, 1).toUpperCase()}
                        />
                        <div className="min-w-0">
                          <strong className="block truncate text-xs">{m.model_id}</strong>
                          <small className="block font-mono text-[10px] text-muted-foreground">
                            {m.provider} · {m.upstream_model}
                          </small>
                        </div>
                      </div>
                    </TableCell>
                    <TableCell>
                      <strong className="block text-[11px]">{m.deployment_region}</strong>
                      <small className="block font-mono text-[10px] text-muted-foreground">
                        {m.deployment_type}
                      </small>
                    </TableCell>
                    <TableCell>
                      <TagList items={capTags} />
                    </TableCell>
                    <TableCell>
                      <ComplianceBadge level={comp.code} label={comp.label} />
                    </TableCell>
                    <TableCell>
                      <strong className="block font-mono text-[11px]">
                        {m.baseline_ttft_ms} ms
                      </strong>
                      <small className="block font-mono text-[10px] text-muted-foreground">
                        ¥{Number(m.input_price_per_1m).toFixed(2)} / ¥
                        {Number(m.output_price_per_1m).toFixed(2)}
                      </small>
                    </TableCell>
                    <TableCell>
                      <Pill tone={statusTone[m.health_status]}>
                        {statusLabel[m.health_status]}
                      </Pill>
                    </TableCell>
                    <TableCell>
                      <DropdownMenu>
                        <DropdownMenuTrigger className="cursor-pointer px-1 text-muted-foreground hover:text-foreground">
                          •••
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end" className="w-36">
                          <DropdownMenuItem onClick={() => void handleHealthcheck(m.model_id)}>
                            健康检查
                          </DropdownMenuItem>
                          <DropdownMenuItem
                            variant="destructive"
                            onClick={() => void handleDelete(m.model_id)}
                          >
                            删除模型
                          </DropdownMenuItem>
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </TableCell>
                  </TableRow>
                )
              })
            )}
          </TableBody>
        </Table>
      </div>
    </>
  )
}
