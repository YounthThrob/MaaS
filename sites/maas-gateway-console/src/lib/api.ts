// Typed MaaS Gateway Control-Plane (/admin/v1) API client

const STORAGE_API_BASE = "maas_console_api_base"
const STORAGE_ADMIN_TOKEN = "maas_console_admin_token"
const STORAGE_AUTH_SESSION = "maas_console_auth_session"
const STORAGE_AUTH_USER = "maas_console_auth_user"

export function getApiBase(): string {
  return window.localStorage.getItem(STORAGE_API_BASE) ?? ""
}

export function setApiBase(base: string): void {
  window.localStorage.setItem(STORAGE_API_BASE, base.trim().replace(/\/+$/, ""))
}

export function getAdminToken(): string {
  return (
    window.sessionStorage.getItem(STORAGE_ADMIN_TOKEN) ??
    window.localStorage.getItem(STORAGE_ADMIN_TOKEN) ??
    ""
  )
}

export function setAdminToken(token: string, remember = true): void {
  const clean = token.trim()
  if (remember) {
    window.localStorage.setItem(STORAGE_ADMIN_TOKEN, clean)
    window.sessionStorage.removeItem(STORAGE_ADMIN_TOKEN)
  } else {
    window.sessionStorage.setItem(STORAGE_ADMIN_TOKEN, clean)
    window.localStorage.removeItem(STORAGE_ADMIN_TOKEN)
  }
}

export function isAuthenticated(): boolean {
  return (
    (window.localStorage.getItem(STORAGE_AUTH_SESSION) === "1" ||
      window.sessionStorage.getItem(STORAGE_AUTH_SESSION) === "1") &&
    Boolean(getAdminToken())
  )
}

export function setAuthenticated(remember: boolean, username = "林默"): void {
  const displayName = username.trim() || "林默"
  if (remember) {
    window.localStorage.setItem(STORAGE_AUTH_SESSION, "1")
    window.localStorage.setItem(STORAGE_AUTH_USER, displayName)
    window.sessionStorage.removeItem(STORAGE_AUTH_SESSION)
  } else {
    window.sessionStorage.setItem(STORAGE_AUTH_SESSION, "1")
    window.sessionStorage.setItem(STORAGE_AUTH_USER, displayName)
    window.localStorage.removeItem(STORAGE_AUTH_SESSION)
  }
}

export function getAuthUsername(): string {
  return (
    window.sessionStorage.getItem(STORAGE_AUTH_USER) ??
    window.localStorage.getItem(STORAGE_AUTH_USER) ??
    "林默"
  )
}

export function clearAuth(): void {
  window.localStorage.removeItem(STORAGE_AUTH_SESSION)
  window.sessionStorage.removeItem(STORAGE_AUTH_SESSION)
  window.localStorage.removeItem(STORAGE_ADMIN_TOKEN)
  window.sessionStorage.removeItem(STORAGE_ADMIN_TOKEN)
}

export class ApiError extends Error {
  status: number
  code: string

  constructor(status: number, message: string, code = "api_error") {
    super(message)
    this.status = status
    this.code = code
  }
}

async function request<T>(
  path: string,
  options: RequestInit & { skipAuth?: boolean } = {},
): Promise<T> {
  const { skipAuth, headers: extraHeaders, ...rest } = options
  const url = `${getApiBase()}${path}`
  const headers = new Headers(extraHeaders)
  if (!headers.has("Content-Type") && rest.body) {
    headers.set("Content-Type", "application/json")
  }
  if (!skipAuth) {
    const token = getAdminToken()
    if (token) {
      headers.set("Authorization", `Bearer ${token}`)
    }
  }

  let resp: Response
  try {
    resp = await fetch(url, { ...rest, headers })
  } catch (err) {
    throw new ApiError(
      0,
      err instanceof Error ? `无法连接网关：${err.message}` : "无法连接网关服务",
      "network_error",
    )
  }

  if (resp.status === 204) {
    return undefined as T
  }

  const contentType = resp.headers.get("content-type") ?? ""
  if (!resp.ok) {
    let msg = `请求失败 (HTTP ${resp.status})`
    let code = `http_${resp.status}`
    if (contentType.includes("application/json")) {
      try {
        const body = (await resp.json()) as {
          error?: { message?: string; code?: string }
        }
        if (body.error?.message) msg = body.error.message
        if (body.error?.code) code = body.error.code
      } catch {
        // ignore JSON parse failure
      }
    }
    throw new ApiError(resp.status, msg, code)
  }

  if (contentType.includes("application/json")) {
    return (await resp.json()) as T
  }
  return (await resp.text()) as T
}

// -------- DTOs aligned 1:1 with backend Pydantic schemas --------

export interface ModelCapabilities {
  chat: boolean
  streaming: boolean
  tool_calling: boolean
  json_schema: boolean
  vision: boolean
  reasoning: boolean
}

export type ComplianceLevel = "L1_PUBLIC" | "L2_INTERNAL" | "L3_CONFIDENTIAL"
export type DeploymentType = "private_gpu" | "public_api"
export type HealthStatus = "active" | "degraded" | "disabled"

