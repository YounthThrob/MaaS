import { useCallback, useEffect, useMemo, useState } from "react"
import { Copy, Plus, RefreshCw } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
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
import { Eyebrow, PageHeader, Pill, TagList } from "@/components/presentational"
import {
  api,
  ApiError,
  type ComplianceLevel,
  type CostCenterResponse,
  type TenantResponse,
  type VirtualKeyResponse,
} from "@/lib/api"
import { useUI } from "@/lib/ui-context"
import { cn } from "cn"

export function Keys() {
  const { toast, dataVersion } = useUI()
  const [tenants, setTenants] = useState<TenantResponse[]>([])
  const [costCenters, setCostCenters] = useState<CostCenterResponse[]>([])
  const [keys, setKeys] = useState<VirtualKeyResponse[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  // Quick create dialogs
  const [tenantDialog, setTenantDialog] = useState(false)
  const [tenantName, setTenantName] = useState("")
  const [tenantComp, setTenantComp] = useState<ComplianceLevel>("L3_CONFIDENTIAL")

  const [ccDialog, setCcDialog] = useState(false)
  const [ccTenantId, setCcTenantId] = useState("")
  const [ccName, setCcName] = useState("")
  const [ccBudget, setCcBudget] = useState("1000")

  const [keyDialog, setKeyDialog] = useState(false)
  const [keyTenantId, setKeyTenantId] = useState("")
  const [keyCcId, setKeyCcId] = useState("")
  const [keyName, setKeyName] = useState("")
  const [keyModels, setKeyModels] = useState("*")
  const [keyComp, setKeyComp] = useState<ComplianceLevel>("L3_CONFIDENTIAL")
  const [keyRpm, setKeyRpm] = useState("60")
  const [keyTpm, setKeyTpm] = useState("100000")
  const [issuedPlaintext, setIssuedPlaintext] = useState<string | null>(null)

  const loadAll = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [t, c, k] = await Promise.all([
        api.listTenants(100),
        api.listCostCenters(100),
        api.listKeys(100),
      ])
      setTenants(t.data)
      setCostCenters(c.data)
      setKeys(k.data)
      if (!ccTenantId && t.data.length > 0) setCcTenantId(t.data[0].id)
      if (!keyTenantId && t.data.length > 0) setKeyTenantId(t.data[0].id)
      if (!keyCcId && c.data.length > 0) setKeyCcId(c.data[0].id)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "加载租户与 Key 数据失败")
    } finally {
      setLoading(false)
    }
  }, [ccTenantId, keyTenantId, keyCcId])

  useEffect(() => {
    void loadAll()
  }, [loadAll, dataVersion])

  const tenantMap = useMemo(
    () => new Map(tenants.map((t) => [t.id, t.name])),
    [tenants],
  )
  const ccMap = useMemo(
    () => new Map(costCenters.map((c) => [c.id, c.name])),
    [costCenters],
  )

  const filteredCcsForKey = useMemo(
    () => costCenters.filter((c) => c.tenant_id === keyTenantId),
    [costCenters, keyTenantId],
  )

  async function handleCreateTenant() {
    if (!tenantName.trim()) return
    try {
      await api.createTenant({
        name: tenantName.trim(),
        default_compliance_level: tenantComp,
      })
      setTenantName("")
      setTenantDialog(false)
      toast("租户已创建", "现在可以为其创建成本中心与虚拟 Key")
      await loadAll()
    } catch (err) {
      toast("创建失败", err instanceof ApiError ? err.message : "请求失败", "error")
    }
  }

  async function handleCreateCostCenter() {
    if (!ccTenantId || !ccName.trim()) return
    try {
      await api.createCostCenter({
        tenant_id: ccTenantId,
        name: ccName.trim(),
        monthly_budget: ccBudget.trim() || null,
        limit_action: "hard_limit",
      })
      setCcName("")
      setCcDialog(false)
      toast("成本中心已创建", "预算控制规则已生效")
      await loadAll()
    } catch (err) {
      toast("创建失败", err instanceof ApiError ? err.message : "请求失败", "error")
    }
  }

  async function handleIssueKey() {
    const ccId =
      filteredCcsForKey.some((c) => c.id === keyCcId)
        ? keyCcId
        : filteredCcsForKey[0]?.id
    if (!keyTenantId || !ccId) {
      toast("缺少前置资源", "请先为该租户创建至少一个成本中心", "error")
      return
    }
    const allowed = keyModels
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean)
    try {
      const issued = await api.issueKey({
        tenant_id: keyTenantId,
        cost_center_id: ccId,
        name: keyName.trim() || null,
        allowed_models: allowed.length > 0 ? allowed : ["*"],
        max_compliance_level: keyComp,
        rpm_limit: keyRpm ? Number(keyRpm) : null,
        tpm_limit: keyTpm ? Number(keyTpm) : null,
      })
      setIssuedPlaintext(issued.api_key)
      setKeyName("")
      toast("虚拟 Key 签发成功", "明文仅展示这一次，请立即复制保存")
      await loadAll()
    } catch (err) {
      toast("签发失败", err instanceof ApiError ? err.message : "请求失败", "error")
    }
  }

  async function handleRevoke(keyId: string) {
    try {
      await api.revokeKey(keyId)
      toast("已吊销", `Key ${keyId} 已立即失效`)
      await loadAll()
    } catch (err) {
      toast("吊销失败", err instanceof ApiError ? err.message : "请求失败", "error")
    }
  }

  const activeKeys = keys.filter((k) => k.status === "active").length
  const revokedKeys = keys.filter((k) => k.status === "revoked").length

  const summary = [
    { label: "租户总数", value: String(tenants.length) },
    { label: "成本中心", value: String(costCenters.length) },
    { label: "活跃 Key", value: String(activeKeys) },
    { label: "已吊销 Key", value: String(revokedKeys) },
  ]

  return (
    <>
      <PageHeader
        eyebrow="API GATEWAY · GW-01—05"
        title="租户与 Key"
        desc="管理多租户、成本中心预算与虚拟 Key 签发、限流及吊销。"
        actions={
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => void loadAll()} disabled={loading}>
              <RefreshCw className={cn("mr-1.5 size-3.5", loading && "animate-spin")} />
              刷新
            </Button>
            <Button variant="outline" onClick={() => setTenantDialog(true)}>
              <Plus className="mr-1 size-3.5" />
              新建租户
            </Button>
            <Button variant="outline" onClick={() => setCcDialog(true)}>
              <Plus className="mr-1 size-3.5" />
              新建成本中心
            </Button>
            <Button
              onClick={() => {
                setIssuedPlaintext(null)
                setKeyDialog(true)
              }}
            >
              签发虚拟 Key
            </Button>
          </div>
        }
      />

      {error && (
        <div className="mb-4 rounded-lg border border-destructive/30 bg-destructive-bg px-4 py-3 text-xs text-destructive">
          {error}
        </div>
      )}

      <div className="mb-4 grid grid-cols-2 overflow-hidden rounded-xl border border-border bg-card shadow-xs sm:grid-cols-4">
        {summary.map((s, i) => (
          <div
            key={s.label}
            className={cn(
              "p-4",
              i !== summary.length - 1 && "border-r border-border",
              i < 2 && "border-b border-border sm:border-b-0",
            )}
          >
            <span className="block text-[10px] text-muted-foreground">{s.label}</span>
            <strong className="mt-1 block font-mono text-[22px]">{s.value}</strong>
          </div>
        ))}
      </div>

      <div className="overflow-hidden rounded-xl border border-border bg-card shadow-xs">
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead>Key 前缀 / 名称</TableHead>
              <TableHead>租户</TableHead>
              <TableHead>成本中心</TableHead>
              <TableHead>模型白名单</TableHead>
              <TableHead>RPM / TPM</TableHead>
              <TableHead>状态</TableHead>
              <TableHead className="w-20" />
            </TableRow>
          </TableHeader>
          <TableBody>
            {keys.length === 0 ? (
              <TableRow>
                <TableCell colSpan={7} className="py-10 text-center text-xs text-muted-foreground">
                  {loading ? "正在加载虚拟 Key…" : "暂无虚拟 Key，请先创建租户、成本中心并签发 Key"}
                </TableCell>
              </TableRow>
            ) : (
              keys.map((k) => (
                <TableRow key={k.id}>
                  <TableCell>
                    <code className="block font-mono text-[11px]">{k.key_prefix}</code>
                    <small className="block text-[10px] text-muted-foreground">
                      {k.name || k.id}
                    </small>
                  </TableCell>
                  <TableCell>
                    <strong className="text-[11px]">
                      {tenantMap.get(k.tenant_id) ?? k.tenant_id}
                    </strong>
                  </TableCell>
                  <TableCell>
                    <code className="font-mono text-[11px] text-muted-foreground">
                      {ccMap.get(k.cost_center_id) ?? k.cost_center_id}
                    </code>
                  </TableCell>
                  <TableCell>
                    <TagList items={k.allowed_models} />
                  </TableCell>
                  <TableCell>
                    <strong className="font-mono text-[11px]">
                      {k.rpm_limit ?? "∞"} / {k.tpm_limit ?? "∞"}
                    </strong>
                  </TableCell>
                  <TableCell>
                    <Pill tone={k.status === "active" ? "success" : "muted"}>
                      {k.status === "active" ? "活跃" : "已吊销"}
                    </Pill>
                  </TableCell>
                  <TableCell>
                    {k.status === "active" && (
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 text-[11px] text-destructive"
                        onClick={() => void handleRevoke(k.id)}
                      >
                        吊销
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </div>

      {/* Create Tenant Dialog */}
      <Dialog open={tenantDialog} onOpenChange={setTenantDialog}>
        <DialogContent className="sm:max-w-[420px]">
          <DialogHeader>
            <Eyebrow>GW-01</Eyebrow>
            <DialogTitle>新建租户</DialogTitle>
            <DialogDescription className="sr-only">创建新的隔离租户</DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div className="space-y-1.5">
              <Label className="text-xs">租户名称</Label>
              <Input
                value={tenantName}
                onChange={(e) => setTenantName(e.target.value)}
                placeholder="如：研发中心"
              />
            </div>
            <div className="space-y-1.5">
              <Label className="text-xs">默认合规等级</Label>
              <Select
                value={tenantComp}
                onValueChange={(v) => setTenantComp(v as ComplianceLevel)}
              >
                <SelectTrigger className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="L1_PUBLIC">L1_PUBLIC</SelectItem>
                  <SelectItem value="L2_INTERNAL">L2_INTERNAL</SelectItem>
                  <SelectItem value="L3_CONFIDENTIAL">L3_CONFIDENTIAL</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <Button variant="outline" onClick={() => setTenantDialog(false)}>
                取消
              </Button>
              <Button onClick={() => void handleCreateTenant()}>创建</Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      {/* Create Cost Center Dialog */}
      <Dialog open={ccDialog} onOpenChange={setCcDialog}>
        <DialogContent className="sm:max-w-[440px]">
          <DialogHeader>
            <Eyebrow>GW-01 / BIL-03</Eyebrow>
            <DialogTitle>新建成本中心</DialogTitle>
            <DialogDescription className="sr-only">为租户创建成本中心并设置月预算</DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div className="space-y-1.5">
              <Label className="text-xs">所属租户</Label>
              <Select value={ccTenantId} onValueChange={setCcTenantId}>
                <SelectTrigger className="w-full">
                  <SelectValue placeholder="选择租户" />
                </SelectTrigger>
                <SelectContent>
                  {tenants.map((t) => (
                    <SelectItem key={t.id} value={t.id}>
                      {t.name} ({t.id.slice(0, 10)})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label className="text-xs">成本中心名称</Label>
              <Input
                value={ccName}
                onChange={(e) => setCcName(e.target.value)}
                placeholder="如：cc-rd"
              />
            </div>
            <div className="space-y-1.5">
              <Label className="text-xs">月预算上限（CNY，留空不限）</Label>
              <Input
                value={ccBudget}
                onChange={(e) => setCcBudget(e.target.value)}
                placeholder="1000"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <Button variant="outline" onClick={() => setCcDialog(false)}>
                取消
              </Button>
              <Button onClick={() => void handleCreateCostCenter()}>创建</Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      {/* Issue Virtual Key Dialog */}
      <Dialog open={keyDialog} onOpenChange={setKeyDialog}>
        <DialogContent className="sm:max-w-[480px]">
          <DialogHeader>
            <Eyebrow>GW-02 / GW-03</Eyebrow>
            <DialogTitle>签发虚拟 Key</DialogTitle>
            <DialogDescription className="sr-only">签发新的 sk-maas-* 虚拟 API Key</DialogDescription>
          </DialogHeader>
          {issuedPlaintext ? (
            <div className="space-y-3">
              <p className="text-xs text-muted-foreground">
                以下虚拟 Key 明文仅显示这一次，请立即复制保存：
              </p>
              <div className="flex items-center gap-2 rounded-lg bg-ink-900 p-3 font-mono text-xs text-white">
                <code className="flex-1 break-all">{issuedPlaintext}</code>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => {
                    void navigator.clipboard.writeText(issuedPlaintext)
                    toast("已复制", "虚拟 Key 已复制到剪贴板")
                  }}
                >
                  <Copy className="size-3.5" />
                </Button>
              </div>
              <div className="flex justify-end">
                <Button onClick={() => setKeyDialog(false)}>我已保存</Button>
              </div>
            </div>
          ) : (
            <div className="space-y-3">
              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1.5">
                  <Label className="text-xs">所属租户</Label>
                  <Select value={keyTenantId} onValueChange={setKeyTenantId}>
                    <SelectTrigger className="w-full">
                      <SelectValue placeholder="选择租户" />
                    </SelectTrigger>
                    <SelectContent>
                      {tenants.map((t) => (
                        <SelectItem key={t.id} value={t.id}>
                          {t.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-1.5">
                  <Label className="text-xs">成本中心</Label>
                  <Select value={keyCcId} onValueChange={setKeyCcId}>
                    <SelectTrigger className="w-full">
                      <SelectValue placeholder="选择成本中心" />
                    </SelectTrigger>
                    <SelectContent>
                      {filteredCcsForKey.map((c) => (
                        <SelectItem key={c.id} value={c.id}>
                          {c.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              </div>
              <div className="space-y-1.5">
                <Label className="text-xs">Key 用途 / 备注名</Label>
                <Input
                  value={keyName}
                  onChange={(e) => setKeyName(e.target.value)}
                  placeholder="如：研发 Copilot"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1.5">
                  <Label className="text-xs">允许模型（逗号分隔或 *）</Label>
                  <Input value={keyModels} onChange={(e) => setKeyModels(e.target.value)} />
                </div>
                <div className="space-y-1.5">
                  <Label className="text-xs">最高合规等级</Label>
                  <Select
                    value={keyComp}
                    onValueChange={(v) => setKeyComp(v as ComplianceLevel)}
                  >
                    <SelectTrigger className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="L1_PUBLIC">L1_PUBLIC</SelectItem>
                      <SelectItem value="L2_INTERNAL">L2_INTERNAL</SelectItem>
                      <SelectItem value="L3_CONFIDENTIAL">L3_CONFIDENTIAL</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1.5">
                  <Label className="text-xs">RPM 上限</Label>
                  <Input value={keyRpm} onChange={(e) => setKeyRpm(e.target.value)} />
                </div>
                <div className="space-y-1.5">
                  <Label className="text-xs">TPM 上限</Label>
                  <Input value={keyTpm} onChange={(e) => setKeyTpm(e.target.value)} />
                </div>
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <Button variant="outline" onClick={() => setKeyDialog(false)}>
                  取消
                </Button>
                <Button onClick={() => void handleIssueKey()}>签发</Button>
              </div>
            </div>
          )}
        </DialogContent>
      </Dialog>
    </>
  )
}
