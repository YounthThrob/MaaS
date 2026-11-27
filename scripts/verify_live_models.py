"""Live end-to-end verification script for vLLM + DeepSeek API via MaaS Gateway."""

import argparse
import asyncio
import json
import os
import sys

import httpx


def _log(msg: str) -> None:
    sys.stdout.write(msg + "\n")
    sys.stdout.flush()


async def _ensure_test_key(
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> str:
    t_resp = await client.post(
        "/admin/v1/tenants",
        headers=admin_headers,
        json={"name": "live-verify-tenant", "default_compliance_level": "L3_CONFIDENTIAL"},
    )
    t_resp.raise_for_status()
    tenant_id = t_resp.json()["id"]

    cc_resp = await client.post(
        "/admin/v1/cost-centers",
        headers=admin_headers,
        json={"tenant_id": tenant_id, "name": "live-verify-cc", "monthly_budget": "100.00"},
    )
    cc_resp.raise_for_status()
    cc_id = cc_resp.json()["id"]

    k_resp = await client.post(
        "/admin/v1/keys",
        headers=admin_headers,
        json={
            "tenant_id": tenant_id,
            "cost_center_id": cc_id,
            "name": "live-verify-key",
            "allowed_models": ["*"],
            "max_compliance_level": "L3_CONFIDENTIAL",
        },
    )
    k_resp.raise_for_status()
    return str(k_resp.json()["api_key"])


async def _probe_model(
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    model_id: str,
) -> bool:
    resp = await client.post(f"/admin/v1/models/{model_id}/healthcheck", headers=admin_headers)
    if resp.status_code != 200:
        _log(f"[FAIL] healthcheck {model_id}: HTTP {resp.status_code} {resp.text}")
        return False
    data = resp.json()
    status = "OK" if data.get("healthy") else "FAIL"
    _log(
        f"[{status}] healthcheck {model_id}: status={data.get('health_status')} "
        f"latency_ms={data.get('latency_ms')} error={data.get('error')}"
    )
    return bool(data.get("healthy"))


async def _chat_test(
    client: httpx.AsyncClient,
    api_key: str,
    *,
    label: str,
    model: str,
    prompt: str,
    extra_headers: dict[str, str] | None = None,
    stream: bool = False,
) -> bool:
    headers = {"Authorization": f"Bearer {api_key}", **(extra_headers or {})}
    payload = {
        "model": model,
        "stream": stream,
        "max_tokens": 64,
        "messages": [{"role": "user", "content": prompt}],
    }
    resp = await client.post("/v1/chat/completions", headers=headers, json=payload)
    if resp.status_code != 200:
        _log(f"[FAIL] {label}: HTTP {resp.status_code} {resp.text[:300]}")
        return False

    used = resp.headers.get("X-Maas-Model-Used", "")
    trace_id = resp.headers.get("X-Maas-Trace-Id", "")
    reason = resp.headers.get("X-Maas-Route-Reason", "")
    if stream:
        chunks = [line for line in resp.text.splitlines() if line.startswith("data: ")]
        _log(f"[OK]   {label}: model_used={used} chunks={len(chunks)} trace={trace_id}")
    else:
        body = resp.json()
        content = str(body["choices"][0]["message"].get("content", "")).replace("\n", " ")[:80]
        usage = body.get("usage")
        _log(
            f"[OK]   {label}: model_used={used} trace={trace_id} "
            f"usage={json.dumps(usage)} reply={content!r}"
        )
    if reason:
        _log(f"       route_reason={reason}")
    return True


async def run_verification(
    *,
    base_url: str,
    admin_token: str,
    api_key: str,
    skip_vllm: bool,
    skip_deepseek: bool,
) -> int:
    """Execute live checks against a running MaaS Gateway instance."""
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    ok_all = True

    async with httpx.AsyncClient(base_url=base_url, timeout=60.0) as client:
        ready = await client.get("/health/ready")
        if ready.status_code != 200:
            _log(f"[FAIL] /health/ready returned HTTP {ready.status_code}: {ready.text}")
            return 1
        _log(f"[OK]   /health/ready: {ready.json()}")

        effective_key = api_key or await _ensure_test_key(client, admin_headers)

        if not skip_vllm:
            ok_all &= await _probe_model(client, admin_headers, "qwen-14b-private")
            ok_all &= await _chat_test(
                client,
                effective_key,
                label="vLLM non-streaming (qwen-14b-private)",
                model="qwen-14b-private",
                prompt="请用一句话确认 vLLM 私有节点运行正常。",
            )
            ok_all &= await _chat_test(
                client,
                effective_key,
                label="vLLM SSE streaming (qwen-14b-private)",
                model="qwen-14b-private",
                prompt="数到3即可。",
                stream=True,
            )

        if not skip_deepseek:
            ok_all &= await _probe_model(client, admin_headers, "deepseek-chat")
            ok_all &= await _chat_test(
                client,
                effective_key,
                label="DeepSeek non-streaming (deepseek-chat)",
                model="deepseek-chat",
                prompt="Reply in one short sentence confirming DeepSeek API is reachable.",
            )
            ok_all &= await _chat_test(
                client,
                effective_key,
                label="DeepSeek SSE streaming (deepseek-chat)",
                model="deepseek-chat",
                prompt="Count 1, 2, 3.",
                stream=True,
            )

        if not skip_vllm and not skip_deepseek:
            ok_all &= await _chat_test(
                client,
                effective_key,
                label="Smart Router L3_CONFIDENTIAL -> private vLLM",
                model="auto",
                prompt="机密测试：回复OK",
                extra_headers={"X-Maas-Compliance": "L3_CONFIDENTIAL", "X-Maas-SLA": "low_cost"},
            )
            ok_all &= await _chat_test(
                client,
                effective_key,
                label="Smart Router high_quality L1_PUBLIC -> DeepSeek",
                model="auto",
                prompt="Reply OK.",
                extra_headers={"X-Maas-Compliance": "L1_PUBLIC", "X-Maas-SLA": "high_quality"},
            )

        summary = await client.get(
            "/admin/v1/billing/summary?group_by=model", headers=admin_headers
        )
        if summary.status_code == 200:
            _log(f"[INFO] billing summary: {json.dumps(summary.json(), ensure_ascii=False)}")

    return 0 if ok_all else 1


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for live vLLM + DeepSeek verification."""
    parser = argparse.ArgumentParser(description="Verify live vLLM + DeepSeek via MaaS Gateway")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument(
        "--admin-token",
        default=os.environ.get("MAAS_ADMIN_MASTER_TOKEN", "change-me"),
    )
    parser.add_argument("--api-key", default="", help="Optional existing sk-maas-* key")
    parser.add_argument("--skip-vllm", action="store_true", help="Skip vLLM node checks")
    parser.add_argument("--skip-deepseek", action="store_true", help="Skip DeepSeek API checks")
    args = parser.parse_args(argv)
    return asyncio.run(
        run_verification(
            base_url=args.base_url,
            admin_token=args.admin_token,
            api_key=args.api_key,
            skip_vllm=args.skip_vllm,
            skip_deepseek=args.skip_deepseek,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
