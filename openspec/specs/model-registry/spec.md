# model-registry Specification

## Purpose
维护 MaaS Gateway 纳管模型的统一结构化注册表，管理模型基础元数据、能力矩阵、高精度计费单价、部署位置与合规等级，并支持网关启动时从配置文件幂等同步模型目录及通过进程内只读快照提供低延迟查询。

## Requirements

### Requirement: 模型基础元数据声明与校验 (REG-01)

系统 SHALL 为每个纳管模型维护并校验基础元数据，包括全局唯一 `model_id`、提供商 `provider`、上游模型名 `upstream_model`、上游地址 `api_base`、密钥引用名 `api_key_ref`（可选）、上下文窗口 `context_window`（正整数）、最大输出长度 `max_output_tokens`（正整数且不超过 `context_window`）及初始状态 `health_status`（`active`、`degraded` 或 `disabled`，默认 `active`）。

#### Scenario: 完整声明私有推理节点与云端模型基础元数据
- **GIVEN** 配置文件中声明了私有节点 `qwen-14b-private`（`provider=vllm`、`upstream_model=Qwen2.5-14B-Instruct-AWQ`、`api_base=http://127.0.0.1:8000/v1`、`context_window=8192`、`max_output_tokens=4096`）与云端模型 `deepseek-chat`（`provider=deepseek`、`api_key_ref=DEEPSEEK_API_KEY`）
- **WHEN** 系统执行配置校验与同步
- **THEN** 两个模型的基础元数据被完整持久化，未显式指定 `health_status` 时默认记录为 `active`

#### Scenario: 基础元数据字段非法时拒绝注册
- **GIVEN** 配置文件中某模型的 `max_output_tokens` 大于 `context_window`，或 `api_base` 不是合法 HTTP/HTTPS URL，或 `context_window` 小于等于 0
- **WHEN** 系统执行配置校验
- **THEN** 系统拒绝该模型配置并中止本次同步，不写入不合法记录

### Requirement: 模型能力矩阵与性能基线管理 (REG-02)

系统 SHALL 为每个纳管模型维护能力矩阵（`chat`、`streaming`、`tool_calling`、`json_schema`、`vision`、`reasoning` 六项布尔能力）、质量等级 `quality_tier`（1 至 5 的整数）与基线首字延迟 `baseline_ttft_ms`（正整数，单位毫秒）。

#### Scenario: 记录模型能力矩阵与质量延迟基线
- **GIVEN** 配置文件为 `qwen-14b-private` 声明 `capabilities={chat: true, streaming: true, tool_calling: true, json_schema: true, vision: false, reasoning: false}`、`quality_tier=4`、`baseline_ttft_ms=350`
- **WHEN** 系统完成模型同步并查询该模型元数据
- **THEN** 返回的能力矩阵包含全部六项布尔字段且取值与配置一致，`quality_tier` 为 `4`，`baseline_ttft_ms` 为 `350`

#### Scenario: 质量等级或基线延迟越界时拒绝注册
- **GIVEN** 配置文件中某模型声明 `quality_tier=6`（超出 1–5 范围）或 `baseline_ttft_ms=0`
- **WHEN** 系统执行配置校验
- **THEN** 系统拒绝该配置并报告具体字段校验失败原因

### Requirement: 模型计费单价高精度存储 (REG-03)

系统 SHALL 以高精度十进制数记录每个纳管模型的输入单价 `input_price_per_1m`、输出单价 `output_price_per_1m`（均为非负数，支持最多 8 位小数）及币种 `currency`（默认 `CNY`），MUST NOT 因二进制浮点舍入造成金额精度丢失。

#### Scenario: 以高精度十进制记录计费单价与默认币种
- **GIVEN** 配置文件声明模型 `input_price_per_1m=0.12345678`、`output_price_per_1m=2.50` 且未显式指定 `currency`
- **WHEN** 系统完成模型同步并回读该模型记录
- **THEN** `input_price_per_1m` 精确等于十进制 `0.12345678`，`output_price_per_1m` 精确等于十进制 `2.50`，`currency` 默认为 `CNY`

#### Scenario: 负数计费单价被拒绝
- **GIVEN** 配置文件声明模型 `input_price_per_1m=-0.01` 或 `output_price_per_1m=-1`
- **WHEN** 系统执行配置校验
- **THEN** 系统拒绝该配置并中止同步

### Requirement: 模型部署位置与数据合规等级管理 (REG-04)

