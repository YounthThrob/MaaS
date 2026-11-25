# Spec Delta: model-registry

## Purpose

为 MaaS Gateway 模型注册表提供上游推理节点与外部模型 API 的周期健康探测、连续失败自动熔断、故障恢复自动切回以及控制面手动单模型探测能力，确保故障节点及时摘除、业务请求不持续打到宕机上游。

## ADDED Requirements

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
