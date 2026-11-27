# Tasks: add-admin-console-auth

- [x] 1. 在 `core/security.py` 增加 scrypt 密码哈希/校验函数与 `adm-maas-*` 会话 Token 生成函数
- [x] 2. 在 `core/config.py` 和 `.env.example` 增加初始管理员引导配置与会话 TTL 配置
- [x] 3. 在 `modules/gateway/models.py` 新增 `AdminUserORM` / `AdminSessionORM`，并创建 Alembic 迁移 `0007_create_admin_users_and_sessions`
- [x] 4. 实现 `admin_auth_schemas.py`、`admin_auth_repository.py` 与 `admin_auth_service.py`（含启动引导与审计日志）
- [x] 5. 新增 `api/admin/auth.py` 路由，升级 `api/deps.py` 双轨鉴权并在 `main.py` lifespan 挂载与引导
- [x] 6. 对接前端控制台 `api.ts`、`Login.tsx`、`Topbar.tsx` 使用真实登录/登出接口
- [x] 7. 补充单元测试与集成测试覆盖全部 Spec Scenario，运行 `ruff` / `mypy` / `pytest` 与前端构建验证
