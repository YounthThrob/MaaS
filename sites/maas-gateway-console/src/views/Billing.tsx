import { useCallback, useEffect, useMemo, useState } from "react"
import { Download, RefreshCw } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { StackedBars } from "@/components/charts"
import { PageHeader, Panel } from "@/components/presentational"
import {
  api,
  ApiError,
  type BillingLedgerItem,
  type BillingSummaryItem,
  type CostCenterResponse,
} from "@/lib/api"
import { useUI } from "@/lib/ui-context"
import { cn } from "cn"

const fallbackStack = [
  { day: "01", a: 45, b: 28, c: 15 },
  { day: "05", a: 52, b: 32, c: 18 },
  { day: "10", a: 58, b: 38, c: 20 },
  { day: "15", a: 68, b: 41, c: 24 },
  { day: "20", a: 75, b: 46, c: 29 },
  { day: "25", a: 84, b: 52, c: 32 },
]

export function Billing() {
  const { toast, dataVersion } = useUI()
  const [costCenters, setCostCenters] = useState<CostCenterResponse[]>([])
  const [summary, setSummary] = useState<BillingSummaryItem[]>([])
  const [ledger, setLedger] = useState<BillingLedgerItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const loadAll = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [cc, sum, led] = await Promise.all([
        api.listCostCenters(50),
        api.getBillingSummary("model"),
        api.listBillingLedger(30),
      ])
      setCostCenters(cc.data)
      setSummary(sum.data)
      setLedger(led.data)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "加载账单数据失败")
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadAll()
  }, [loadAll, dataVersion])

  async function handleExportCsv() {
    try {
      const csv = await api.exportBillingCsv()
      const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" })
      const url = URL.createObjectURL(blob)
      const a = document.createElement("a")
      a.href = url
      a.download = "maas-billing-export.csv"
      a.click()
      URL.revokeObjectURL(url)
      toast("已导出 CSV", "账单明细文件已开始下载")
    } catch (err) {
      toast("导出失败", err instanceof ApiError ? err.message : "请求失败", "error")
    }
  }

  const totalCost = useMemo(
    () => summary.reduce((acc, s) => acc + Number(s.total_cost), 0),
    [summary],
  )

  const chartData = useMemo(() => {
    if (ledger.length === 0) return fallbackStack
    const topModels = summary.slice(0, 3).map((s) => s.group_key)
    const buckets = new Map<string, { a: number; b: number; c: number }>()
    for (const row of ledger) {
      const d = new Date(row.created_at)
      const key = `${String(d.getMonth() + 1).padStart(2, "0")}/${String(d.getDate()).padStart(2, "0")}`
      const cur = buckets.get(key) ?? { a: 0, b: 0, c: 0 }
      const weight = Math.max(Number(row.total_cost), row.total_tokens / 100000)
      if (row.model_id === topModels[0]) cur.a += weight
      else if (row.model_id === topModels[1]) cur.b += weight
      else cur.c += weight
      buckets.set(key, cur)
    }
    const entries = Array.from(buckets.entries()).slice(0, 6).reverse()
    if (entries.length < 2) return fallbackStack
    const maxVal = Math.max(
      ...entries.flatMap(([, v]) => [v.a, v.b, v.c]),
      0.0001,
    )
    return entries.map(([day, v]) => ({
      day,
      a: Math.max(8, Math.round((v.a / maxVal) * 85)),
      b: Math.max(6, Math.round((v.b / maxVal) * 75)),
      c: Math.max(4, Math.round((v.c / maxVal) * 60)),
    }))
  }, [ledger, summary])

  return (
    <>
      <PageHeader
        eyebrow="BILLING · BIL-01—04"
        title="用量与账单"
        desc="按租户、成本中心和模型追踪 Token 用量与 Decimal 费用。"
        actions={
          <div className="flex gap-2">
            <Button variant="outline" onClick={() => void loadAll()} disabled={loading}>
              <RefreshCw className={cn("mr-1.5 size-3.5", loading && "animate-spin")} />
              刷新
            </Button>
            <Button variant="outline" onClick={() => void handleExportCsv()}>
              <Download className="mr-1.5 size-3.5" />
              导出 CSV
            </Button>
          </div>
        }
      />

      {error && (
        <div className="mb-4 rounded-lg border border-destructive/30 bg-destructive-bg px-4 py-3 text-xs text-destructive">
          {error}
        </div>
      )}

      {costCenters.length > 0 && (
        <div className="mb-4 grid grid-cols-1 gap-4 md:grid-cols-3">
          {costCenters.map((cc) => {
            const spent = Number(cc.current_spend)
            const limit = cc.monthly_budget ? Number(cc.monthly_budget) : null
            const pct = limit && limit > 0 ? Math.min(100, Math.round((spent / limit) * 100)) : 0
            const warn = pct >= 80
            return (
              <div
                key={cc.id}
                className={cn(
                  "rounded-xl border bg-card p-4.5 shadow-xs",
                  warn ? "border-[#eecb8d]" : "border-border",
                )}
              >
                <div className="flex items-center justify-between text-xs">
                  <span className="font-medium">{cc.name}</span>
                  <b className={cn("font-mono", warn ? "text-warning" : "text-success")}>
                    {limit ? `${pct}%` : "不限"}
                  </b>
                </div>
                <strong className="mt-3 block font-mono text-xl">
                  ¥{spent.toFixed(4)}
                  <small className="ml-1 text-[10px] font-normal text-muted-foreground">
                    / {limit != null ? `¥${limit.toFixed(2)}` : "无上限"}
                  </small>
                </strong>
                <div className="mt-2.5 h-[6px] overflow-hidden rounded-full bg-muted">
                  <div
                    className={cn(
                      "h-full rounded-full",
                      warn ? "bg-[#e5aa4f]" : "bg-[#56b692]",
                    )}
                    style={{ width: `${pct}%` }}
                  />
                </div>
                <p className="mt-2 text-[10px] text-muted-foreground">
                  策略：{cc.limit_action} · 告警阈值：{cc.alert_thresholds.join("% / ")}%
                </p>
              </div>
            )
          })}
        </div>
      )}

      {/* 费用趋势堆叠柱状图（1:1 复刻原型 billing-chart） */}
      <div className="mb-4">
        <Panel
          title="费用趋势"
          subtitle="本月按模型拆分"
          action={
            <strong className="font-mono text-[14px]">
              本月累计 ¥{totalCost.toFixed(4)}
            </strong>
          }
          bodyClassName="pb-8 pt-2"
        >
          <StackedBars data={chartData} />
        </Panel>
      </div>

      <Panel
        title="按模型汇总"
        subtitle="来自 /admin/v1/billing/summary?group_by=model"
        action={<strong className="font-mono text-[13px]">累计 ¥{totalCost.toFixed(6)}</strong>}
        bodyClassName="pt-2"
      >
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead>模型 ID</TableHead>
              <TableHead>请求数</TableHead>
              <TableHead>Prompt Tokens</TableHead>
              <TableHead>Completion Tokens</TableHead>
              <TableHead>总费用</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {summary.length === 0 ? (
              <TableRow>
                <TableCell colSpan={5} className="py-8 text-center text-xs text-muted-foreground">
                  {loading ? "正在加载计费汇总…" : "暂无计费记录"}
                </TableCell>
              </TableRow>
            ) : (
              summary.map((s) => (
                <TableRow key={`${s.group_key}-${s.currency}`}>
                  <TableCell className="font-mono text-xs font-medium">{s.group_key}</TableCell>
                  <TableCell className="font-mono text-xs">{s.request_count}</TableCell>
                  <TableCell className="font-mono text-xs">
                    {s.prompt_tokens.toLocaleString()}
                  </TableCell>
                  <TableCell className="font-mono text-xs">
                    {s.completion_tokens.toLocaleString()}
                  </TableCell>
                  <TableCell className="font-mono text-xs font-semibold">
                    {s.currency} {Number(s.total_cost).toFixed(6)}
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </Panel>

      <div className="mt-4">
        <Panel title="最近计量流水" subtitle="来自 /admin/v1/billing/ledger" bodyClassName="pt-2">
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>Trace ID</TableHead>
                <TableHead>模型</TableHead>
                <TableHead>Tokens (In / Out)</TableHead>
                <TableHead>费用</TableHead>
                <TableHead>估算</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {ledger.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={5} className="py-8 text-center text-xs text-muted-foreground">
                    暂无流水记录
                  </TableCell>
                </TableRow>
              ) : (
                ledger.map((row) => (
                  <TableRow key={row.id}>
                    <TableCell className="font-mono text-[11px]">
                      {row.trace_id.slice(0, 14)}…
                    </TableCell>
                    <TableCell className="font-mono text-xs">{row.model_id}</TableCell>
                    <TableCell className="font-mono text-xs">
                      {row.prompt_tokens} / {row.completion_tokens}
                    </TableCell>
                    <TableCell className="font-mono text-xs">
                      ¥{Number(row.total_cost).toFixed(6)}
                    </TableCell>
                    <TableCell className="text-xs text-muted-foreground">
                      {row.is_estimated ? "估算" : "精确"}
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </Panel>
      </div>
    </>
  )
}
