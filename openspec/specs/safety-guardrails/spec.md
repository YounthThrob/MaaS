# safety-guardrails Specification

## Purpose
Provide tenant-configurable Pre-call and Post-call safety guardrails for MaaS Gateway, including Chinese PII detection and redaction, prompt injection defense, content moderation, and tiered refusal policies without leaking plaintext sensitive data to upstreams, logs, or traces (PRD SAF-01~05).

## Requirements

### Requirement: Pre-call and Post-call Pluggable Safety Pipeline (SAF-01)
The system SHALL provide a pluggable Pre-call (input) and Post-call (output) safety pipeline configurable per tenant via `tenants.safety_policy` and managed through `/admin/v1/tenants/{tenant_id}/safety-policy`.

#### Scenario: Admin configures tenant safety policy via API
- **GIVEN** an existing tenant `ten_01`
- **WHEN** an admin calls `PUT /admin/v1/tenants/ten_01/safety-policy` with `{"pii_action": "pseudonymize", "pii_types": ["phone", "id_card", "email"]}`
- **THEN** the policy is persisted and returned by `GET /admin/v1/tenants/ten_01/safety-policy`, and subsequent chat requests for that tenant immediately apply the updated policy

### Requirement: Chinese PII Detection and Redaction (SAF-02)
The system SHALL detect Chinese mainland mobile phone numbers, 18-digit national ID numbers, bank card numbers, email addresses, and IPv4 addresses in chat request messages, and apply the configured action (`disabled`, `mask`, `pseudonymize`, or `block`) without logging or tracing plaintext PII.

#### Scenario: Pseudonymize PII before upstream call and restore in response
- **GIVEN** a tenant with `pii_action="pseudonymize"`
- **WHEN** a client sends a chat message containing `"请帮我给手机号 13812345678 发一条确认短信"`
- **THEN** the upstream model receives `"请帮我给手机号 [PII_PHONE_1] 发一条确认短信"`, any `[PII_PHONE_1]` in the upstream response (non-streaming or SSE streaming) is restored to `"13812345678"` before returning to the client, and `request_traces` / logs do not contain the plaintext phone number

#### Scenario: Mask PII one-way before upstream call
- **GIVEN** a tenant with `pii_action="mask"`
- **WHEN** a client sends a chat message containing `"邮箱 alice@example.com 手机 13812345678"`
- **THEN** the upstream model receives masked values (`a***@example.com` and `138****5678`) and the response is returned without restoring original PII

#### Scenario: Block request containing PII when policy is block
- **GIVEN** a tenant with `pii_action="block"`
- **WHEN** a client sends a chat message containing a mainland mobile phone number or 18-digit ID card number
- **THEN** the gateway rejects the request in the Pre-call stage with HTTP `400` (`safety_policy_violation`), does not call the upstream model, records the `safety_events` entry in the trace, and increments `maas_safety_blocks_total`
