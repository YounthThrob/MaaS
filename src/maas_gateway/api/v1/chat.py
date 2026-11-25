"""Data-plane OpenAI-compatible POST /v1/chat/completions endpoint (PRD §5.1)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Response

from maas_gateway.api.deps import authenticate_virtual_key, get_chat_pipeline
from maas_gateway.modules.adapters import ChatCompletionRequest, ChatCompletionResponse
from maas_gateway.modules.gateway import AuthContext
from maas_gateway.pipeline import ChatPipeline

router = APIRouter(tags=["v1-chat"])


@router.post("/chat/completions", response_model=ChatCompletionResponse)
async def create_chat_completion(
    payload: ChatCompletionRequest,
    response: Response,
    auth: Annotated[AuthContext, Depends(authenticate_virtual_key)],
    pipeline: Annotated[ChatPipeline, Depends(get_chat_pipeline)],
) -> ChatCompletionResponse:
    """Proxy a non-streaming OpenAI chat completion request to the target upstream model."""
    result = await pipeline.complete(payload, auth)
    for header_name, header_val in result.headers.items():
        response.headers[header_name] = header_val
    return result.response