export interface ModelResponse {
  model_id: string
  provider: string
  upstream_model: string
  api_base: string
  api_key_ref: string | null
  context_window: number
  max_output_tokens: number
  capabilities: ModelCapabilities
  quality_tier: number
  baseline_ttft_ms: number
  input_price_per_1m: string
  output_price_per_1m: string
  currency: string
  deployment_region: string
  deployment_type: DeploymentType
  compliance_level: ComplianceLevel
  health_status: HealthStatus
  created_at: string
  updated_at: string
}

export interface ModelCreatePayload {
  model_id: string
  provider: string
  upstream_model: string
  api_base: string
  api_key_ref?: string | null
  context_window: number
  max_output_tokens: number
  capabilities: ModelCapabilities
  quality_tier: number
  baseline_ttft_ms: number
  input_price_per_1m: string
  output_price_per_1m: string
  currency: string
  deployment_region: string
  deployment_type: DeploymentType
  compliance_level: ComplianceLevel
  health_status?: HealthStatus
}

export interface ModelHealthCheckResult {
  model_id: string
  healthy: boolean
  health_status: HealthStatus
  latency_ms: number | null
  error: string | null
}

export interface PaginatedResponse<T> {
  data: T[]
  next_cursor: string | null
  has_more: boolean
}

export interface TenantResponse {
  id: string
  name: string
  default_compliance_level: ComplianceLevel
  safety_policy: Record<string, unknown>
  status: "active" | "disabled"
  created_at: string
}

export interface CostCenterResponse {
  id: string
  tenant_id: string
  name: string
  monthly_budget: string | null
  current_spend: string
  limit_action: "hard_limit" | "alert_only"
  alert_thresholds: number[]
  created_at: string
}

export interface VirtualKeyResponse {
  id: string
  tenant_id: string
  cost_center_id: string
  name: string | null
  key_prefix: string
  allowed_models: string[]
  max_compliance_level: ComplianceLevel
  rpm_limit: number | null
  tpm_limit: number | null
  key_budget: string | null
  budget_action: "hard_limit" | "alert_only"
  status: "active" | "revoked"
  expires_at: string | null
  created_at: string
}

export interface VirtualKeyIssuedResponse extends VirtualKeyResponse {
  api_key: string
}

export interface SLAWeights {
  cost: number
  latency: number
  quality: number
}

export type RouteSLA = "low_cost" | "low_latency" | "high_quality" | "balanced"

export interface RoutingPolicyConfig {
  sla_weights: Record<RouteSLA, SLAWeights>
  policy_groups: Record<
    string,
    {
      scene?: string | null
      sla?: RouteSLA | null
      compliance?: ComplianceLevel | null
      allowed_models?: string[] | null
    }
  >
}

export interface SafetyPolicy {
  pii_action: "disabled" | "mask" | "pseudonymize" | "block"
  pii_types: ("phone" | "id_card" | "bank_card" | "email" | "ipv4")[]
  prompt_injection_action: "disabled" | "block" | "audit_only"
  prompt_injection_threshold: number
  content_moderation_action: "disabled" | "block" | "redact" | "audit_only"
  content_moderation_categories: ("politics" | "porn" | "violence" | "illegal" | "custom")[]
  custom_blocked_words: string[]
  refusal_mode: "strict" | "chat_compatible"
  refusal_message: string
}

export interface BillingSummaryItem {
  group_key: string
  currency: string
  request_count: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  total_cost: string
}

export interface BillingSummaryResponse {
  group_by: "tenant" | "cost_center" | "model"
  data: BillingSummaryItem[]
}

export interface BillingLedgerItem {
  id: string
  trace_id: string
  tenant_id: string
  cost_center_id: string
  key_id: string
  model_id: string
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  input_cost: string
  output_cost: string
  total_cost: string
  currency: string
  is_estimated: boolean
  created_at: string
}

export interface RequestTraceRecord {
  trace_id: string
  tenant_id: string
  key_id: string
  requested_model: string
  selected_model: string | null
  route_reason: Record<string, unknown> | null
  fallback_used: boolean
  fallback_attempts: Record<string, unknown>[]
  safety_events: Record<string, unknown>[]
  gateway_overhead_ms: number
  ttft_ms: number | null
  tpot_ms: number | null
  total_latency_ms: number
  prompt_tokens: number
  completion_tokens: number
  status_code: number
  error_type: string | null
  created_at: string
}

export interface AdminUserResponse {
  id: string
  username: string
  display_name: string
  role: string
  status: string
  last_login_at: string | null
  created_at: string
}

export interface AdminLoginResponse {
  access_token: string
  token_type: "bearer"
  expires_at: string
  expires_in: number
  user: AdminUserResponse
}

export interface StatsOverviewResponse {
  total_requests: number
  error_requests: number
  error_rate: number
  fallback_requests: number
  fallback_rate: number
  avg_gateway_overhead_ms: number
  avg_ttft_ms: number | null
  avg_tpot_ms: number | null
  avg_total_latency_ms: number
  total_prompt_tokens: number
  total_completion_tokens: number
}

