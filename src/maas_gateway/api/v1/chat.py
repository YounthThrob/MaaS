"""Data-plane OpenAI-compatible POST /v1/chat/completions endpoint (PRD §5.1, ADP-06)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse

from maas_gateway.api.deps import authenticate_virtual_key, get_chat_pipeline
from maas_gateway.modules.adapters import ChatCompletionRequest, ChatCompletionResponse
from maas_gateway.modules.gateway import AuthContext
from maas_gateway.modules.router import parse_route_intent
from maas_gateway.pipeline import ChatPipeline

router = APIRouter(tags=["v1-chat"])


@router.post("/chat/completions", response_model=None)
async def create_chat_completion(
    payload: ChatCompletionRequest,
    http_request: Request,
    response: Response,
    auth: Annotated[AuthContext, Depends(authenticate_virtual_key)],
    pipeline: Annotated[ChatPipeline, Depends(get_chat_pipeline)],
) -> ChatCompletionResponse | StreamingResponse:
    """Proxy a non-streaming or SSE streaming OpenAI chat completion request."""
    route_intent = parse_route_intent(
        scene=http_request.headers.get("x-maas-scene"),
        sla=http_request.headers.get("x-maas-sla"),
        compliance=http_request.headers.get("x-maas-compliance"),
    )
    raw_trace_id = getattr(http_request.state, "trace_id", None)
    trace_id = raw_trace_id if isinstance(raw_trace_id, str) and raw_trace_id else None
    if payload.stream:
        stream_result = await pipeline.stream_complete(
            payload,
            auth,
            route_intent=route_intent,
            trace_id=trace_id,
            is_disconnected=http_request.is_disconnected,
        )
        return StreamingResponse(
            stream_result.stream,
            media_type="text/event-stream; charset=utf-8",
            headers=stream_result.headers,
        )

    result = await pipeline.complete(payload, auth, route_intent=route_intent, trace_id=trace_id)
    for header_name, header_val in result.headers.items():
        response.headers[header_name] = header_val
    return result.response
