import { useCallback, useEffect, useState } from "react"
import { Search } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { PageHeader, Pill, type Tone } from "@/components/presentational"
import { api, ApiError, type RequestTraceRecord } from "@/lib/api"
import { useUI } from "@/lib/ui-context"

export function Traces() {
  const { openTrace, toast, dataVersion } = useUI()
  const [traces, setTraces] = useState<RequestTraceRecord[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [searchId, setSearchId] = useState("")
  const [statusFilter, setStatusFilter] = useState("all")
  const [modelFilter, setModelFilter] = useState("")

  const loadTraces = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const trimmed = searchId.trim()
      if (trimmed.length === 32 && /^[0-9a-fA-F]{32}$/.test(trimmed)) {
        const single = await api.getTrace(trimmed)
        setTraces([single])
      } else {
        const res = await api.listTraces({
          limit: 50,
          selected_model: modelFilter.trim() || undefined,
          status_code: statusFilter === "all" ? undefined : Number(statusFilter),
        })
        setTraces(res.data)
      }
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "查询 Trace 失败"
      setError(msg)
      toast("查询失败", msg, "error")
    } finally {
      setLoading(false)
    }
  }, [searchId, statusFilter, modelFilter, toast])

  useEffect(() => {
    void loadTraces()
  }, [loadTraces, dataVersion])

  return (
    <>
      <PageHeader
        eyebrow="OBSERVABILITY · OBS-01—05"
        title="请求追踪"
        desc="按 Trace ID、模型与状态码检索请求全链路路由决策、TTFT/TPOT 与安全事件。"
      />

      {error && (
        <div className="mb-4 rounded-lg border border-destructive/30 bg-destructive-bg px-4 py-3 text-xs text-destructive">
          {error}
        </div>
      )}

      <div className="mb-3 flex flex-wrap items-center gap-2">
        <label className="flex h-9 min-w-[220px] flex-1 items-center gap-2 rounded-lg border border-border bg-card px-2.5 text-muted-foreground">
          <Search className="size-3.5" />
          <input
            value={searchId}
            onChange={(e) => setSearchId(e.target.value)}
            placeholder="输入完整 32 位 Trace ID 精确查询"
            className="w-full bg-transparent font-mono text-xs outline-none placeholder:text-muted-foreground"
          />
        </label>
        <input
          value={modelFilter}
          onChange={(e) => setModelFilter(e.target.value)}
          placeholder="按 selected_model 过滤"
          className="h-9 w-44 rounded-lg border border-border bg-card px-2.5 font-mono text-xs outline-none placeholder:text-muted-foreground"
        />
        <Select value={statusFilter} onValueChange={setStatusFilter}>
          <SelectTrigger className="h-9 w-32 text-xs">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部状态</SelectItem>
            <SelectItem value="200">200 成功</SelectItem>
            <SelectItem value="400">400 安全/参数</SelectItem>
            <SelectItem value="402">402 预算不足</SelectItem>
            <SelectItem value="429">429 限流</SelectItem>
            <SelectItem value="502">502 上游错误</SelectItem>
          </SelectContent>
        </Select>
        <Button onClick={() => void loadTraces()} disabled={loading}>
          {loading ? "查询中…" : "查询"}
        </Button>
      </div>

      <div className="overflow-hidden rounded-xl border border-border bg-card shadow-xs">
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead>Trace ID</TableHead>
              <TableHead>时间 / 租户</TableHead>
              <TableHead>请求 → 实际模型</TableHead>
              <TableHead>TTFT / 总延迟</TableHead>
              <TableHead>路由 / 安全</TableHead>
              <TableHead>状态</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {traces.length === 0 ? (
              <TableRow>
                <TableCell colSpan={6} className="py-10 text-center text-xs text-muted-foreground">
                  {loading ? "正在加载追踪记录…" : "暂无匹配的 Trace 记录"}
                </TableCell>
              </TableRow>
            ) : (
              traces.map((t) => {
                const blocked = t.safety_events.some((e) => e.action === "block")
                const routeTone: Tone = blocked
                  ? "danger"
                  : t.fallback_used
                    ? "warning"
                    : "muted"
                const routeLabel = blocked
                  ? "安全拦截"
                  : t.fallback_used
                    ? "Fallback"
                    : "首选命中"

                return (
                  <TableRow
                    key={t.trace_id}
                    className="cursor-pointer"
                    onClick={() => openTrace(t.trace_id)}
                  >
                    <TableCell>
                      <code className="font-mono text-[11px]">{t.trace_id.slice(0, 12)}…</code>
                    </TableCell>
                    <TableCell>
                      <strong className="block font-mono text-[11px]">
                        {new Date(t.created_at).toLocaleTimeString()}
                      </strong>
                      <small className="block font-mono text-[10px] text-muted-foreground">
                        {t.tenant_id.slice(0, 14)}
                      </small>
                    </TableCell>
                    <TableCell>
                      <strong className="block text-[11px]">
                        {t.requested_model} → {t.selected_model ?? "未路由"}
                      </strong>
                      <small className="block font-mono text-[10px] text-muted-foreground">
                        开销 {t.gateway_overhead_ms.toFixed(2)} ms ·{" "}
                        {t.prompt_tokens + t.completion_tokens} tok
                      </small>
                    </TableCell>
                    <TableCell>
                      <strong className="block font-mono text-[11px]">
                        {t.ttft_ms != null ? `${t.ttft_ms.toFixed(1)} ms` : "—"} /{" "}
                        {t.total_latency_ms.toFixed(1)} ms
                      </strong>
                    </TableCell>
                    <TableCell>
                      <Pill tone={routeTone}>{routeLabel}</Pill>
                    </TableCell>
                    <TableCell>
                      <Pill tone={t.status_code < 400 ? "success" : "danger"}>
                        {t.status_code}
                      </Pill>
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
