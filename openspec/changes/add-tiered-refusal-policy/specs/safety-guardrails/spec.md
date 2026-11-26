## ADDED Requirements

### Requirement: Tiered Refusal Policy Modes (SAF-05)
The system SHALL support tenant-configurable safety enforcement actions (`block`, `redact`, `audit_only`) and refusal delivery modes (`strict` returning HTTP `400`, or `chat_compatible` returning HTTP `200` OpenAI-compatible refusal completion/SSE stream with `finish_reason="content_filter"`).

#### Scenario: Pre-call block in chat_compatible mode returns HTTP 200 OpenAI refusal
- **GIVEN** a tenant with `prompt_injection_action="block"`, `refusal_mode="chat_compatible"`, and custom `refusal_message="抱歉，您的请求触发了安全策略。"`
- **WHEN** a client sends a prompt injection request (non-streaming or `stream=true`)
- **THEN** the gateway returns HTTP `200` with the configured refusal message, `finish_reason="content_filter"`, header `X-Maas-Safety-Action: blocked`, does not call the upstream model, and records the block in Trace and Prometheus metrics

#### Scenario: Pre-call block in strict mode returns HTTP 400 OpenAI error
- **GIVEN** a tenant with `prompt_injection_action="block"` and `refusal_mode="strict"`
- **WHEN** a client sends a prompt injection request
- **THEN** the gateway returns HTTP `400` with OpenAI error `code="safety_policy_violation"` and does not call the upstream model

#### Scenario: Post-call block in chat_compatible mode replaces unsafe model output
- **GIVEN** a tenant with `content_moderation_action="block"` and `refusal_mode="chat_compatible"`
- **WHEN** the upstream model returns disallowed content in a non-streaming response
- **THEN** the gateway replaces the response content with `refusal_message`, sets `finish_reason="content_filter"`, sets `X-Maas-Safety-Action: blocked`, and records the Post-call safety event
