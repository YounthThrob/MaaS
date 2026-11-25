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
