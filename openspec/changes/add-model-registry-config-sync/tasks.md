# Tasks

## 1. 配置项与密钥引用解析（core）

- [ ] 1.1 在 `src/maas_gateway/core/config.py` 的 `Settings` 中新增 `models_config: str = "config/models.yaml"` 配置项（对应环境变量 `MAAS_MODELS_CONFIG`），并确认 `.env.example` 中已包含该项默认值；验证：`uv run python -c "from maas_gateway.core.config import Settings; assert Settings().models_config == 'config/models.yaml'"`。
- [ ] 1.2 在 `src/maas_gateway/core/security.py` 中实现 `resolve_secret_ref(ref: str | None) -> str | None`（校验环境变量名格式 `^[A-Z_][A-Z0-9_]*$`，空引用返回 `None`，缺失或为空时抛出明确配置错误且日志与异常信息均不泄露任何密钥明文）；验证：模块可导入且 `mypy --strict` 通过。
- [ ] 1.3 编写单元测试 `tests/unit/test_security_secret_ref.py`，覆盖 `test_reg01_resolve_secret_ref_from_env`、`test_reg01_resolve_secret_ref_none_for_local_model`、`test_reg01_resolve_secret_ref_missing_env_raises_without_leak`；验证：`uv run pytest tests/unit/test_security_secret_ref.py` 全绿。

## 2. 注册表 Schema、YAML 加载器与初始配置（REG-01~04）

- [ ] 2.1 在 `src/maas_gateway/modules/registry/schemas.py` 中定义不可变 Pydantic v2 契约与枚举：`ProviderType`、`DeploymentType`、`ComplianceLevel`、`HealthStatus`、`ModelCapabilities`、`ModelRecord`（含 `max_output_tokens <= context_window`、`L3_CONFIDENTIAL` 强制 `private_gpu`、`Decimal` 非负单价与默认 `CNY`、`api_key_ref` 变量名格式校验）及 `ModelsConfigFile`；验证：`uv run mypy src/maas_gateway/modules/registry/schemas.py` 零错误。
- [ ] 2.2 在 `src/maas_gateway/modules/registry/loader.py` 中实现 `load_models_config(path: Path) -> list[ModelRecord]`（使用 `yaml.safe_load`，检测文件缺失、非法 YAML 语法、重复 `model_id` 与字段校验失败并抛出清晰错误），并创建默认模板 `config/models.yaml`（含私有 `qwen-14b-private` 示例及云模型注释示例，无明文密钥）；验证：`load_models_config(Path("config/models.yaml"))` 成功返回模型列表。
- [ ] 2.3 编写单元测试 `tests/unit/test_registry_schemas_and_loader.py`，覆盖 `test_reg01_valid_private_and_cloud_model_metadata`、`test_reg01_rejects_invalid_base_metadata`、`test_reg02_capabilities_and_performance_baseline`、`test_reg02_rejects_out_of_range_quality_or_ttft`、`test_reg03_decimal_pricing_precision_and_default_currency`、`test_reg03_rejects_negative_pricing`、`test_reg04_deployment_and_compliance_levels`、`test_reg04_rejects_l3_confidential_on_public_api`；验证：`uv run pytest tests/unit/test_registry_schemas_and_loader.py` 全绿。

## 3. 数据库 ORM、Alembic 迁移与 Repository

- [ ] 3.1 在 `src/maas_gateway/modules/registry/models.py` 中实现 SQLAlchemy 2.0 ORM 模型 `ModelRegistryORM`（表 `model_registry`，金额字段 `Numeric(18, 8, asdecimal=True)`，能力矩阵 `JSON`，UTC `DateTime(timezone=True)`，并声明 `health_status`、`compliance_level`、`provider` 索引）；验证：`uv run mypy src/maas_gateway/modules/registry/models.py` 零错误。
- [ ] 3.2 在 `migrations/versions/` 新增 `create_model_registry` Alembic 迁移脚本（含完整 `upgrade()` 与 `downgrade()`，兼容 SQLite 与 PostgreSQL）；验证：在临时 SQLite 上执行 `uv run alembic upgrade head` 与 `uv run alembic downgrade -1` 均无报错。
- [ ] 3.3 在 `src/maas_gateway/modules/registry/repository.py` 中实现 `RegistryRepository`（`upsert_many` 单事务幂等更新并保留既有 `created_at` 与非 YAML 模型、`list_all`、`get_by_id`，注入 `core/clock.py` 时钟）；验证：在临时 SQLite 集成测试 `tests/integration/test_registry_repository.py` 中验证 8 位小数 `Decimal` 往返精度与 upsert 幂等性。

## 4. RegistryService 只读快照与 Lifespan 启动同步（REG-06）

- [ ] 4.1 在 `src/maas_gateway/modules/registry/service.py` 与 `__init__.py` 中实现 `RegistryService`（`sync_from_config`、`refresh_snapshot`、`get_model`、`list_models`），使用 `MappingProxyType` + 不可变元组与冻结 `ModelRecord` 实现原子快照替换与零查库热路径读取；验证：`uv run mypy src/maas_gateway/modules/registry/` 零错误。
- [ ] 4.2 在 `src/maas_gateway/main.py` 的 `lifespan` 启动阶段集成 `RegistryService`：当 `settings.models_config` 非空时通过 `asyncio.to_thread` 加载配置并执行 `sync_from_config()`，当 `settings.models_config == ""` 时跳过文件读取并执行 `refresh_snapshot()`，将实例挂载至 `app.state.registry_service`；验证：应用在临时 SQLite + 默认 `config/models.yaml` 下正常启动。
- [ ] 4.3 编写集成测试 `tests/integration/test_registry_config_sync.py`，覆盖 `test_reg06_initial_startup_sync_from_yaml`、`test_reg06_idempotent_upsert_preserves_non_yaml_models`、`test_reg06_fails_fast_on_malformed_yaml_or_duplicate_model_id`、`test_reg06_empty_config_path_skips_file_sync`、`test_reg06_snapshot_reads_without_db_queries`、`test_reg06_snapshot_refreshes_after_update`；验证：`uv run pytest tests/integration/test_registry_config_sync.py` 全绿。

## 5. 全量质量门禁

- [ ] 5.1 运行完整静态检查与测试套件，确认所有 lint、格式、类型检查、单元测试、集成测试与覆盖率阈值全部通过；验证：`uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 退出码为 0。
