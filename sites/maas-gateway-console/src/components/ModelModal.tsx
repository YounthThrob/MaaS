import { useState } from "react"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Button } from "@/components/ui/button"
import { Eyebrow } from "@/components/presentational"
import { cn } from "cn"
import {
  api,
  ApiError,
  type ComplianceLevel,
  type DeploymentType,
  type ModelCapabilities,
} from "@/lib/api"
import { useUI } from "@/lib/ui-context"

const CAPABILITY_ITEMS: { key: keyof ModelCapabilities; label: string }[] = [
  { key: "chat", label: "Chat" },
  { key: "streaming", label: "Streaming" },
  { key: "tool_calling", label: "Tool Calling" },
  { key: "json_schema", label: "JSON Schema" },
  { key: "vision", label: "Vision" },
  { key: "reasoning", label: "Reasoning" },
]

export function ModelModal() {
  const { modelOpen, closeModel, toast, notifyDataChanged } = useUI()
  const [submitting, setSubmitting] = useState(false)
  const [modelId, setModelId] = useState("deepseek-chat")
  const [provider, setProvider] = useState("deepseek")
  const [upstreamModel, setUpstreamModel] = useState("deepseek-chat")
  const [apiBase, setApiBase] = useState("https://api.deepseek.com/v1")
  const [apiKeyRef, setApiKeyRef] = useState("DEEPSEEK_API_KEY")
  const [deployType, setDeployType] = useState<DeploymentType>("public_api")
  const [region, setRegion] = useState("cn-beijing-cloud")
  const [compliance, setCompliance] = useState<ComplianceLevel>("L1_PUBLIC")
  const [contextWindow, setContextWindow] = useState("65536")
  const [maxOutput, setMaxOutput] = useState("8192")
  const [qualityTier, setQualityTier] = useState("5")
  const [baselineTtft, setBaselineTtft] = useState("600")
  const [inputPrice, setInputPrice] = useState("1.00000000")
  const [outputPrice, setOutputPrice] = useState("2.00000000")
  const [caps, setCaps] = useState<ModelCapabilities>({
    chat: true,
    streaming: true,
    tool_calling: true,
    json_schema: true,
    vision: false,
    reasoning: false,
  })

  function toggleCap(key: keyof ModelCapabilities) {
    setCaps((prev) => ({ ...prev, [key]: !prev[key] }))
  }

  async function handleSubmit() {
    if (!modelId.trim() || !upstreamModel.trim() || !apiBase.trim()) {
      toast("参数不完整", "请填写模型 ID、上游模型名和 API Base", "error")
      return
    }
    setSubmitting(true)
    try {
      await api.createModel({
        model_id: modelId.trim(),
        provider,
        upstream_model: upstreamModel.trim(),
        api_base: apiBase.trim(),
        api_key_ref: apiKeyRef.trim() || null,
        context_window: Number(contextWindow) || 8192,
        max_output_tokens: Number(maxOutput) || 4096,
        capabilities: caps,
        quality_tier: Math.min(5, Math.max(1, Number(qualityTier) || 3)),
        baseline_ttft_ms: Math.max(1, Number(baselineTtft) || 500),
        input_price_per_1m: inputPrice.trim() || "0",
        output_price_per_1m: outputPrice.trim() || "0",
        currency: "CNY",
        deployment_region: region.trim() || "default",
        deployment_type: deployType,
        compliance_level: compliance,
        health_status: "active",
      })
      notifyDataChanged()
      closeModel()
      try {
        const probe = await api.healthcheckModel(modelId.trim())
        notifyDataChanged()
        toast(
          "模型已注册",
          probe.healthy
            ? `${modelId.trim()} 注册成功且健康检查通过`
            : `${modelId.trim()} 已注册，但探测状态为 ${probe.health_status}`,
          probe.healthy ? "success" : "error",
        )
      } catch {
        toast("模型已注册", `${modelId.trim()} 已写入注册表`)
      }
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "注册模型失败"
      toast("注册失败", msg, "error")
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog
      open={modelOpen}
      onOpenChange={(open) => (open ? undefined : closeModel())}
    >
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-[660px]">
        <DialogHeader>
          <Eyebrow>REG-01 / REG-04</Eyebrow>
          <DialogTitle className="text-xl">注册新模型</DialogTitle>
          <DialogDescription className="sr-only">
            填写模型接入信息并执行连通性与健康检查
          </DialogDescription>
        </DialogHeader>

        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
          <div className="space-y-1.5">
            <Label className="text-xs text-muted-foreground">对外模型 ID (model_id)</Label>
            <Input value={modelId} onChange={(e) => setModelId(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs text-muted-foreground">Provider</Label>
            <Select value={provider} onValueChange={setProvider}>
              <SelectTrigger className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="vllm">vLLM</SelectItem>
                <SelectItem value="sglang">SGLang</SelectItem>
                <SelectItem value="deepseek">DeepSeek</SelectItem>
                <SelectItem value="openai">OpenAI</SelectItem>
                <SelectItem value="anthropic">Anthropic</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs text-muted-foreground">上游模型名 (upstream_model)</Label>
            <Input
              value={upstreamModel}
              onChange={(e) => setUpstreamModel(e.target.value)}
              className="font-mono text-xs"
            />
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs text-muted-foreground">密钥环境变量名 (api_key_ref)</Label>
            <Input
              value={apiKeyRef}
              onChange={(e) => setApiKeyRef(e.target.value)}
              placeholder="如 DEEPSEEK_API_KEY（禁止填明文密钥）"
              className="font-mono text-xs"
            />
          </div>
          <div className="space-y-1.5 sm:col-span-2">
            <Label className="text-xs text-muted-foreground">API Base</Label>
            <Input
              value={apiBase}
              onChange={(e) => setApiBase(e.target.value)}
              className="font-mono text-xs"
            />
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs text-muted-foreground">部署类型</Label>
            <Select
              value={deployType}
              onValueChange={(v) => setDeployType(v as DeploymentType)}
            >
              <SelectTrigger className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="private_gpu">私有 GPU (private_gpu)</SelectItem>
                <SelectItem value="public_api">公有云 API (public_api)</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs text-muted-foreground">合规等级</Label>
            <Select
              value={compliance}
              onValueChange={(v) => setCompliance(v as ComplianceLevel)}
            >
              <SelectTrigger className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="L3_CONFIDENTIAL">L3_CONFIDENTIAL</SelectItem>
                <SelectItem value="L2_INTERNAL">L2_INTERNAL</SelectItem>
                <SelectItem value="L1_PUBLIC">L1_PUBLIC</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs text-muted-foreground">部署区域</Label>
            <Input value={region} onChange={(e) => setRegion(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs text-muted-foreground">质量档位 (1-5) / 基线 TTFT (ms)</Label>
            <div className="grid grid-cols-2 gap-2">
              <Input
                type="number"
                min={1}
                max={5}
                value={qualityTier}
                onChange={(e) => setQualityTier(e.target.value)}
              />
              <Input
                type="number"
                min={1}
                value={baselineTtft}
                onChange={(e) => setBaselineTtft(e.target.value)}
              />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs text-muted-foreground">上下文窗口 / 最大输出</Label>
            <div className="grid grid-cols-2 gap-2">
              <Input
                type="number"
                value={contextWindow}
                onChange={(e) => setContextWindow(e.target.value)}
              />
              <Input
                type="number"
                value={maxOutput}
                onChange={(e) => setMaxOutput(e.target.value)}
              />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs text-muted-foreground">输入/输出单价 (CNY / 1M)</Label>
            <div className="grid grid-cols-2 gap-2">
              <Input value={inputPrice} onChange={(e) => setInputPrice(e.target.value)} />
              <Input value={outputPrice} onChange={(e) => setOutputPrice(e.target.value)} />
            </div>
          </div>
        </div>

        <div>
          <Label className="mb-2 block text-xs text-muted-foreground">模型能力</Label>
          <div className="flex flex-wrap gap-2">
            {CAPABILITY_ITEMS.map(({ key, label }) => {
              const active = caps[key]
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => toggleCap(key)}
                  className={cn(
                    "cursor-pointer rounded-md border px-2.5 py-1.5 text-[11px] transition-colors",
                    active
                      ? "border-primary/40 bg-accent text-accent-foreground"
                      : "border-border text-muted-foreground hover:border-input",
                  )}
                >
                  {label}
                </button>
              )
            })}
          </div>
        </div>

        <div className="flex justify-end gap-2 border-t border-border pt-4">
          <Button variant="outline" onClick={closeModel} disabled={submitting}>
            取消
          </Button>
          <Button onClick={handleSubmit} disabled={submitting}>
            {submitting ? "提交中…" : "注册并健康检查"}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
