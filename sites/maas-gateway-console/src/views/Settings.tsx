import { useState } from "react"
import { CheckCircle2, PlugZap, XCircle } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { PageHeader, Panel } from "@/components/presentational"
import {
  api,
  ApiError,
  getAdminToken,
  getApiBase,
  setAdminToken,
  setApiBase,
} from "@/lib/api"
import { useUI } from "@/lib/ui-context"

export function Settings() {
  const { toast, notifyDataChanged } = useUI()
  const [baseUrl, setBaseUrl] = useState(getApiBase())
  const [token, setToken] = useState(getAdminToken())
  const [testing, setTesting] = useState(false)
  const [status, setStatus] = useState<{
    ok: boolean
    detail: string
  } | null>(null)

  function handleSave() {
    setApiBase(baseUrl)
    setAdminToken(token)
    notifyDataChanged()
    toast("连接配置已保存", "后续控制面请求将使用新配置")
  }

  async function handleTest() {
    setApiBase(baseUrl)
    setAdminToken(token)
    setTesting(true)
    try {
      const ready = await api.checkReadiness()
      const stats = await api.getStatsOverview()
      setStatus({
        ok: true,
        detail: `网关就绪（DB: ${ready.database}），Admin 鉴权通过，累计追踪 ${stats.total_requests} 次请求`,
      })
      toast("连接成功", "网关健康检查与 Admin 鉴权均通过")
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "连接网关失败"
      setStatus({ ok: false, detail: msg })
      toast("连接失败", msg, "error")
    } finally {
      setTesting(false)
    }
  }

  return (
    <>
      <PageHeader
        eyebrow="SYSTEM · CONTROL PLANE CONNECTION"
        title="系统设置"
        desc="配置 MaaS Gateway 网关地址与 Admin Master Token（仅保存在当前浏览器 localStorage）。"
      />

      <div className="max-w-2xl space-y-4">
        <Panel
          title="控制面 API 连接"
          subtitle="本地开发留空网关地址将自动走 Vite Proxy（代理至 http://127.0.0.1:8080）"
        >
          <div className="space-y-4">
            <div className="space-y-1.5">
              <Label className="text-xs text-muted-foreground">
                网关地址（留空使用同源/Vite 代理，或填如 http://127.0.0.1:8080）
              </Label>
              <Input
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                placeholder="留空走 Vite 代理 (/admin/v1/*)"
                className="font-mono text-xs"
              />
            </div>

            <div className="space-y-1.5">
              <Label className="text-xs text-muted-foreground">
                Admin Master Token（对应后端 MAAS_ADMIN_MASTER_TOKEN）
              </Label>
              <Input
                type="password"
                value={token}
                onChange={(e) => setToken(e.target.value)}
                placeholder="change-me"
                className="font-mono text-xs"
              />
            </div>

            <div className="flex flex-wrap items-center gap-2 pt-2">
              <Button onClick={handleSave}>保存配置</Button>
              <Button variant="outline" onClick={handleTest} disabled={testing}>
                <PlugZap className="mr-1.5 size-3.5" />
                {testing ? "测试中…" : "测试连通性与鉴权"}
              </Button>
            </div>

            {status && (
              <div
                className={
                  status.ok
                    ? "flex items-center gap-2 rounded-lg border border-success/30 bg-success-bg px-3 py-2.5 text-xs text-success"
                    : "flex items-center gap-2 rounded-lg border border-destructive/30 bg-destructive-bg px-3 py-2.5 text-xs text-destructive"
                }
              >
                {status.ok ? (
                  <CheckCircle2 className="size-4 shrink-0" />
                ) : (
                  <XCircle className="size-4 shrink-0" />
                )}
                <span>{status.detail}</span>
              </div>
            )}
          </div>
        </Panel>
      </div>
    </>
  )
}