系统 SHALL 记录每个纳管模型的部署区域 `deployment_region`、部署类型 `deployment_type`（`private_gpu` 或 `public_api`）及数据合规等级 `compliance_level`（`L1_PUBLIC`、`L2_INTERNAL` 或 `L3_CONFIDENTIAL`）；当 `compliance_level` 为 `L3_CONFIDENTIAL` 时，`deployment_type` MUST 为 `private_gpu`。

#### Scenario: 声明私有 GPU 机密合规模型与公有云公开模型
- **GIVEN** 配置文件声明 `qwen-14b-private`（`deployment_region=cn-xinjiang-private`、`deployment_type=private_gpu`、`compliance_level=L3_CONFIDENTIAL`）与 `cloud-fast`（`deployment_region=global-cloud`、`deployment_type=public_api`、`compliance_level=L1_PUBLIC`）
- **WHEN** 系统执行配置校验与同步
- **THEN** 两个模型的部署位置与合规等级被完整持久化且可准确回读

#### Scenario: 机密合规等级与公有云部署类型冲突时被拒绝
- **GIVEN** 配置文件声明某模型 `compliance_level=L3_CONFIDENTIAL` 且 `deployment_type=public_api`
- **WHEN** 系统执行配置校验
- **THEN** 系统拒绝该配置并报告合规等级与部署类型不兼容错误

### Requirement: 启动时配置文件声明式同步与幂等更新 (REG-06)

系统 SHALL 在网关启动阶段读取 `MAAS_MODELS_CONFIG` 指定的配置文件，对声明的模型按 `model_id` 执行幂等 upsert 同步到持久化存储，并保留存储中已有但未出现在配置文件内的模型记录；若配置文件不存在（配置路径非空时）、语法非法、包含重复 `model_id` 或字段校验失败，系统 MUST 终止启动且不写入部分脏数据。

#### Scenario: 首次启动从配置文件同步初始模型
- **GIVEN** 持久化存储为空，且 `config/models.yaml` 包含 2 个合法模型定义
- **WHEN** 网关执行启动初始化流程
- **THEN** 2 个模型均成功写入持久化存储，并可在启动完成后通过注册表查询到完整字段

#### Scenario: 重复启动幂等更新已声明模型且保留非配置文件模型
- **GIVEN** 持久化存储中已存在配置文件中的 `qwen-14b-private` 以及一条未出现在配置文件中的动态模型 `custom-model`；随后修改配置文件中 `qwen-14b-private` 的 `baseline_ttft_ms`
- **WHEN** 网关再次启动并执行配置同步
- **THEN** `qwen-14b-private` 的记录被幂等更新为新值且不产生重复记录，`custom-model` 仍保留在存储与快照中

#### Scenario: 配置文件语法非法或包含重复 model_id 时拒绝启动
- **GIVEN** `config/models.yaml` 存在非法 YAML 语法，或声明了两个相同的 `model_id`
- **WHEN** 网关执行启动初始化流程
- **THEN** 启动流程快速失败并抛出明确错误，持久化存储不被写入部分数据

#### Scenario: 显式置空配置路径时跳过文件同步
- **GIVEN** 环境变量 `MAAS_MODELS_CONFIG` 被显式置为空字符串，且持久化存储中已有既有模型记录
- **WHEN** 网关执行启动初始化流程
- **THEN** 系统跳过配置文件读取并正常完成启动，直接从持久化存储加载既有模型构建内存快照

### Requirement: 注册表进程内只读快照查询 (REG-06)

系统 SHALL 在启动同步完成及每次注册表写操作后构建不可变的进程内只读快照；热路径按 `model_id` 查询单个模型或列举全部模型 MUST 直接命中内存快照而不访问数据库，且调用方修改返回对象 MUST NOT 影响快照内部状态。

#### Scenario: 启动同步完成后从内存快照零数据库查询读取模型
- **GIVEN** 网关已完成启动同步并构建注册表内存快照
- **WHEN** 后续热路径按 `model_id` 查询单个模型或列举全部模型
- **THEN** 系统直接从内存快照返回模型元数据，过程中不发起任何数据库查询

#### Scenario: 注册表更新后内存快照刷新为最新配置
- **GIVEN** 注册表内存快照中 `qwen-14b-private` 的 `quality_tier` 为 `4`
- **WHEN** 执行一次将 `qwen-14b-private` 的 `quality_tier` 更新为 `5` 的同步或写操作
- **THEN** 操作完成后从内存快照查询 `qwen-14b-private` 立即返回 `quality_tier=5`

