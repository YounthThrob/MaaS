## ADDED Requirements

### Requirement: Distributed Redis Sliding-Window Rate Limiter (GW-04)
The system SHALL provide a Redis-backed distributed sliding-window rate limiter using atomic Lua scripts so multiple gateway instances share exact RPM and TPM limits per virtual key, while automatically falling back to the in-memory limiter when `MAAS_REDIS_URL` is unset in `auto` mode.

#### Scenario: Two gateway instances share RPM limit via Redis
- **GIVEN** two `RedisSlidingWindowRateLimiter` instances connected to the same Redis backend and a virtual key with `rpm_limit=3`
- **WHEN** instance A processes 2 requests and instance B processes 1 request within the same 60-second window, followed by a 4th request to instance B
- **THEN** the first 3 requests succeed and the 4th request is rejected with HTTP `429` (`rate_limit_exceeded`) and a positive `Retry-After` header

#### Scenario: TPM limit is enforced across requests via Redis
- **GIVEN** a virtual key with `tpm_limit=100` backed by Redis
- **WHEN** a completed request records 90 tokens and a subsequent request within the same window estimates 20 tokens
- **THEN** the subsequent request is rejected with HTTP `429` (`rate_limit_exceeded`) and `Retry-After`

#### Scenario: Auto backend falls back to in-memory limiter when Redis URL is empty
- **GIVEN** `MAAS_RATE_LIMIT_BACKEND=auto` and `MAAS_REDIS_URL=""`
- **WHEN** the gateway application starts
- **THEN** it selects `InMemorySlidingWindowRateLimiter` cleanly without requiring a Redis server
