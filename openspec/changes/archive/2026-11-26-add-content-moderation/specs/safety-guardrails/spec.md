## ADDED Requirements

### Requirement: Local Sensitive-Word and Optional HTTP Guardrail Content Moderation (SAF-04)
The system SHALL inspect both Pre-call inputs and Post-call model outputs for disallowed content using an Aho-Corasick/regex local matcher and an optional asynchronous HTTP Guardrail Hook.

#### Scenario: Block disallowed input content via local keyword matcher
- **GIVEN** a tenant with `content_moderation_action="block"` and custom or built-in disallowed keywords configured
- **WHEN** a client sends a message containing a disallowed keyword
- **THEN** the Pre-call safety stage blocks the request without invoking the upstream model, records a `content_moderation_blocked` event with matched category (not raw keyword text), and increments `maas_safety_blocks_total`

#### Scenario: Redact disallowed output content in Post-call stage
- **GIVEN** a tenant with `content_moderation_action="redact"`
- **WHEN** the upstream model returns a response containing a disallowed keyword
- **THEN** the Post-call safety stage replaces the offending span with `[CONTENT_REDACTED]` before returning the response to the client and records a `content_moderation_redacted` event

#### Scenario: Optional HTTP Guardrail Hook flags unsafe content and respects fail-open setting
- **GIVEN** `MAAS_SAFETY_MODERATION_HOOK_URL` is configured
- **WHEN** the external hook returns `{"flagged": true, "categories": ["illegal"], "score": 0.95}` for a request under `block` policy
- **THEN** the gateway blocks the request; when the hook times out and `fail_open=true`, the request proceeds with a warning logged
