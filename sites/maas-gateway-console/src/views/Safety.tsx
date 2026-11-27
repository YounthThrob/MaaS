import { useCallback, useEffect, useState } from "react"
import { ShieldCheck } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { PageHeader } from "@/components/presentational"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { api, ApiError, type SafetyPolicy, type TenantResponse } from "@/lib/api"
import { useUI } from "@/lib/ui-context"

export function Safety() {
  const { toast, dataVersion } = useUI()
  const [tenants, setTenants] = useState<TenantResponse[]>([])
  const [tenantId, setTenantId] = useState("")
  const [policy, setPolicy] = useState<SafetyPolicy | null>(null)
  const [customWordsInput, setCustomWordsInput] = useState("")
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadTenants = useCallback(async () => {
    setError(null)
    try {
      const res = await api.listTenants(100)
      setTenants(res.data)
      if (!tenantId && res.data.length > 0) {
        setTenantId(res.data[0].id)
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "加载租户列表失败")
    }
  }, [tenantId])

  useEffect(() => {
    void loadTenants()
  }, [loadTenants, dataVersion])

  useEffect(() => {
    if (!tenantId) {
      setPolicy(null)
      return
    }
    let cancelled = false
    api
      .getTenantSafetyPolicy(tenantId)
      .then((res) => {
        if (!cancelled) {
          setPolicy(res)
          setCustomWordsInput(res.custom_blocked_words.join(", "))
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.message : "加载安全策略失败")
        }
      })
    return () => {
      cancelled = true
    }
  }, [tenantId])

  async function handleSave() {
    if (!tenantId || !policy) return
    setSaving(true)
    try {
      const words = customWordsInput
        .split(",")
        .map((w) => w.trim())
        .filter(Boolean)
      const updated = await api.updateTenantSafetyPolicy(tenantId, {
        ...policy,
        custom_blocked_words: words,
      })
      setPolicy(updated)
      toast("安全策略已保存", "策略已持久化并立即失效该租户 Auth 缓存")
    } catch (err) {
      toast("保存失败", err instanceof ApiError ? err.message : "请求失败", "error")
    } finally {
      setSaving(false)
    }
  }

  const enabledCount = policy
    ? [
        policy.pii_action !== "disabled",
        policy.prompt_injection_action !== "disabled",
        policy.content_moderation_action !== "disabled",
      ].filter(Boolean).length
    : 0

  return (
    <>
      <PageHeader
        eyebrow="SAFETY LAYER · SAF-01—05"
        title="安全策略"
        desc="按租户配置 PII 脱敏、提示注入防御、内容安全审核与分级拒答模式。"
        actions={
          <div className="flex items-center gap-2">
            <Select value={tenantId} onValueChange={setTenantId}>
              <SelectTrigger className="h-9 w-48 text-xs">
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
            <Button onClick={() => void handleSave()} disabled={saving || !policy}>
              {saving ? "保存中…" : "保存更改"}
            </Button>
          </div>
        }
      />

      {error && (
        <div className="mb-4 rounded-lg border border-destructive/30 bg-destructive-bg px-4 py-3 text-xs text-destructive">
          {error}
        </div>
      )}

      {!policy ? (
        <div className="rounded-xl border border-dashed border-border bg-card py-14 text-center text-xs text-muted-foreground">
          {tenants.length === 0
            ? "暂无租户，请先在「租户与 Key」页面创建租户后再配置安全策略。"
            : "正在加载租户安全策略…"}
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-[260px_1fr]">
          <div className="rounded-xl bg-gradient-to-br from-ink-900 to-ink-700 p-6 text-white">
            <ShieldCheck className="size-9 text-[#7e79f5]" strokeWidth={1.5} />
            <small className="mt-6 block text-[11px] text-[#aeb4c1]">已启用护栏项</small>
            <strong className="block font-mono text-[46px] leading-none">
              {enabledCount}/3
            </strong>
            <p className="mt-2 text-[11px] text-[#9ea5b3]">
              拒答模式：{policy.refusal_mode}
            </p>
          </div>

          <div className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-card shadow-xs">
            {/* PII */}
            <div className="flex flex-wrap items-center gap-3.5 p-4.5">
              <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-info-bg font-mono text-[9px] font-extrabold text-info">
                PII
              </span>
              <div className="min-w-0 flex-1">
                <strong className="block text-xs">中国 PII 敏感信息脱敏（SAF-02）</strong>
                <p className="mt-1 text-[10px] text-muted-foreground">
                  手机号、18 位身份证、Luhn 银行卡、邮箱、IPv4（pseudonymize 支持响应前自动还原）
                </p>
              </div>
              <Select
                value={policy.pii_action}
                onValueChange={(v) =>
                  setPolicy({ ...policy, pii_action: v as SafetyPolicy["pii_action"] })
                }
              >
                <SelectTrigger className="h-8 w-36 text-[11px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="disabled">关闭 (disabled)</SelectItem>
                  <SelectItem value="mask">掩码 (mask)</SelectItem>
                  <SelectItem value="pseudonymize">可逆占位 (pseudonymize)</SelectItem>
                  <SelectItem value="block">阻断 (block)</SelectItem>
                </SelectContent>
              </Select>
            </div>

            {/* Prompt Injection */}
            <div className="flex flex-wrap items-center gap-3.5 p-4.5">
              <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-destructive-bg font-mono text-[9px] font-extrabold text-destructive">
                INJ
              </span>
              <div className="min-w-0 flex-1">
                <strong className="block text-xs">提示注入检测（SAF-03）</strong>
                <p className="mt-1 text-[10px] text-muted-foreground">
                  中英文越狱、指令覆盖、系统提示套取规则打分（当前阈值 {policy.prompt_injection_threshold}）
                </p>
              </div>
              <Input
                type="number"
                step="0.05"
                min="0"
                max="1"
                value={policy.prompt_injection_threshold}
                onChange={(e) =>
                  setPolicy({
                    ...policy,
                    prompt_injection_threshold: Math.min(1, Math.max(0, Number(e.target.value) || 0)),
                  })
                }
                className="h-8 w-20 font-mono text-[11px]"
              />
              <Select
                value={policy.prompt_injection_action}
                onValueChange={(v) =>
                  setPolicy({
                    ...policy,
                    prompt_injection_action: v as SafetyPolicy["prompt_injection_action"],
                  })
                }
              >
                <SelectTrigger className="h-8 w-36 text-[11px]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="disabled">关闭 (disabled)</SelectItem>
                  <SelectItem value="block">阻断 (block)</SelectItem>
                  <SelectItem value="audit_only">仅审计 (audit_only)</SelectItem>
                </SelectContent>
              </Select>
            </div>

            {/* Content Moderation */}
            <div className="space-y-2.5 p-4.5">
              <div className="flex flex-wrap items-center gap-3.5">
                <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-warning-bg font-mono text-[9px] font-extrabold text-warning">
                  MOD
                </span>
                <div className="min-w-0 flex-1">
                  <strong className="block text-xs">内容安全审核（SAF-04）</strong>
                  <p className="mt-1 text-[10px] text-muted-foreground">
                    Pre-call + Post-call 双阶段 Aho-Corasick 敏感词库与可选外部 HTTP Hook
                  </p>
                </div>
                <Select
                  value={policy.content_moderation_action}
                  onValueChange={(v) =>
                    setPolicy({
                      ...policy,
                      content_moderation_action: v as SafetyPolicy["content_moderation_action"],
                    })
                  }
                >
                  <SelectTrigger className="h-8 w-36 text-[11px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="disabled">关闭 (disabled)</SelectItem>
                    <SelectItem value="block">阻断 (block)</SelectItem>
                    <SelectItem value="redact">脱敏替换 (redact)</SelectItem>
                    <SelectItem value="audit_only">仅审计 (audit_only)</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <Input
                value={customWordsInput}
                onChange={(e) => setCustomWordsInput(e.target.value)}
                placeholder="自定义拦截词（英文逗号分隔，如：竞品机密词, 内部代号）"
                className="h-8 text-xs"
              />
            </div>

            {/* Tiered Refusal */}
            <div className="space-y-2.5 p-4.5">
              <div className="flex flex-wrap items-center gap-3.5">
                <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-[#f1edff] font-mono text-[9px] font-extrabold text-[#7d57cc]">
                  REF
                </span>
                <div className="min-w-0 flex-1">
                  <strong className="block text-xs">分级拒答模式（SAF-05）</strong>
                  <p className="mt-1 text-[10px] text-muted-foreground">
                    strict 返回 HTTP 400；chat_compatible 返回 HTTP 200 安全拒答文案（兼容聊天前端）
                  </p>
                </div>
                <Select
                  value={policy.refusal_mode}
                  onValueChange={(v) =>
                    setPolicy({ ...policy, refusal_mode: v as SafetyPolicy["refusal_mode"] })
                  }
                >
                  <SelectTrigger className="h-8 w-40 text-[11px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="strict">严格模式 (HTTP 400)</SelectItem>
                    <SelectItem value="chat_compatible">对话兼容 (HTTP 200)</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <Input
                value={policy.refusal_message}
                onChange={(e) => setPolicy({ ...policy, refusal_message: e.target.value })}
                placeholder="自定义安全拒答文案"
                className="h-8 text-xs"
              />
            </div>
          </div>
        </div>
      )}
    </>
  )
}
