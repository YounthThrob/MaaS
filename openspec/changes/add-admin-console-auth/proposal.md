# Proposal: Add Admin Console User Authentication & Session API

## Why

当前 `/admin/v1/*` 控制面接口仅支持静态 `MAAS_ADMIN_MASTER_TOKEN` 鉴权，适用于自动化脚本与服务间调用，但不适合企业管理后台的浏览器登录场景：
- 浏览器不应长期持有最高权限的 `MAAS_ADMIN_MASTER_TOKEN`；
- 缺少管理员账号密码校验、短期会话签发与服务端主动登出（撤销会话）能力；
- 缺少管理员登录成功/失败的审计日志（来源 IP、用户名、失败原因）。

## What Changes

- 新增数据库表 `admin_users` 与 `admin_sessions`（Alembic 迁移 `0007_create_admin_users_and_sessions`）。
- 在 `core/security.py` 新增基于 Python 标准库 `hashlib.scrypt` 的密码哈希/校验函数与高熵管理员会话 Token 生成函数（`adm-maas-<64hex>`），**不引入新第三方依赖**。
- 在 `core/config.py` 与 `.env.example` 新增初始管理员引导配置（`MAAS_ADMIN_BOOTSTRAP_USERNAME` / `MAAS_ADMIN_BOOTSTRAP_PASSWORD` / `MAAS_ADMIN_BOOTSTRAP_DISPLAY_NAME`）及会话 TTL 配置。
- 新增 `AdminAuthRepository` 与 `AdminAuthService`，启动时自动引导默认管理员（仅当 `admin_users` 为空时），并记录结构化登录审计日志。
- 新增控制面认证路由 `api/admin/auth.py`：
  - `POST /admin/v1/auth/login`
  - `POST /admin/v1/auth/logout`
  - `GET /admin/v1/auth/me`
  - `POST /admin/v1/auth/change-password`
- 升级 `api/deps.py` 中的 `require_admin` / `require_admin_api_key`，支持 **双轨鉴权**：既接受短期会话 Token（`adm-maas-*`），又向后兼容 `MAAS_ADMIN_MASTER_TOKEN`；严禁数据面虚拟 Key（`sk-maas-*`）访问控制面。
- 将前端管理控制台 [Login.tsx](file:///e:/面试/应用/Maas/sites/maas-gateway-console/src/views/Login.tsx) 与 [Topbar.tsx](file:///e:/面试/应用/Maas/sites/maas-gateway-console/src/components/layout/Topbar.tsx) 接入真实登录、登出与 `/admin/v1/auth/me` 接口。

## Impact

- 关联能力规范：`api-gateway`（GW-02 控制面与数据面凭证隔离扩展）。
- 完全向后兼容现有 `MAAS_ADMIN_MASTER_TOKEN` 鉴权及全部既有测试。