### Requirement: 上游密钥环境变量引用解析与防泄露 (REG-01)

系统 MUST 仅在配置文件与持久化存储中保存上游密钥的环境变量名（`api_key_ref`），严禁存储或记录明文密钥；运行时解析密钥引用 SHALL 从进程环境变量读取对应值，并在日志与异常信息中严禁泄露任何明文密钥值。

#### Scenario: 通过环境变量引用名解析上游密钥
- **GIVEN** 模型声明 `api_key_ref=DEEPSEEK_API_KEY`，且进程环境中已设置该变量为非空值
- **WHEN** 系统在调用上游前解析该密钥引用
- **THEN** 返回对应的环境变量值，且持久化存储与日志中仅出现变量名 `DEEPSEEK_API_KEY` 而不出现密钥值

#### Scenario: 未配置密钥引用时允许无密钥本地推理节点
- **GIVEN** 私有模型 `qwen-14b-private` 未配置 `api_key_ref`（或为空）
- **WHEN** 系统解析该模型的密钥引用
- **THEN** 返回空值而不报错，允许对接无需鉴权的本地推理引擎

#### Scenario: 引用的环境变量未设置时返回明确错误且不泄露敏感信息
- **GIVEN** 模型声明 `api_key_ref=MISSING_UPSTREAM_KEY`，且进程环境中未设置该变量或值为空字符串
- **WHEN** 系统尝试解析该密钥引用
- **THEN** 系统抛出包含引用名 `MISSING_UPSTREAM_KEY` 的明确配置错误，且错误与日志中不包含任何其他环境变量或密钥明文

### Requirement: 控制面 Admin Master Token 鉴权 (PRD §5.2)
所有 `/admin/v1/models` 及其子路径端点 MUST 校验请求头 `Authorization: Bearer <token>` 与系统配置的 Admin Master Token 一致；鉴权失败或服务端未配置有效 Master Token 时 MUST 返回 HTTP `401 Unauthorized` 及 OpenAI 错误格式（`type: "authentication_error"`, `code: "invalid_admin_token"`），响应头携带 `X-Maas-Trace-Id`，且错误响应与日志 MUST NOT 泄露明文 Token。

#### Scenario: 缺失或格式错误的 Authorization 头返回 401
- **GIVEN** 网关已配置有效的 Admin Master Token
- **WHEN** 客户端不携带 `Authorization` 头或携带非 `Bearer` 前缀的请求头调用 `GET /admin/v1/models`
- **THEN** 网关返回 HTTP `401 Unauthorized`，响应体为 OpenAI 错误格式且 `error.type` 为 `"authentication_error"`、`error.code` 为 `"invalid_admin_token"`，响应头包含 `X-Maas-Trace-Id`

#### Scenario: 无效的 Admin Master Token 返回 401
- **GIVEN** 网关已配置有效的 Admin Master Token
- **WHEN** 客户端携带错误的 Bearer Token 调用 `POST /admin/v1/models`
- **THEN** 网关返回 HTTP `401 Unauthorized`，`error.code` 为 `"invalid_admin_token"`，不执行任何写入操作，且响应与日志中不包含提交的明文 Token

#### Scenario: 服务端未配置 Admin Master Token 时拒绝访问
- **GIVEN** 网关运行环境未配置或配置了空字符串的 Admin Master Token
- **WHEN** 客户端携带任意 Bearer Token 调用 `GET /admin/v1/models`
- **THEN** 网关拒绝访问并返回 HTTP `401 Unauthorized`，`error.code` 为 `"invalid_admin_token"`

### Requirement: 控制面注册新模型 (REG-06, PRD §5.2)
系统 SHALL 提供 `POST /admin/v1/models` 端点注册新模型，接受模型标识、上游连接信息、`api_key_ref`、能力矩阵、计费单价、部署与合规属性及可选状态；校验通过并持久化后返回 HTTP `201 Created` 与完整模型元数据，且响应 MUST 仅包含 `api_key_ref` 而不返回解析后的真实上游密钥。`model_id` 已存在时返回 `409 Conflict`（`code: "model_already_exists"`），参数非法时返回 `400 Bad Request`（`code: "invalid_request"`）。

