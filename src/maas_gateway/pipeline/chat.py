"""Chat completion request orchestration pipeline (GW-03, ADP-01, ADP-06, PRD §5.1)."""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from uuid import uuid4

import httpx

from maas_gateway.core.errors import (
    MaasError,
    SafetyViolationError,
    StreamingNotSupportedError,
    UpstreamBadRequestError,
    UpstreamError,
    UpstreamTimeoutError,
)
from maas_gateway.core.logging import get_logger
from maas_gateway.core.security import SecretRefError, resolve_secret_ref
from maas_gateway.modules.adapters import (
    AdapterContext,
    AdapterService,
    ChatCompletionRequest,
    ChatCompletionResponse,
    StreamUsageSummary,
    UsageInfo,
)
from maas_gateway.modules.adapters.streaming import (
    encode_sse_error,
    estimate_prompt_tokens,
    estimate_tokens_from_char_count,
    iter_sse_frames,
)
from maas_gateway.modules.billing import BillingService, UsageRecordInput
from maas_gateway.modules.gateway import (
    AuthContext,
    GatewayService,
    RateLimitReservation,
    estimate_text_tokens,
)
from maas_gateway.modules.observability import (
    ObservabilityService,
    RequestTraceInput,
    compute_tpot_ms,
)
from maas_gateway.modules.registry import DeploymentType, ModelRecord, RegistryService
from maas_gateway.modules.router import (
    FallbackAttempt,
    RouteDecision,
    RouteIntent,
    RouteReason,
    RouterService,
    parse_route_intent,
)
from maas_gateway.modules.safety import (
    RefusalMode,
    SafetyContext,
    SafetyEvent,
    SafetyPolicy,
    SafetyService,
    build_refusal_completion,
    iter_refusal_sse_frames,
    restore_sse_frame_pii,
    summarize_safety_action,
)

_MAX_UPSTREAM_MSG_LEN = 500


@dataclass(frozen=True)
class ChatPipelineResult:
    """Completed non-streaming chat response paired with standard X-Maas-* headers."""

    response: ChatCompletionResponse
    headers: dict[str, str]
    fallback_used: bool = False
    fallback_attempts: tuple[FallbackAttempt, ...] = ()


@dataclass(frozen=True)
class ChatStreamResult:
    """Streaming chat response handle paired with SSE + X-Maas-* headers."""

    stream: AsyncIterator[str]
    headers: dict[str, str]
    close: Callable[[], Awaitable[None]]
    fallback_used: bool = False
    fallback_attempts: tuple[FallbackAttempt, ...] = ()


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


def _is_retryable_upstream_status(status_code: int) -> bool:
    return status_code == 429 or status_code >= 500


def _with_selected_model(decision: RouteDecision, model: ModelRecord) -> RouteDecision:
    if decision.selected_model.model_id == model.model_id:
        return decision
    updated_reason = RouteReason(
        strategy=decision.reason.strategy,
        selected=model.model_id,
        compliance=decision.reason.compliance,
        scene=decision.reason.scene,
        sla=decision.reason.sla,
        candidates=decision.reason.candidates,
        filtered_out=decision.reason.filtered_out,
        fallback_chain=decision.reason.fallback_chain,
        score=decision.reason.score,
    )
    return RouteDecision(
        selected_model=model,
        candidates=decision.candidates,
        reason=updated_reason,
        effective_scene=decision.effective_scene,
        effective_sla=decision.effective_sla,
        effective_compliance=decision.effective_compliance,
    )


def _build_maas_headers(decision: RouteDecision, *, fallback_used: bool = False) -> dict[str, str]:
    return {
        "X-Maas-Model-Used": decision.selected_model.model_id,
        "X-Maas-Route-Reason": decision.reason.to_header_json(),
        "X-Maas-Fallback-Used": "true" if fallback_used else "false",
    }


