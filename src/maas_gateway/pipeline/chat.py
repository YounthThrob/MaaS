"""Chat completion request orchestration pipeline (GW-03, ADP-01, PRD §5.1)."""

import json
from dataclasses import dataclass

import httpx

from maas_gateway.core.errors import (
    ModelNotAllowedError,
    ModelNotFoundError,
    ModelUnavailableError,
    StreamingNotSupportedError,
    UpstreamBadRequestError,
    UpstreamError,
    UpstreamTimeoutError,
)
from maas_gateway.core.logging import get_logger
from maas_gateway.core.security import SecretRefError, resolve_secret_ref
from maas_gateway.modules.adapters import (
    AdapterService,
    ChatCompletionRequest,
    ChatCompletionResponse,
)
from maas_gateway.modules.gateway import AuthContext
from maas_gateway.modules.registry import DeploymentType, HealthStatus, ModelRecord, RegistryService

_MAX_UPSTREAM_MSG_LEN = 500


@dataclass(frozen=True)
class ChatPipelineResult:
    """Completed non-streaming chat response paired with standard X-Maas-* headers."""

    response: ChatCompletionResponse
    headers: dict[str, str]


def _extract_safe_upstream_bad_request_message(resp: httpx.Response) -> str:
    """Extract a bounded, safe English error message from an upstream 400/422 response."""
    try:
        payload = resp.json()
    except ValueError:
        return "Upstream rejected the request parameters"

    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            msg = err.get("message")
            if isinstance(msg, str) and msg.strip():
                return msg.strip()[:_MAX_UPSTREAM_MSG_LEN]
        detail = payload.get("detail")
        if isinstance(detail, str) and detail.strip():
            return detail.strip()[:_MAX_UPSTREAM_MSG_LEN]
    return "Upstream rejected the request parameters"


class ChatPipeline:
    """Orchestrates explicit model validation, adapter translation, and async upstream calls."""

    def __init__(
        self,
        registry: RegistryService,
        adapters: AdapterService,
        http_client: httpx.AsyncClient,
    ) -> None:
        self._registry = registry
        self._adapters = adapters
        self._http_client = http_client
        self._logger = get_logger("maas_gateway.pipeline.chat")

    def _resolve_upstream_api_key(self, model: ModelRecord) -> str | None:
        if not model.api_key_ref:
            return None
        try:
            return resolve_secret_ref(model.api_key_ref)
        except SecretRefError as exc:
            if model.deployment_type is DeploymentType.PRIVATE_GPU:
                return None
            self._logger.error(
                "upstream_secret_ref_missing",
                model_id=model.model_id,
                api_key_ref=model.api_key_ref,
            )
            raise UpstreamError("Upstream service credentials are not configured") from exc

    async def complete(
        self,
        request: ChatCompletionRequest,
        auth: AuthContext,
    ) -> ChatPipelineResult:
        """Execute non-streaming chat completion for an authenticated virtual key."""
        if request.stream:
            raise StreamingNotSupportedError(
                "Streaming mode is not supported in this gateway version"
            )

        model = self._registry.get_model(request.model)
        if model is None:
            raise ModelNotFoundError(f"Model '{request.model}' not found")

        if "*" not in auth.allowed_models and model.model_id not in auth.allowed_models:
            raise ModelNotAllowedError(f"Model '{model.model_id}' is not allowed for this API key")

        if model.health_status is HealthStatus.DISABLED:
            raise ModelUnavailableError(f"Model '{model.model_id}' is currently unavailable")

        adapter = self._adapters.get_adapter(model.provider.value)
        api_key = self._resolve_upstream_api_key(model)
        upstream_req = adapter.build_request(request, model, api_key)

        try:
            resp = await self._http_client.request(
                upstream_req.method,
                upstream_req.url,
                headers=upstream_req.headers,
                json=upstream_req.json_body,
            )
        except httpx.TimeoutException as exc:
            self._logger.warning("upstream_timeout", model_id=model.model_id)
            raise UpstreamTimeoutError("Upstream inference request timed out") from exc
        except httpx.HTTPError as exc:
            self._logger.warning(
                "upstream_http_error",
                model_id=model.model_id,
                exc_type=type(exc).__name__,
            )
            raise UpstreamError("Upstream inference request failed") from exc

        if resp.status_code in {400, 422}:
            safe_msg = _extract_safe_upstream_bad_request_message(resp)
            self._logger.warning(
                "upstream_bad_request",
                model_id=model.model_id,
                status_code=resp.status_code,
            )
            raise UpstreamBadRequestError(safe_msg)

        if resp.status_code >= 400:
            self._logger.warning(
                "upstream_error_status",
                model_id=model.model_id,
                status_code=resp.status_code,
            )
            raise UpstreamError(f"Upstream inference service returned HTTP {resp.status_code}")

        try:
            raw_body = resp.json()
        except ValueError as exc:
            self._logger.warning("upstream_invalid_json", model_id=model.model_id)
            raise UpstreamError("Upstream returned invalid JSON") from exc

        if not isinstance(raw_body, dict):
            raise UpstreamError("Upstream returned unexpected response format")

        chat_response = adapter.parse_response(raw_body, model)
        route_reason = json.dumps(
            {"strategy": "explicit", "selected": model.model_id},
            separators=(",", ":"),
        )
        headers = {
            "X-Maas-Model-Used": model.model_id,
            "X-Maas-Route-Reason": route_reason,
            "X-Maas-Fallback-Used": "false",
        }
        return ChatPipelineResult(response=chat_response, headers=headers)