#### Scenario: 注册私有 RTX 4090 模型成功
- **GIVEN** 管理员持有有效的 Admin Master Token，且 `qwen-14b-private` 尚未注册
- **WHEN** 管理员调用 `POST /admin/v1/models` 提交 `model_id="qwen-14b-private"`、`provider="vllm"`、`upstream_model="Qwen2.5-14B-Instruct-AWQ"`、`api_base="http://127.0.0.1:8000/v1"`、`api_key_ref="VLLM_LOCAL_API_KEY"`、`deployment_type="private_gpu"`、`compliance_level="L3_CONFIDENTIAL"`、`context_window=8192` 及合法能力与定价字段
- **THEN** 网关返回 HTTP `201 Created` 与完整模型元数据，`health_status` 默认为 `"active"`、`currency` 默认为 `"CNY"`，响应仅含 `api_key_ref="VLLM_LOCAL_API_KEY"` 而不含任何真实密钥，响应头包含 `X-Maas-Trace-Id`

#### Scenario: 重复注册同名 model_id 返回 409
- **GIVEN** 注册表中已存在 `model_id="qwen-14b-private"`
- **WHEN** 管理员再次调用 `POST /admin/v1/models` 提交 `model_id="qwen-14b-private"`
- **THEN** 网关返回 HTTP `409 Conflict`，响应体为 OpenAI 错误格式且 `error.type` 为 `"invalid_request_error"`、`error.code` 为 `"model_already_exists"`

#### Scenario: 注册参数校验失败返回 400
- **GIVEN** 管理员持有有效的 Admin Master Token
- **WHEN** 管理员调用 `POST /admin/v1/models` 提交负数价格（如 `input_price_per_1m=-1`）、越界 `quality_tier=9` 或非法 `compliance_level`
- **THEN** 网关返回 HTTP `400 Bad Request`，响应体为 OpenAI 错误格式且 `error.type` 为 `"invalid_request_error"`、`error.code` 为 `"invalid_request"`

### Requirement: 控制面分页与过滤查询模型列表 (REG-06, PRD §5.2)
系统 SHALL 提供 `GET /admin/v1/models` 端点查询已注册模型列表，返回 HTTP `200 OK` 及包含 `data`、`has_more`、`next_cursor` 的分页结构；支持 `limit`（默认 20，范围 1–100）与 `cursor` 游标分页，以及按 `status`、`provider`、`deployment_type`、`compliance_level` 可选过滤，且列表项 MUST NOT 暴露真实上游密钥。

#### Scenario: 使用 limit 与 cursor 分页遍历模型列表
- **GIVEN** 注册表中已存在 3 个模型
- **WHEN** 管理员先调用 `GET /admin/v1/models?limit=2`，再使用返回的 `next_cursor` 调用 `GET /admin/v1/models?limit=2&cursor=<next_cursor>`
- **THEN** 第一次返回 HTTP `200 OK`、`data` 含 2 条按 `model_id` 升序排列的记录且 `has_more=true`、`next_cursor` 非空；第二次返回剩余 1 条记录且 `has_more=false`、`next_cursor=null`，两次合并无重复无遗漏

#### Scenario: 按状态与合规等级组合过滤模型列表
- **GIVEN** 注册表中同时存在 `active` 的 `L3_CONFIDENTIAL` 私有模型与 `disabled` 的 `L1_PUBLIC` 云模型
- **WHEN** 管理员调用 `GET /admin/v1/models?status=active&compliance_level=L3_CONFIDENTIAL`
- **THEN** 网关返回 HTTP `200 OK`，`data` 仅包含同时满足 `health_status="active"` 与 `compliance_level="L3_CONFIDENTIAL"` 的模型

#### Scenario: 非法分页参数返回 400
- **GIVEN** 管理员持有有效的 Admin Master Token
- **WHEN** 管理员调用 `GET /admin/v1/models?limit=0`、`limit=101` 或传入格式损坏的 `cursor`
- **THEN** 网关返回 HTTP `400 Bad Request`，`error.type` 为 `"invalid_request_error"`、`error.code` 为 `"invalid_request"`

### Requirement: 控制面查询单个模型详情 (REG-06, PRD §5.2)
系统 SHALL 提供 `GET /admin/v1/models/{model_id}` 端点返回指定模型的完整元数据；模型存在时返回 HTTP `200 OK`，不存在时返回 HTTP `404 Not Found` 及 OpenAI 错误格式（`type: "invalid_request_error"`, `code: "model_not_found"`）。

#### Scenario: 查询已存在模型返回 200
- **GIVEN** 注册表中已存在 `qwen-14b-private`
- **WHEN** 管理员调用 `GET /admin/v1/models/qwen-14b-private`
- **THEN** 网关返回 HTTP `200 OK` 及 `qwen-14b-private` 的完整元数据，定价字段保持十进制精度且不含真实上游密钥

