## ADDED Requirements

### Requirement: Admin Console User Login and Short-Lived Session Management (GW-02)

The system SHALL provide username/password authentication for human administrators via `/admin/v1/auth/*` endpoints, issuing revocable short-lived opaque session tokens (`adm-maas-*`) stored only as salted SHA-256 hashes, while preserving backward compatibility with `MAAS_ADMIN_MASTER_TOKEN` and strict isolation from data-plane virtual keys (`sk-maas-*`).

#### Scenario: Successful admin login issues short-lived session token
- **WHEN** an active administrator submits valid `username` and `password` to `POST /admin/v1/auth/login`
- **THEN** the system returns HTTP 200 with an `access_token` prefixed `adm-maas-`, `token_type: "bearer"`, `expires_at`, `expires_in`, and sanitized `user` profile (excluding `password_hash`)
- **AND** stores only the salted hash of the session token in `admin_sessions` and updates `last_login_at`

#### Scenario: Invalid credentials or disabled account are rejected with 401
- **WHEN** a client submits an unknown username, wrong password, or disabled admin account to `POST /admin/v1/auth/login`
- **THEN** the system returns HTTP 401 in OpenAI error format without leaking which field failed
- **AND** emits a structured `admin_login_failed` audit log containing username and client IP (without plaintext password)

#### Scenario: Admin session token authenticates /admin/v1/* endpoints and /admin/v1/auth/me
- **WHEN** a client sends `Authorization: Bearer adm-maas-...` to `GET /admin/v1/auth/me` or any `/admin/v1/*` management endpoint
- **THEN** the system validates the session hash, expiry, revocation status, and user active status, and allows the request

#### Scenario: Logout revokes session immediately
- **WHEN** a client calls `POST /admin/v1/auth/logout` with a valid `adm-maas-*` session token
- **THEN** the system marks the session as revoked (`revoked_at`) and returns HTTP 204
- **AND** subsequent requests using the revoked token receive HTTP 401

#### Scenario: Expired session token is rejected
- **WHEN** a client presents an `adm-maas-*` session token whose `expires_at` is in the past
- **THEN** the system returns HTTP 401

#### Scenario: Change password updates hash and revokes other sessions
- **WHEN** an authenticated administrator calls `POST /admin/v1/auth/change-password` with valid `current_password` and `new_password`
- **THEN** the system updates the scrypt `password_hash`, revokes other active sessions for that user, and returns HTTP 204
- **AND** subsequent login requires `new_password`

#### Scenario: Control-plane and data-plane credentials remain strictly isolated
- **WHEN** an `adm-maas-*` session token is sent to `/v1/chat/completions` OR an `sk-maas-*` virtual key is sent to `/admin/v1/auth/me`
- **THEN** the system rejects the request with HTTP 401