// -------- Endpoint wrappers --------

export const api = {
  checkHealth: () => request<{ status: string }>("/health", { skipAuth: true }),
  checkReadiness: () =>
    request<{ status: string; database: string }>("/health/ready", { skipAuth: true }),

  // Admin Console Auth
  login: (payload: { username: string; password: string; remember_me: boolean }) =>
    request<AdminLoginResponse>("/admin/v1/auth/login", {
      method: "POST",
      body: JSON.stringify(payload),
      skipAuth: true,
    }),
  logout: () =>
    request<void>("/admin/v1/auth/logout", {
      method: "POST",
    }),
  getMe: () => request<AdminUserResponse>("/admin/v1/auth/me"),
  changePassword: (payload: { current_password: string; new_password: string }) =>
    request<void>("/admin/v1/auth/change-password", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Models
  listModels: (limit = 100) =>
    request<PaginatedResponse<ModelResponse>>(`/admin/v1/models?limit=${limit}`),
  createModel: (payload: ModelCreatePayload) =>
    request<ModelResponse>("/admin/v1/models", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteModel: (modelId: string) =>
    request<void>(`/admin/v1/models/${encodeURIComponent(modelId)}`, {
      method: "DELETE",
    }),
  healthcheckModel: (modelId: string) =>
    request<ModelHealthCheckResult>(
      `/admin/v1/models/${encodeURIComponent(modelId)}/healthcheck`,
      { method: "POST" },
    ),

  // Tenants & Cost Centers & Keys
  listTenants: (limit = 100) =>
    request<PaginatedResponse<TenantResponse>>(`/admin/v1/tenants?limit=${limit}`),
  createTenant: (payload: {
    name: string
    default_compliance_level: ComplianceLevel
  }) =>
    request<TenantResponse>("/admin/v1/tenants", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listCostCenters: (limit = 100) =>
    request<PaginatedResponse<CostCenterResponse>>(`/admin/v1/cost-centers?limit=${limit}`),
  createCostCenter: (payload: {
    tenant_id: string
    name: string
    monthly_budget?: string | null
    limit_action: "hard_limit" | "alert_only"
  }) =>
    request<CostCenterResponse>("/admin/v1/cost-centers", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listKeys: (limit = 100) =>
    request<PaginatedResponse<VirtualKeyResponse>>(`/admin/v1/keys?limit=${limit}`),
  issueKey: (payload: {
    tenant_id: string
    cost_center_id: string
    name?: string | null
    allowed_models: string[]
    max_compliance_level?: ComplianceLevel
    rpm_limit?: number | null
    tpm_limit?: number | null
  }) =>
    request<VirtualKeyIssuedResponse>("/admin/v1/keys", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  revokeKey: (keyId: string) =>
    request<VirtualKeyResponse>(`/admin/v1/keys/${encodeURIComponent(keyId)}/revoke`, {
      method: "POST",
    }),

  // Routing Policy
  getRoutingPolicy: () => request<RoutingPolicyConfig>("/admin/v1/policies/routing"),
  updateRoutingPolicy: (payload: RoutingPolicyConfig) =>
    request<RoutingPolicyConfig>("/admin/v1/policies/routing", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  // Safety Policy
  getTenantSafetyPolicy: (tenantId: string) =>
    request<SafetyPolicy>(
      `/admin/v1/tenants/${encodeURIComponent(tenantId)}/safety-policy`,
    ),
  updateTenantSafetyPolicy: (tenantId: string, payload: SafetyPolicy) =>
    request<SafetyPolicy>(
      `/admin/v1/tenants/${encodeURIComponent(tenantId)}/safety-policy`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      },
    ),

  // Billing
  getBillingSummary: (groupBy: "tenant" | "cost_center" | "model" = "model") =>
    request<BillingSummaryResponse>(`/admin/v1/billing/summary?group_by=${groupBy}`),
  listBillingLedger: (limit = 50) =>
    request<PaginatedResponse<BillingLedgerItem>>(`/admin/v1/billing/ledger?limit=${limit}`),
  exportBillingCsv: () => request<string>("/admin/v1/billing/export?format=csv"),

  // Observability
  getStatsOverview: () => request<StatsOverviewResponse>("/admin/v1/stats/overview"),
  listTraces: (params: {
    limit?: number
    selected_model?: string
    status_code?: number
    tenant_id?: string
  } = {}) => {
    const q = new URLSearchParams()
    if (params.limit) q.set("limit", String(params.limit))
    if (params.selected_model) q.set("selected_model", params.selected_model)
    if (params.status_code) q.set("status_code", String(params.status_code))
    if (params.tenant_id) q.set("tenant_id", params.tenant_id)
    const qs = q.toString()
    return request<PaginatedResponse<RequestTraceRecord>>(
      `/admin/v1/traces${qs ? `?${qs}` : ""}`,
    )
  },
  getTrace: (traceId: string) =>
    request<RequestTraceRecord>(`/admin/v1/traces/${encodeURIComponent(traceId)}`),
}