#### Scenario: 查询不存在模型返回 404
- **GIVEN** 注册表中不存在 `non-existent-model`
- **WHEN** 管理员调用 `GET /admin/v1/models/non-existent-model`
- **THEN** 网关返回 HTTP `404 Not Found`，响应体为 OpenAI 错误格式且 `error.type` 为 `"invalid_request_error"`、`error.code` 为 `"model_not_found"`

### Requirement: 控制面部分更新模型配置 (REG-06, PRD §5.2)
系统 SHALL 提供 `PATCH /admin/v1/models/{model_id}` 端点对已注册模型执行部分字段更新（支持更新定价、状态 `active`/`degraded`/`disabled`、能力矩阵、上游地址、`api_key_ref`、上下文窗口及合规属性），未传入字段保持原值，成功返回 HTTP `200 OK` 与更新后的完整模型元数据；模型不存在返回 `404 Not Found`（`code: "model_not_found"`），尝试修改 `model_id` 或传入非法值返回 `400 Bad Request`（`code: "invalid_request"`）。

#### Scenario: 部分更新模型价格与禁用状态成功
- **GIVEN** 注册表中已存在 `qwen-14b-private`（原状态为 `active`，`context_window=8192`）
- **WHEN** 管理员调用 `PATCH /admin/v1/models/qwen-14b-private` 仅提交 `{"input_price_per_1m": "1.50000000", "health_status": "disabled"}`
- **THEN** 网关返回 HTTP `200 OK`，`input_price_per_1m` 更新为 `"1.50000000"`、`health_status` 更新为 `"disabled"`，而未提交的 `context_window` 等字段保持 `8192` 不变

#### Scenario: 更新不存在的模型返回 404
- **GIVEN** 注册表中不存在 `missing-model`
- **WHEN** 管理员调用 `PATCH /admin/v1/models/missing-model` 提交 `{"health_status": "disabled"}`
- **THEN** 网关返回 HTTP `404 Not Found`，`error.code` 为 `"model_not_found"`

#### Scenario: 更新包含非法字段值或禁止字段返回 400
- **GIVEN** 注册表中已存在 `qwen-14b-private`
- **WHEN** 管理员调用 `PATCH /admin/v1/models/qwen-14b-private` 提交 `{"model_id": "renamed-id"}` 或 `{"health_status": "unknown"}`
- **THEN** 网关返回 HTTP `400 Bad Request`，`error.type` 为 `"invalid_request_error"`、`error.code` 为 `"invalid_request"`

### Requirement: 控制面删除模型 (REG-06, PRD §5.2)
系统 SHALL 提供 `DELETE /admin/v1/models/{model_id}` 端点删除指定模型；删除成功返回 HTTP `204 No Content` 且无响应体，响应头携带 `X-Maas-Trace-Id`；目标模型不存在时返回 HTTP `404 Not Found`（`code: "model_not_found"`）。

#### Scenario: 删除已存在模型返回 204
- **GIVEN** 注册表中已存在 `qwen-14b-private`
- **WHEN** 管理员调用 `DELETE /admin/v1/models/qwen-14b-private`
- **THEN** 网关返回 HTTP `204 No Content`（无响应体）且响应头包含 `X-Maas-Trace-Id`，随后调用 `GET /admin/v1/models/qwen-14b-private` 返回 HTTP `404 Not Found`

#### Scenario: 删除不存在的模型返回 404
- **GIVEN** 注册表中不存在 `missing-model`
- **WHEN** 管理员调用 `DELETE /admin/v1/models/missing-model`
- **THEN** 网关返回 HTTP `404 Not Found`，`error.code` 为 `"model_not_found"`

### Requirement: 控制面模型写操作零重启热更新 (REG-06)
通过控制面成功完成模型的创建、部分更新或删除后，变更 MUST 无需重启网关即可立即对后续查询及网关内部模型解析生效；当写操作因校验失败或持久化异常未提交时，原有生效中的模型配置 MUST 保持不变。

#### Scenario: 创建、更新与删除模型后无需重启立即可见
- **GIVEN** 网关处于运行状态且未发生重启
- **WHEN** 管理员依次通过 `POST /admin/v1/models` 注册 `qwen-14b-private`、通过 `PATCH` 将其 `health_status` 更新为 `disabled`、再通过 `DELETE` 将其删除
- **THEN** 每次操作完成后无需重启网关，模型注册表的内存读取视图立即分别反映新增的 `qwen-14b-private`、更新后的 `disabled` 状态以及删除后不可查的状态

