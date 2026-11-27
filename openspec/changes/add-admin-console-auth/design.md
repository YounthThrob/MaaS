# Design: Admin Console User Authentication & Session API

## 1. Security & Cryptography (Zero New Dependencies)

- **Password Hashing**: `hashlib.scrypt(password.encode("utf-8"), salt=salt_bytes, n=16384, r=8, p=1, dklen=32)`，存储格式 `scrypt$16384$8$1$<salt_hex>$<derived_hex>`；校验使用 `hmac.compare_digest`。
- **Session Token**: `adm-maas-<secrets.token_hex(32)>`，数据库仅存加盐 SHA-256 哈希（`hash_virtual_key` 同款加盐机制，`MAAS_KEY_HASH_SALT`），绝不落明文、绝不打印日志。
- **Isolation**: `adm-maas-*` 仅用于 `/admin/v1/*`，不可用于 `/v1/chat/completions`；`sk-maas-*` 仅用于 `/v1/*`，不可用于 `/admin/v1/*`。

## 2. Data Model

- `admin_users`: `id (adm_...)`, `username (unique)`, `display_name`, `password_hash`, `role`, `status (active|disabled)`, `last_login_at`, `created_at`, `updated_at`。
- `admin_sessions`: `id (ses_...)`, `admin_user_id (FK admin_users.id)`, `token_hash (unique)`, `expires_at`, `revoked_at`, `client_ip`, `user_agent`, `created_at`。

## 3. Dual-Track Control-Plane Guard

`api/deps.py` 中的 `_verify_admin_token` 改为异步依赖：
1. 若 Bearer Token 以 `adm-maas-` 开头：调用 `AdminAuthService.authenticate_session(token)`，校验会话存在、未撤销、未过期且所属管理员 `status == "active"`，通过后写入 `request.state.admin_principal`。
2. 否则：按既有逻辑与 `MAAS_ADMIN_MASTER_TOKEN` 做恒定时间比对，通过后写入 master principal。
3. 失败统一抛出 `AuthenticationError`（HTTP 401，OpenAI 错误格式）。

## 4. Bootstrap Strategy

应用 `lifespan` 启动时调用 `admin_auth_service.ensure_bootstrap_admin()`：
- 仅在 `admin_users` 表为空且配置了 `MAAS_ADMIN_BOOTSTRAP_USERNAME` 与 `MAAS_ADMIN_BOOTSTRAP_PASSWORD` 时写入初始 `super_admin` 账号。
- 若表内已有管理员记录，不覆盖现有密码。