class ChatPipeline:
    """Orchestrates routing, adapter translation, rate limiting, and async upstream calls."""

    def __init__(
        self,
        registry: RegistryService,
        adapters: AdapterService,
        http_client: httpx.AsyncClient,
        *,
        router: RouterService | None = None,
        gateway: GatewayService | None = None,
        billing: BillingService | None = None,
        observability: ObservabilityService | None = None,
        safety: SafetyService | None = None,
        stream_read_timeout: float = 120.0,
        max_fallback_retries: int = 2,
        on_stream_complete: Callable[[StreamUsageSummary], None] | None = None,
    ) -> None:
        self._registry = registry
        self._router = router or RouterService(registry)
        self._adapters = adapters
        self._http_client = http_client
        self._gateway = gateway
        self._billing = billing
        self._observability = observability
        self._safety = safety
        self._stream_read_timeout = stream_read_timeout
        self._max_fallback_retries = max(0, max_fallback_retries)
        self._on_stream_complete = on_stream_complete
        self._logger = get_logger("maas_gateway.pipeline.chat")

    async def _run_pre_call_safety(
        self,
        request: ChatCompletionRequest,
        auth: AuthContext,
        *,
        trace_id: str,
        req_start: float,
    ) -> tuple[
        ChatCompletionRequest,
        SafetyPolicy,
        SafetyContext,
        list[SafetyEvent],
        bool,
    ]:
        if self._safety is None:
            return request, SafetyPolicy(), SafetyContext(), [], False
        policy = self._safety.parse_policy(auth.safety_policy)
        pre_res = await self._safety.run_pre_call(request.messages, policy)
        events = list(pre_res.events)
        if pre_res.blocked:
            elapsed_ms = round((time.perf_counter() - req_start) * 1000, 3)
            is_chat_compat = policy.refusal_mode is RefusalMode.CHAT_COMPATIBLE
            if self._observability is not None:
                self._observability.enqueue_trace(
                    RequestTraceInput(
                        trace_id=trace_id,
                        tenant_id=auth.tenant_id,
                        key_id=auth.key_id,
                        requested_model=request.model,
                        selected_model=None,
                        safety_events=[e.model_dump(mode="json") for e in events],
                        gateway_overhead_ms=elapsed_ms,
                        total_latency_ms=elapsed_ms,
                        status_code=200 if is_chat_compat else 400,
                        error_type=None if is_chat_compat else "safety_policy_violation",
                    )
                )
            if not is_chat_compat:
                raise SafetyViolationError(
                    pre_res.block_reason or "Request blocked by safety policy"
                )
            return request, policy, pre_res.context, events, True
        effective_request = (
            request.model_copy(update={"messages": pre_res.messages})
            if pre_res.messages is not request.messages
            else request
        )
        return effective_request, policy, pre_res.context, events, False

    def _route_request(
        self,
        request: ChatCompletionRequest,
        auth: AuthContext,
        *,
        scene: str | None = None,
        route_intent: RouteIntent | None = None,
    ) -> RouteDecision:
        intent = route_intent if route_intent is not None else parse_route_intent(scene=scene)
        estimated_tokens = estimate_prompt_tokens(request.messages)
        return self._router.route(
            request,
            auth,
            intent,
            estimated_input_tokens=estimated_tokens,
        )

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

    def _raise_for_upstream_status(self, resp: httpx.Response, model_id: str) -> None:
        if resp.status_code in {400, 422}:
            safe_msg = _extract_safe_upstream_bad_request_message(resp)
            self._logger.warning(
                "upstream_bad_request",
                model_id=model_id,
                status_code=resp.status_code,
            )
            raise UpstreamBadRequestError(safe_msg)

        if resp.status_code >= 400:
            self._logger.warning(
                "upstream_error_status",
                model_id=model_id,
                status_code=resp.status_code,
            )
            raise UpstreamError(f"Upstream inference service returned HTTP {resp.status_code}")

    async def _reserve_rate_limit(
        self,
        request: ChatCompletionRequest,
        auth: AuthContext,
    ) -> RateLimitReservation | None:
        if self._gateway is None:
            return None
        extra_tools = getattr(request, "tools", None)
        tools = extra_tools if isinstance(extra_tools, list) else None
        return await self._gateway.check_and_reserve_rate_limit(
            auth,
            messages=request.messages,
            tools=tools,
        )

    async def complete(
        self,
        request: ChatCompletionRequest,
        auth: AuthContext,
        *,
        scene: str | None = None,
        route_intent: RouteIntent | None = None,
        trace_id: str | None = None,
    ) -> ChatPipelineResult:
        """Execute non-streaming chat completion for an authenticated virtual key."""
        req_start = time.perf_counter()
        resolved_trace_id = trace_id or uuid4().hex
        if request.stream:
            raise StreamingNotSupportedError(
                "Use stream_complete() for streaming chat completion requests"
            )
        (
            request,
            safety_policy,
            safety_context,
            safety_events,
            pre_blocked,
        ) = await self._run_pre_call_safety(
            request,
            auth,
            trace_id=resolved_trace_id,
            req_start=req_start,
        )
        if pre_blocked:
            return ChatPipelineResult(
                response=build_refusal_completion(
                    request.model,
                    safety_policy.refusal_message,
                    trace_id=resolved_trace_id,
                ),
                headers={"X-Maas-Safety-Action": "blocked"},
            )
        post_blocked = False
        decision = self._route_request(request, auth, scene=scene, route_intent=route_intent)
        if self._billing is not None:
            await self._billing.check_budget(auth)

        reservation = await self._reserve_rate_limit(request, auth)
        candidates = decision.candidates[: 1 + self._max_fallback_retries]
        attempts: list[FallbackAttempt] = []
        last_error: Exception | None = None
        selected_model = decision.selected_model
        chat_response: ChatCompletionResponse | None = None
        gateway_overhead_ms = round((time.perf_counter() - req_start) * 1000, 3)
        llm_elapsed_ms = 0.0

        try:
            for idx, candidate in enumerate(candidates):
                adapter_ctx = AdapterContext(
                    scene=decision.effective_scene,
                    tool_fallback_mode=self._adapters.default_tool_fallback_mode,
                )
                adapter = self._adapters.resolve_adapter(candidate)
                api_key = self._resolve_upstream_api_key(candidate)
                upstream_req = adapter.build_request(
                    request,
                    candidate,
                    api_key,
                    context=adapter_ctx,
                )

                upstream_start = time.perf_counter()
                try:
                    resp = await self._http_client.request(
                        upstream_req.method,
                        upstream_req.url,
                        headers=upstream_req.headers,
                        json=upstream_req.json_body,
                    )
                except httpx.TimeoutException as exc:
                    elapsed_ms = max(0, int((time.perf_counter() - upstream_start) * 1000))
                    self._logger.warning("upstream_timeout", model_id=candidate.model_id)
                    attempts.append(
                        FallbackAttempt(
                            model_id=candidate.model_id,
                            error_code="upstream_timeout",
                            status_code=504,
                            latency_ms=elapsed_ms,
                        )
                    )
                    last_error = UpstreamTimeoutError("Upstream inference request timed out")
                    last_error.__cause__ = exc
                    if idx + 1 < len(candidates):
                        continue
                    raise last_error from exc
                except httpx.HTTPError as exc:
                    elapsed_ms = max(0, int((time.perf_counter() - upstream_start) * 1000))
                    self._logger.warning(
                        "upstream_http_error",
                        model_id=candidate.model_id,
                        exc_type=type(exc).__name__,
                    )
                    attempts.append(
                        FallbackAttempt(
                            model_id=candidate.model_id,
                            error_code="upstream_error",
                            status_code=502,
                            latency_ms=elapsed_ms,
                        )
                    )
                    last_error = UpstreamError("Upstream inference request failed")
                    last_error.__cause__ = exc
                    if idx + 1 < len(candidates):
                        continue
                    raise last_error from exc

                if _is_retryable_upstream_status(resp.status_code):
                    elapsed_ms = max(0, int((time.perf_counter() - upstream_start) * 1000))
                    self._logger.warning(
                        "upstream_error_status",
                        model_id=candidate.model_id,
                        status_code=resp.status_code,
                    )
                    attempts.append(
                        FallbackAttempt(
                            model_id=candidate.model_id,
                            error_code=f"upstream_http_{resp.status_code}",
                            status_code=resp.status_code,
                            latency_ms=elapsed_ms,
                        )
                    )
                    last_error = UpstreamError(
                        f"Upstream inference service returned HTTP {resp.status_code}"
                    )
                    if idx + 1 < len(candidates):
                        continue
                    raise last_error

                self._raise_for_upstream_status(resp, candidate.model_id)
                llm_elapsed_ms = round((time.perf_counter() - upstream_start) * 1000, 3)
                self._router.record_ttft(candidate.model_id, llm_elapsed_ms)

                try:
                    raw_body = resp.json()
                except ValueError as exc:
                    self._logger.warning("upstream_invalid_json", model_id=candidate.model_id)
                    raise UpstreamError("Upstream returned invalid JSON") from exc

                if not isinstance(raw_body, dict):
                    raise UpstreamError("Upstream returned unexpected response format")

                chat_response = adapter.parse_response(
                    raw_body,
                    candidate,
                    context=adapter_ctx,
                    request=request,
                )
                if self._safety is not None:
                    for choice in chat_response.choices:
                        if isinstance(choice.message.content, str):
                            post_res = await self._safety.run_post_call(
                                choice.message.content,
                                safety_policy,
                                safety_context,
                            )
                            safety_events.extend(post_res.events)
                            if post_res.blocked:
                                if safety_policy.refusal_mode is RefusalMode.CHAT_COMPATIBLE:
                                    post_blocked = True
                                    choice.message.content = safety_policy.refusal_message
                                    choice.finish_reason = "content_filter"
                                    continue
                                raise SafetyViolationError(
                                    post_res.block_reason or "Response blocked by safety policy"
                                )
                            choice.message.content = post_res.text
                selected_model = candidate
                break

            if chat_response is None:
                raise last_error or UpstreamError("Upstream inference request failed")
        except Exception as exc:
            if self._gateway is not None:
                await self._gateway.release_token_reservation(reservation)
            if self._observability is not None:
                status_code = exc.http_status if isinstance(exc, MaasError) else 500
                error_code = exc.code if isinstance(exc, MaasError) else type(exc).__name__
                self._observability.enqueue_trace(
                    RequestTraceInput(
                        trace_id=resolved_trace_id,
                        tenant_id=auth.tenant_id,
                        key_id=auth.key_id,
                        requested_model=request.model,
                        selected_model=selected_model.model_id,
                        route_reason=decision.reason.model_dump(exclude_none=True),
                        fallback_used=len(attempts) > 0,
                        fallback_attempts=[a.model_dump() for a in attempts],
                        safety_events=[e.model_dump(mode="json") for e in safety_events],
                        gateway_overhead_ms=gateway_overhead_ms,
                        total_latency_ms=round((time.perf_counter() - req_start) * 1000, 3),
                        status_code=status_code,
                        error_type=error_code,
                    )
                )
            raise

        if chat_response.usage is not None:
            prompt_tokens = chat_response.usage.prompt_tokens
            completion_tokens = chat_response.usage.completion_tokens
            total_tokens = chat_response.usage.total_tokens
            is_estimated = False
        else:
            output_text = "".join(
                choice.message.content
                for choice in chat_response.choices
                if isinstance(choice.message.content, str)
            )
            prompt_tokens = estimate_prompt_tokens(request.messages)
            completion_tokens = estimate_text_tokens(output_text)
            total_tokens = prompt_tokens + completion_tokens
            is_estimated = True

        if self._gateway is not None and reservation is not None:
            await self._gateway.record_token_usage(
                reservation,
                actual_total_tokens=total_tokens,
            )

        if self._billing is not None:
            self._billing.enqueue_usage(
                UsageRecordInput(
                    trace_id=trace_id or uuid4().hex,
                    tenant_id=auth.tenant_id,
                    cost_center_id=auth.cost_center_id,
                    key_id=auth.key_id,
                    model_id=selected_model.model_id,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    input_price_per_1m=selected_model.input_price_per_1m,
                    output_price_per_1m=selected_model.output_price_per_1m,
                    currency=selected_model.currency,
                    is_estimated=is_estimated,
                    cost_center_monthly_budget=auth.cost_center_monthly_budget,
                    cost_center_alert_thresholds=auth.cost_center_alert_thresholds,
                )
            )

        fallback_used = len(attempts) > 0
        final_decision = _with_selected_model(decision, selected_model)
        if self._observability is not None:
            total_latency_ms = round((time.perf_counter() - req_start) * 1000, 3)
            self._observability.enqueue_trace(
                RequestTraceInput(
                    trace_id=resolved_trace_id,
                    tenant_id=auth.tenant_id,
                    key_id=auth.key_id,
                    requested_model=request.model,
                    selected_model=selected_model.model_id,
                    route_reason=final_decision.reason.model_dump(exclude_none=True),
                    fallback_used=fallback_used,
                    fallback_attempts=[a.model_dump() for a in attempts],
                    safety_events=[e.model_dump(mode="json") for e in safety_events],
                    gateway_overhead_ms=gateway_overhead_ms,
                    ttft_ms=llm_elapsed_ms,
                    tpot_ms=compute_tpot_ms(
                        total_llm_ms=llm_elapsed_ms,
                        ttft_ms=llm_elapsed_ms,
                        completion_tokens=completion_tokens,
                    ),
                    total_latency_ms=total_latency_ms,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    status_code=200,
                )
            )
        resp_headers = _build_maas_headers(final_decision, fallback_used=fallback_used)
        safety_action = summarize_safety_action(safety_events, blocked=post_blocked)
        if safety_action is not None:
            resp_headers["X-Maas-Safety-Action"] = safety_action
        return ChatPipelineResult(
            response=chat_response,
            headers=resp_headers,
            fallback_used=fallback_used,
            fallback_attempts=tuple(attempts),
        )

    async def stream_complete(
        self,
        request: ChatCompletionRequest,
        auth: AuthContext,
        *,
        scene: str | None = None,
        route_intent: RouteIntent | None = None,
        trace_id: str | None = None,
        is_disconnected: Callable[[], Awaitable[bool]] | None = None,
        on_complete: Callable[[StreamUsageSummary], None] | None = None,
    ) -> ChatStreamResult:
        """Establish upstream SSE stream first, then yield zero-buffer normalized frames."""
        req_start = time.perf_counter()
        resolved_trace_id = trace_id or uuid4().hex
        (
            request,
            safety_policy,
            safety_context,
            safety_events,
            pre_blocked,
        ) = await self._run_pre_call_safety(
            request,
            auth,
            trace_id=resolved_trace_id,
            req_start=req_start,
        )
        if pre_blocked:

            async def _noop_close() -> None:
                return None

            return ChatStreamResult(
                stream=iter_refusal_sse_frames(
                    request.model,
                    safety_policy.refusal_message,
                    trace_id=resolved_trace_id,
                ),
                headers={
                    "Cache-Control": "no-cache",
                    "X-Accel-Buffering": "no",
                    "X-Maas-Safety-Action": "blocked",
                },
                close=_noop_close,
            )
        decision = self._route_request(request, auth, scene=scene, route_intent=route_intent)
        model = decision.selected_model
        if not model.capabilities.streaming:
            raise StreamingNotSupportedError(f"Model '{model.model_id}' does not support streaming")
        if self._billing is not None:
            await self._billing.check_budget(auth)

        reservation = await self._reserve_rate_limit(request, auth)
        gateway_overhead_ms = round((time.perf_counter() - req_start) * 1000, 3)
        candidates = decision.candidates[: 1 + self._max_fallback_retries]
        attempts: list[FallbackAttempt] = []
        last_error: Exception | None = None
        selected_model = model
        upstream_resp: httpx.Response | None = None
        upstream_start = time.perf_counter()

        base_timeout = self._http_client.timeout
        stream_timeout = httpx.Timeout(
            connect=base_timeout.connect,
            read=self._stream_read_timeout,
            write=base_timeout.write,
            pool=base_timeout.pool,
        )

        try:
            for idx, candidate in enumerate(candidates):
                adapter_ctx = AdapterContext(
                    scene=decision.effective_scene,
                    tool_fallback_mode=self._adapters.default_tool_fallback_mode,
                )
                adapter = self._adapters.resolve_adapter(candidate)
                api_key = self._resolve_upstream_api_key(candidate)
                upstream_req = adapter.build_request(
                    request,
                    candidate,
                    api_key,
                    context=adapter_ctx,
                )
                httpx_req = self._http_client.build_request(
                    upstream_req.method,
                    upstream_req.url,
                    headers=upstream_req.headers,
                    json=upstream_req.json_body,
                    timeout=stream_timeout,
                )

                upstream_start = time.perf_counter()
                try:
                    candidate_resp = await self._http_client.send(httpx_req, stream=True)
                except httpx.TimeoutException as exc:
                    elapsed_ms = max(0, int((time.perf_counter() - upstream_start) * 1000))
                    self._logger.warning(
                        "upstream_stream_connect_timeout",
                        model_id=candidate.model_id,
                    )
                    attempts.append(
                        FallbackAttempt(
                            model_id=candidate.model_id,
                            error_code="upstream_timeout",
                            status_code=504,
                            latency_ms=elapsed_ms,
                        )
                    )
                    last_error = UpstreamTimeoutError("Upstream inference request timed out")
                    if idx + 1 < len(candidates):
                        continue
                    raise last_error from exc
                except httpx.HTTPError as exc:
                    elapsed_ms = max(0, int((time.perf_counter() - upstream_start) * 1000))
                    self._logger.warning(
                        "upstream_stream_connect_error",
                        model_id=candidate.model_id,
                        exc_type=type(exc).__name__,
                    )
                    attempts.append(
                        FallbackAttempt(
                            model_id=candidate.model_id,
                            error_code="upstream_error",
                            status_code=502,
                            latency_ms=elapsed_ms,
                        )
                    )
                    last_error = UpstreamError("Upstream inference request failed")
                    if idx + 1 < len(candidates):
                        continue
                    raise last_error from exc

                if candidate_resp.status_code >= 400:
                    try:
                        await candidate_resp.aread()
                    finally:
                        await candidate_resp.aclose()
                    if _is_retryable_upstream_status(candidate_resp.status_code):
                        elapsed_ms = max(0, int((time.perf_counter() - upstream_start) * 1000))
                        self._logger.warning(
                            "upstream_error_status",
                            model_id=candidate.model_id,
                            status_code=candidate_resp.status_code,
                        )
                        attempts.append(
                            FallbackAttempt(
                                model_id=candidate.model_id,
                                error_code=f"upstream_http_{candidate_resp.status_code}",
                                status_code=candidate_resp.status_code,
                                latency_ms=elapsed_ms,
                            )
                        )
                        last_error = UpstreamError(
                            f"Upstream inference service returned HTTP {candidate_resp.status_code}"
                        )
                        if idx + 1 < len(candidates):
                            continue
                        raise last_error
                    self._raise_for_upstream_status(candidate_resp, candidate.model_id)

                selected_model = candidate
                upstream_resp = candidate_resp
                break

            if upstream_resp is None:
                raise last_error or UpstreamError("Upstream inference request failed")
        except Exception:
            if self._gateway is not None:
                await self._gateway.release_token_reservation(reservation)
            raise

        model = selected_model
        fallback_used = len(attempts) > 0
        final_decision = _with_selected_model(decision, model)
        headers = {
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            **_build_maas_headers(final_decision, fallback_used=fallback_used),
        }
        stream_safety_action = summarize_safety_action(safety_events)
        if stream_safety_action is not None:
            headers["X-Maas-Safety-Action"] = stream_safety_action

        async def _event_stream() -> AsyncIterator[str]:
            exact_usage: UsageInfo | None = None
            delta_chars = 0
            cancelled = False
            ttft_ms: float | None = None
            stream_error_type: str | None = None
            stream_status_code = 200
            reasoning_parser = self._adapters.create_reasoning_stream_parser()
            pii_restorer = (
                self._safety.create_stream_restorer(safety_context)
                if self._safety is not None
                else None
            )
            try:
                async for raw_data in iter_sse_frames(upstream_resp.aiter_lines()):
                    if is_disconnected is not None and await is_disconnected():
                        cancelled = True
                        break
                    chunk = adapter.normalize_stream_chunk(
                        raw_data,
                        model,
                        reasoning_parser=reasoning_parser,
                    )
                    if ttft_ms is None and not chunk.is_done:
                        ttft_ms = round((time.perf_counter() - upstream_start) * 1000, 3)
                        self._router.record_ttft(model.model_id, ttft_ms)
                    delta_chars += chunk.delta_chars
                    if chunk.usage is not None:
                        exact_usage = chunk.usage
                    if pii_restorer is not None and pii_restorer.active:
                        if chunk.is_done:
                            remaining = pii_restorer.flush()
                            if remaining:
                                flush_payload = {
                                    "id": f"chatcmpl-{resolved_trace_id[:16]}",
                                    "object": "chat.completion.chunk",
                                    "created": int(time.time()),
                                    "model": model.model_id,
                                    "choices": [
                                        {
                                            "index": 0,
                                            "delta": {"content": remaining},
                                            "finish_reason": None,
                                        }
                                    ],
                                }
                                yield (
                                    "data: "
                                    + json.dumps(
                                        flush_payload,
                                        ensure_ascii=False,
                                        separators=(",", ":"),
                                    )
                                    + "\n\n"
                                )
                            yield chunk.sse_frame
                            break
                        yield restore_sse_frame_pii(chunk.sse_frame, pii_restorer)
                    else:
                        yield chunk.sse_frame
                        if chunk.is_done:
                            break
            except (asyncio.CancelledError, GeneratorExit):
                cancelled = True
                raise
            except httpx.TimeoutException:
                stream_status_code = 504
                stream_error_type = "upstream_timeout"
                self._logger.warning("upstream_mid_stream_timeout", model_id=model.model_id)
                yield encode_sse_error(UpstreamTimeoutError("Upstream inference stream timed out"))
            except httpx.HTTPError as exc:
                stream_status_code = 502
                stream_error_type = "upstream_error"
                self._logger.warning(
                    "upstream_mid_stream_error",
                    model_id=model.model_id,
                    exc_type=type(exc).__name__,
                )
                yield encode_sse_error(UpstreamError("Upstream inference stream interrupted"))
            finally:
                await upstream_resp.aclose()
                if cancelled:
                    self._logger.info("stream_cancelled_by_client", model_id=model.model_id)
                if exact_usage is not None:
                    summary = StreamUsageSummary(
                        prompt_tokens=exact_usage.prompt_tokens,
                        completion_tokens=exact_usage.completion_tokens,
                        total_tokens=exact_usage.total_tokens,
                        is_estimated=False,
                    )
                else:
                    prompt_est = estimate_prompt_tokens(request.messages)
                    completion_est = estimate_tokens_from_char_count(delta_chars)
                    summary = StreamUsageSummary(
                        prompt_tokens=prompt_est,
                        completion_tokens=completion_est,
                        total_tokens=prompt_est + completion_est,
                        is_estimated=True,
                    )
                if self._gateway is not None and reservation is not None:
                    await self._gateway.record_token_usage(
                        reservation,
                        actual_total_tokens=summary.total_tokens,
                    )
                if self._billing is not None:
                    self._billing.enqueue_usage(
                        UsageRecordInput(
                            trace_id=resolved_trace_id,
                            tenant_id=auth.tenant_id,
                            cost_center_id=auth.cost_center_id,
                            key_id=auth.key_id,
                            model_id=model.model_id,
                            prompt_tokens=summary.prompt_tokens,
                            completion_tokens=summary.completion_tokens,
                            input_price_per_1m=model.input_price_per_1m,
                            output_price_per_1m=model.output_price_per_1m,
                            currency=model.currency,
                            is_estimated=summary.is_estimated,
                            cost_center_monthly_budget=auth.cost_center_monthly_budget,
                            cost_center_alert_thresholds=auth.cost_center_alert_thresholds,
                        )
                    )
                if self._observability is not None:
                    now_pc = time.perf_counter()
                    total_llm_ms = round((now_pc - upstream_start) * 1000, 3)
                    eff_ttft = ttft_ms if ttft_ms is not None else total_llm_ms
                    self._observability.enqueue_trace(
                        RequestTraceInput(
                            trace_id=resolved_trace_id,
                            tenant_id=auth.tenant_id,
                            key_id=auth.key_id,
                            requested_model=request.model,
                            selected_model=model.model_id,
                            route_reason=final_decision.reason.model_dump(exclude_none=True),
                            fallback_used=fallback_used,
                            fallback_attempts=[a.model_dump() for a in attempts],
                            safety_events=[e.model_dump(mode="json") for e in safety_events],
                            gateway_overhead_ms=gateway_overhead_ms,
                            ttft_ms=eff_ttft,
                            tpot_ms=compute_tpot_ms(
                                total_llm_ms=total_llm_ms,
                                ttft_ms=eff_ttft,
                                completion_tokens=summary.completion_tokens,
                            ),
                            total_latency_ms=round((now_pc - req_start) * 1000, 3),
                            prompt_tokens=summary.prompt_tokens,
                            completion_tokens=summary.completion_tokens,
                            status_code=stream_status_code,
                            error_type=stream_error_type,
                        )
                    )
                if on_complete is not None:
                    on_complete(summary)
                if self._on_stream_complete is not None:
                    self._on_stream_complete(summary)

        return ChatStreamResult(
            stream=_event_stream(),
            headers=headers,
            close=upstream_resp.aclose,
            fallback_used=fallback_used,
            fallback_attempts=tuple(attempts),
        )