#### Scenario: 写操作校验失败不污染当前生效模型配置
- **GIVEN** 网关运行中且 `qwen-14b-private` 已生效（`health_status="active"`）
- **WHEN** 管理员调用 `PATCH /admin/v1/models/qwen-14b-private` 提交非法参数导致返回 `400 Bad Request`
- **THEN** 数据库与内存生效视图中的 `qwen-14b-private` 均保持原有的 `active` 状态及字段值不变

### Requirement: 数据面模型列表 OpenAI 兼容响应与内部字段隔离 (REG 场景 1)
系统 SHALL 提供 `GET /v1/models` 数据面端点，认证通过后返回 HTTP `200 OK`、响应头 `X-Maas-Trace-Id` 及 OpenAI 兼容的模型列表结构 `{"object": "list", "data": [{"id": "<model_id>", "object": "model", "created": <unix_timestamp>, "owned_by": "<provider>"}]}`，并按 `id` 升序排列。响应体 MUST NOT 暴露上游地址、密钥引用或内部上游模型名等配置字段。

#### Scenario: 查询已注册私有模型返回标准 OpenAI 格式且不泄露内部配置
- **GIVEN** 管理员已注册 `qwen-14b-private`（`provider="vllm"`、`deployment_type="private_gpu"`、`compliance_level="L3_CONFIDENTIAL"`、`health_status="active"`），且虚拟 Key 授权 `allowed_models=["qwen-14b-private"]`、`max_compliance_level="L3_CONFIDENTIAL"`
- **WHEN** 客户端携带该虚拟 Key 调用 `GET /v1/models`
- **THEN** 返回 HTTP `200` 与 `X-Maas-Trace-Id` 响应头，响应体 `object` 为 `"list"`，`data` 包含 `id="qwen-14b-private"`、`object="model"`、`owned_by="vllm"` 及整型 `created` 字段，且不包含 `api_base`、`api_key_ref`、`upstream_model`

#### Scenario: 无符合条件的模型时返回空列表
- **GIVEN** 当前虚拟 Key 的 `allowed_models` 为空列表，或所有已授权模型均不处于可用状态
- **WHEN** 客户端携带该虚拟 Key 调用 `GET /v1/models`
- **THEN** 返回 HTTP `200`，响应体为 `{"object": "list", "data": []}` 且响应头包含 `X-Maas-Trace-Id`

### Requirement: 数据面模型列表按 Key 权限、合规等级与健康状态过滤 (GW-03, REG 场景 1)
`GET /v1/models` 返回的模型列表 MUST 同时满足三项过滤条件：模型健康状态为 `active`（排除 `disabled` 与 `degraded`）；模型 `model_id` 命中虚拟 Key 的 `allowed_models` 白名单（支持通配符 `"*"`）；模型 `compliance_level` 不高于虚拟 Key 的 `max_compliance_level`（按 `L1_PUBLIC < L2_INTERNAL < L3_CONFIDENTIAL` 顺序比较）。

#### Scenario: 排除未授权模型与 disabled 或 degraded 模型
- **GIVEN** 注册表中存在 `qwen-14b-private`（`active`）、`deepseek-r1`（`active`）、`legacy-model`（`disabled`）和 `down-model`（`degraded`），虚拟 Key 的 `allowed_models` 为 `["qwen-14b-private", "legacy-model", "down-model"]` 且 `max_compliance_level="L3_CONFIDENTIAL"`
- **WHEN** 客户端携带该虚拟 Key 调用 `GET /v1/models`
- **THEN** 响应 `data` 仅包含 `qwen-14b-private`，不包含未授权的 `deepseek-r1`、已禁用的 `legacy-model` 与已降级的 `down-model`

#### Scenario: 通配符白名单与最高合规等级共同过滤
- **GIVEN** 注册表中存在 `public-fast`（`L1_PUBLIC`、`active`）、`internal-chat`（`L2_INTERNAL`、`active`）和 `qwen-14b-private`（`L3_CONFIDENTIAL`、`active`），虚拟 Key 的 `allowed_models` 为 `["*"]` 且 `max_compliance_level="L2_INTERNAL"`
- **WHEN** 客户端携带该虚拟 Key 调用 `GET /v1/models`
- **THEN** 响应 `data` 仅包含 `internal-chat` 与 `public-fast`（按 `id` 升序），不包含超出合规等级的 `qwen-14b-private`

