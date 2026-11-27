import { useEffect, useState } from "react"
import { X } from "lucide-react"
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import { Eyebrow } from "@/components/presentational"
import { api, ApiError, type RequestTraceRecord } from "@/lib/api"
import { useUI } from "@/lib/ui-context"
import { cn } from "cn"

export function TraceDrawer() {
  const { traceId, closeTrace } = useUI()
  const open = traceId !== null
  const [trace, setTrace] = useState<RequestTraceRecord | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!traceId) {
      setTrace(null)
      setError(null)
      return
    }
    let cancelled = false
    setLoading(true)
    setError(null)
    api
      .getTrace(traceId)
      .then((res) => {
        if (!cancelled) setTrace(res)
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.message : "加载 Trace 详情失败")
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [traceId])

  const totalTokens = trace ? trace.prompt_tokens + trace.completion_tokens : 0

  return (
    <Sheet open={open} onOpenChange={(o) => !o && closeTrace()}>
      <SheetContent
        side="right"
        showCloseButton={false}
        className="gap-0 overflow-y-auto p-6 sm:max-w-[490px]"
      >
        <SheetHeader className="p-0">
          <div className="flex items-start justify-between">
            <div>
              <Eyebrow>REQUEST TRACE · OBS-03</Eyebrow>
              <SheetTitle className="mt-1 text-lg">请求详情</SheetTitle>
            </div>
            <button
              type="button"
              onClick={closeTrace}
              aria-label="关闭"
              className="grid size-8 place-items-center rounded-md bg-muted text-muted-foreground transition-colors hover:text-foreground"
            >
              <X className="size-4" />
            </button>
          </div>
        </SheetHeader>

        <div className="mt-4 rounded-lg bg-muted/60 p-3">
          <span className="block font-mono text-[9px] text-muted-foreground">
            Trace ID
          </span>
          <code className="mt-1 block break-all font-mono text-[11px]">
            {traceId ?? ""}
          </code>
        </div>

        {loading && (
          <p className="mt-6 text-center text-xs text-muted-foreground">
            正在从网关加载链路详情…
          </p>
        )}

        {error && (
          <p className="mt-4 rounded-lg border border-destructive/30 bg-destructive-bg p-3 text-xs text-destructive">
            {error}
          </p>
        )}

        {trace && !loading && (
          <>
            <div className="mt-3 grid grid-cols-3 gap-2">
              <div className="rounded-lg border border-border p-2.5">
                <span className="block text-[9px] text-muted-foreground">状态</span>
                <strong
                  className={cn(
                    "mt-1 block font-mono text-[11px]",
                    trace.status_code < 400 ? "text-success" : "text-destructive",
                  )}
                >
                  {trace.status_code} {trace.error_type ?? "OK"}
                </strong>
              </div>
              <div className="rounded-lg border border-border p-2.5">
                <span className="block text-[9px] text-muted-foreground">总延迟</span>
                <strong className="mt-1 block font-mono text-[11px]">
                  {trace.total_latency_ms.toFixed(1)} ms
                </strong>
              </div>
              <div className="rounded-lg border border-border p-2.5">
                <span className="block text-[9px] text-muted-foreground">Token</span>
                <strong className="mt-1 block font-mono text-[11px]">
                  {totalTokens.toLocaleString()}
                </strong>
              </div>
            </div>

            <h3 className="mt-6 mb-3 text-xs font-semibold">请求链路与阶段耗时</h3>
            <div className="ml-1.5 border-l border-border">
              {[
                {
                  name: "1. 网关预处理 (Overhead)",
                  detail: `${trace.gateway_overhead_ms.toFixed(2)} ms · Tenant ${trace.tenant_id} · Key ${trace.key_id}`,
                },
                {
                  name: "2. 路由与模型选型",
                  detail: `${trace.requested_model} → ${trace.selected_model ?? "未路由"} · Fallback: ${trace.fallback_used ? "是" : "否"}`,
                },
                {
                  name: "3. 上游推理性能",
                  detail: `TTFT ${trace.ttft_ms != null ? `${trace.ttft_ms.toFixed(1)} ms` : "—"} · TPOT ${trace.tpot_ms != null ? `${trace.tpot_ms.toFixed(2)} ms` : "—"} · Prompt ${trace.prompt_tokens} / Completion ${trace.completion_tokens}`,
                },
                {
                  name: "4. 安全护栏事件",
                  detail:
                    trace.safety_events.length > 0
                      ? trace.safety_events
                          .map((e) => String(e.rule_type ?? e.action ?? "event"))
                          .join(", ")
                      : "无拦截或脱敏事件",
                },
              ].map((step, i) => (
                <div
                  key={step.name}
                  className="animate-rise-in relative flex pb-4 pl-4"
                  style={{ animationDelay: `${i * 50}ms` }}
                >
                  <i className="absolute top-0.5 -left-[5px] size-2.5 rounded-full border-2 border-success bg-card" />
                  <div>
                    <strong className="block text-[11px]">{step.name}</strong>
                    <p className="mt-1 text-[10px] text-muted-foreground">
                      {step.detail}
                    </p>
                  </div>
                </div>
              ))}
            </div>

            {trace.fallback_attempts.length > 0 && (
              <>
                <h3 className="mt-3 mb-2 shrink-0 text-xs font-semibold">Fallback 重试记录</h3>
                <pre className="shrink-0 overflow-x-auto rounded-lg bg-muted p-3 font-mono text-[10px]">
                  {JSON.stringify(trace.fallback_attempts, null, 2)}
                </pre>
              </>
            )}

            <h3 className="mt-4 mb-2 shrink-0 text-xs font-semibold">Route reason</h3>
            <pre className="shrink-0 overflow-x-auto rounded-lg bg-ink-900 p-3.5 font-mono text-[10px] leading-[1.65] text-[#ced6e4]">
              {JSON.stringify(trace.route_reason ?? {}, null, 2)}
            </pre>
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}