### Requirement: 后台周期健康探测与上游可达性判定 (REG-05)

网关运行期间 SHALL 按配置周期在后台异步探测所有 `active` 与 `degraded` 纳管模型的上游健康状态（向模型上游的 `/models` 或 `/health` 端点发起探测，并在配置了 `api_key_ref` 时携带对应认证凭证）；返回 HTTP `2xx` 判定为健康，超时、连接错误、非 `2xx` 响应或密钥引用缺失判定为失败；日志与探测结果中 MUST NOT 泄露任何上游密钥明文。

#### Scenario: 周期探测健康的上游模型保持 active
- **GIVEN** 模型 `qwen-14b-private` 已注册且状态为 `active`，其上游 `/models` 端点返回 HTTP `200 OK`
- **WHEN** 后台健康检查任务完成一轮周期探测
- **THEN** `qwen-14b-private` 保持 `active` 状态且不触发冗余状态变更

#### Scenario: 探测带密钥引用的上游模型时不泄露明文密钥
- **GIVEN** 模型 `deepseek-chat` 配置了 `api_key_ref="DEEPSEEK_API_KEY"` 且运行环境中已设置对应密钥值
- **WHEN** 健康检查向上游发起探测并记录日志（无论探测成功或返回 `401`/`500`）
- **THEN** 请求携带对应的上游认证凭证，且所有日志与对外响应中均不出现明文密钥值

#### Scenario: 单个上游模型探测异常不阻塞其他模型探测
- **GIVEN** 注册表中同时存在上游连接拒绝的模型 `broken-model` 与上游正常的模型 `qwen-14b-private`
- **WHEN** 后台健康检查执行一轮探测
- **THEN** `broken-model` 被记录为探测失败，而 `qwen-14b-private` 在同一轮中正常完成探测并保持 `active`

### Requirement: 连续探测失败自动熔断为 degraded (REG-05)

当 `active` 模型在健康检查中连续失败次数达到配置阈值（默认 `3` 次）时，系统 MUST 自动将该模型状态切换为 `degraded`，持久化更新并立即同步至注册表只读视图，使路由层与数据面不再将其作为首选可用节点；若在达到阈值前出现成功探测，连续失败计数 MUST 重置为 `0`。

#### Scenario: 上游推理节点宕机自动熔断
- **GIVEN** `qwen-14b-private` 当前状态为 `active`，熔断连续失败阈值为 `3`，其上游健康检查连续 3 次超时
- **WHEN** 健康检查任务完成第 3 次探测
- **THEN** `qwen-14b-private` 状态自动切换为 `degraded`，持久化状态与注册表只读视图同步更新，路由层与数据面不再将其作为首选可用节点，直至恢复探测通过

#### Scenario: 未达阈值前探测成功重置连续失败计数
- **GIVEN** `qwen-14b-private` 状态为 `active`、熔断阈值为 `3`，此前已连续 2 次探测超时
- **WHEN** 第 3 次探测收到上游 HTTP `200 OK`，随后第 4 次探测再次超时
- **THEN** 第 3 次成功将连续失败计数重置为 `0`，第 4 次超时仅记为第 1 次失败，`qwen-14b-private` 仍保持 `active` 状态

### Requirement: 熔断模型恢复探测与自动切回 active (REG-05)

处于 `degraded` 状态的模型 SHALL 继续参与后台周期健康探测；当其连续探测成功次数达到恢复阈值（默认 `1` 次）时，系统 MUST 自动将其状态恢复为 `active`，持久化更新并立即同步至注册表只读视图。

#### Scenario: 故障上游恢复后模型自动切回 active
- **GIVEN** `qwen-14b-private` 因连续超时已熔断为 `degraded`，恢复阈值为 `1`，且上游推理节点已恢复并返回 HTTP `200 OK`
- **WHEN** 后台健康检查任务完成下一次探测
- **THEN** `qwen-14b-private` 状态自动恢复为 `active`，持久化状态与注册表只读视图同步更新，重新作为可用模型对外提供服务

#### Scenario: 恢复阈值大于 1 时需连续成功达标才恢复
- **GIVEN** `qwen-14b-private` 状态为 `degraded` 且恢复阈值配置为 `2`
- **WHEN** 第 1 次探测返回 HTTP `200 OK`，第 2 次探测再次返回 HTTP `200 OK`
- **THEN** 第 1 次探测后仍保持 `degraded`，第 2 次探测完成后状态自动恢复为 `active`

### Requirement: 禁用与已删除模型的健康检查状态保护 (REG-05)

后台周期健康探测 MUST 跳过处于 `disabled` 状态的模型，不得将其自动切换为 `active` 或 `degraded`；若模型在探测进行期间被管理员手动设为 `disabled` 或删除，探测完成后的状态写回 MUST 不覆盖 `disabled` 状态且不得重新创建已删除记录。

#### Scenario: 后台周期探测跳过 disabled 状态模型
- **GIVEN** 模型 `qwen-14b-private` 已被管理员通过控制面设为 `disabled`，且其上游接口当前返回 HTTP `200 OK`
- **WHEN** 后台健康检查执行一轮周期探测
- **THEN** 系统不向该模型上游发起周期探测，其状态始终保持为 `disabled`

#### Scenario: 探测期间模型被手动禁用或删除时不覆盖人工状态
- **GIVEN** 后台健康检查正在探测 `active` 模型 `qwen-14b-private` 且该次探测将触发熔断
- **WHEN** 在探测请求返回前，管理员通过控制面将该模型设为 `disabled`（或将其删除）
- **THEN** 探测完成后系统放弃状态写回，模型保持 `disabled`（或保持已删除状态）

### Requirement: 控制面手动触发单模型健康检查 (REG-05, PRD §5.2)

系统 SHALL 提供 `POST /admin/v1/models/{model_id}/healthcheck` 端点（需有效 Admin Master Token 鉴权），立即对指定模型执行一次上游健康探测并返回 HTTP `200 OK` 及探测结果（含 `model_id`、`healthy`、`health_status`、`previous_status`、`latency_ms`、`checked_at` 及失败时的脱敏 `error`），响应头携带 `X-Maas-Trace-Id`；鉴权失败返回 `401`（`code: "invalid_admin_token"`），模型不存在返回 `404`（`code: "model_not_found"`）；对 `disabled` 模型执行手动探测返回探测结果但 MUST NOT 自动改变其 `disabled` 状态。

#### Scenario: 管理员手动触发健康检查返回 200 并反馈实时状态
- **GIVEN** 管理员持有有效的 Admin Master Token，模型 `qwen-14b-private` 当前状态为 `degraded`（恢复阈值为 `1`）且上游已恢复返回 HTTP `200 OK`
- **WHEN** 管理员调用 `POST /admin/v1/models/qwen-14b-private/healthcheck`
- **THEN** 网关返回 HTTP `200 OK`，响应头包含 `X-Maas-Trace-Id`，响应体包含 `model_id="qwen-14b-private"`、`healthy=true`、`previous_status="degraded"`、`health_status="active"`、`latency_ms >= 0`、`checked_at` 与 `error=null`，且模型状态已持久化并同步到只读视图

#### Scenario: 管理员手动探测对已禁用模型不自动变更状态
- **GIVEN** 管理员持有有效的 Admin Master Token，模型 `qwen-14b-private` 当前状态为 `disabled` 且上游返回 HTTP `200 OK`
- **WHEN** 管理员调用 `POST /admin/v1/models/qwen-14b-private/healthcheck`
- **THEN** 网关返回 HTTP `200 OK` 且 `healthy=true`，但 `previous_status` 与 `health_status` 均保持 `"disabled"`，不自动启用该模型

#### Scenario: 手动探测不存在的模型返回 404
- **GIVEN** 管理员持有有效的 Admin Master Token，注册表中不存在 `missing-model`
- **WHEN** 管理员调用 `POST /admin/v1/models/missing-model/healthcheck`
- **THEN** 网关返回 HTTP `404 Not Found`，响应体为 OpenAI 错误格式且 `error.type` 为 `"invalid_request_error"`、`error.code` 为 `"model_not_found"`，响应头包含 `X-Maas-Trace-Id`

#### Scenario: 未携带有效 Admin Master Token 调用手动健康检查返回 401
- **GIVEN** 网关已配置有效的 Admin Master Token
- **WHEN** 客户端不携带 `Authorization` 头或携带错误 Token 调用 `POST /admin/v1/models/qwen-14b-private/healthcheck`
- **THEN** 网关返回 HTTP `401 Unauthorized`，响应体为 OpenAI 错误格式且 `error.type` 为 `"authentication_error"`、`error.code` 为 `"invalid_admin_token"`，不触发上游探测请求
