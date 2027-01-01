# Smart Product Python Agent

Smart Product System 的独立 Python 智能体服务，使用 FastAPI、LangChain、LangGraph 和 Nacos。当前承载运营巡检、摘要缓存和受控索引动作，不接入实际交易或会员 AI 业务。

## 当前能力

- FastAPI 健康检查、内部凭证校验和消息回显。
- Nacos 启动注册、定时心跳、失败重试和关闭注销。
- 单节点 `StateGraph`，支持普通模型问答和结构化商品意图输出。
- Java `ai-service` 通过 `agent-service` 服务名调用 Python。
- Python 官方 MCP 客户端通过 SSE 发现并调用 Java `agentEcho` Tool。
- `ops-inspection` 支持库存、售后和搜索只读巡检，以及最近报告与部分失败降级。
- 索引重建支持预览、确认、取消、执行后复检和 Redis 原子状态流转。
- 模型异常、额度耗尽和限流的明确 HTTP 降级响应。

默认监听 `127.0.0.1:8090`，Nacos 服务名为 `agent-service`。

## 技术版本

- Python `3.12`
- FastAPI `0.170.9`
- MCP Python SDK `2.4.1`
- Uvicorn `0.58.0`
- LangChain `1.7.1`
- LangGraph `1.3.6`
- `langchain-openai` `1.8.11`
- `langchain-core` `1.9.8`

`requirements.txt` 记录主要直接依赖，`requirements.lock` 记录本次验证通过的完整依赖版本。`langgraph` 的版本通过包元数据读取，不使用不存在的 `langgraph.__version__` 属性。

## 目录结构

```text
app/
├─ main.py          # FastAPI 接口、内部鉴权与模型异常降级
├─ agent.py         # ChatOpenAI 与单节点 StateGraph
├─ config.py        # 环境变量配置
├─ security.py      # 内部凭证与管理员身份校验
├─ discovery.py     # Nacos 注册、心跳和注销
└─ ops_inspection/  # 巡检 MCP 客户端、报告生成、状态降级、定时任务与摘要缓存
.env.example        # 非敏感配置示例
requirements.txt   # 主要直接依赖
requirements.lock  # 完整锁定依赖
environment.yml    # Conda 环境
scripts/
└─ mcp_echo_client.py  # Python 调用 Java MCP Tool 的 SSE 客户端
```

## 创建环境

在本目录执行：

```bash
conda env create -f environment.yml
```

如果 `smart-product-python` 环境已经存在，更新依赖：

```bash
conda run -n smart-product-python python -m pip install -r requirements.lock
```

项目只使用 `conda-forge` 创建 Python 环境，不需要修改全局 Conda 频道配置。

## 配置

```bash
cp .env.example .env
```

填写 `ALIYUN_API_KEY`，并根据部署环境调整 Nacos 与内部服务凭证。也可以直接使用进程环境变量，真实 `.env` 不会提交 Git。

主要配置：

- `APP_NAME`、`APP_HOST`、`APP_PORT`、`APP_VERSION`
- `NACOS_SERVER_ADDR`、`NACOS_NAMESPACE`、`NACOS_GROUP`
- `NACOS_USERNAME`、`NACOS_PASSWORD`
- `NACOS_DISCOVERY_ENABLED`、`NACOS_HEARTBEAT_SECONDS`
- `INTERNAL_SERVICE_TOKEN`
- `ALIYUN_API_KEY`、`OPENAI_BASE_URL`、`OPENAI_MODEL`

百炼 Python OpenAI SDK 的基础地址为：

```text
https://dashscope.aliyuncs.com/compatible-mode/v1
```

Java Spring AI 使用独立的 completions path 配置，两套地址不能机械复制。

## 启动

```bash
conda run -n smart-product-python python -m uvicorn app.main:app --host 127.0.0.1 --port 8090
```

服务启动时会注册到 Nacos。Nacos 暂时不可用不会阻止 FastAPI 启动，后台会继续重试；关闭服务时会尝试注销实例。

## 接口验证

健康检查：

```bash
curl http://127.0.0.1:8090/healthz
curl http://127.0.0.1:8090/api/agent/health
```

消息回显，替换 `<内部服务凭证>`：

```bash
curl -X POST http://127.0.0.1:8090/api/agent/echo \
  -H "Content-Type: application/json" \
  -H "X-Internal-Token: <内部服务凭证>" \
  -d '{"message":"hello-agent"}'
```

Nacos 实例列表：

```text
http://127.0.0.1:8848/nacos/v1/ns/instance/list?serviceName=agent-service&groupName=DEFAULT_GROUP
```

## 模型验证

普通自然语言问答：

```bash
curl -X POST http://127.0.0.1:8090/api/agent/chat \
  -H "Content-Type: application/json" \
  -H "X-Internal-Token: <内部服务凭证>" \
  -d '{"message":"请用一句简短的话说明微服务的作用。","json_mode":false}'
```

商品详情结构化输出：

```bash
curl -X POST http://127.0.0.1:8090/api/agent/chat \
  -H "Content-Type: application/json" \
  -H "X-Internal-Token: <内部服务凭证>" \
  -d '{"message":"华为 Mate 80 多少钱","json_mode":true}'
```

结构化结果包含 `count`、`intent`、`params` 和 `answer`。例如商品详情应返回 `PRODUCT_DETAIL`，商品名称或 SPU 编号放在 `params.keyword` 中。

默认模型为 `qwen4-max`，使用非思考模式。真实 API Key 只从环境变量或本地 `.env` 读取，不写入代码、日志或 Git。

## Java 连通性测试

先启动本 Python 服务和现有 Nacos，再在 `../smart-product-system` 的 Git Bash 中执行：

```bash
AGENT_SMOKE_ENABLED=true ./mvnw -pl ai-service -am \
  -Dtest=AgentClientIntegrationTest \
  -Dsurefire.failIfNoSpecifiedTests=false test
```

测试通过 Nacos 发现 `agent-service`，检查 `/health` 和 `/echo`。未设置 `AGENT_SMOKE_ENABLED=true` 时，该外部依赖测试自动跳过，不影响日常 Maven 构建。

## Java MCP Tool 调用实验

先在 `../smart-product-system` 构建并启动带 MCP 的 Java AI 服务：

```bash
./mvnw -pl ai-service -am -DskipTests package
MCP_SERVER_ENABLED=true java -jar ai-service/target/ai-service-0.0.1-SNAPSHOT.jar
```

然后在本目录运行：

```bash
conda run -n smart-product-python python scripts/mcp_echo_client.py
```

客户端连接 `http://127.0.0.1:8088/mcp/sse`，执行 `list_tools`，再调用 `agentEcho`。预期返回：

```json
{
  "echo": "hello-from-python",
  "source": "java-mcp"
}
```

`JAVA_MCP_SSE_URL` 可覆盖服务地址，`MCP_ECHO_MESSAGE` 可修改测试消息。新版 Python SDK 使用 `result.structured_content` 读取结构化返回值。

MCP Server 默认关闭，仅在巡检或实验启动时通过 `MCP_SERVER_ENABLED=true` 开启。端点由 Java `McpSecurityFilter` 校验内部服务凭证，生产环境应限制为内网访问并替换默认凭证。

## 运营巡检助手

当前只读版本包含三类真实业务检查：

- `inventoryRisks`：按 `availableQty` 和近 7 天 `DEDUCT`、`OUTBOUND` 的绝对消耗量计算可售天数，最多返回 5 条风险记录。
- `afterSaleBacklog`：返回待审核数量、超阈值数量、最长等待小时数和最老的 5 条申请。
- `searchConsistency`：对比 MySQL 上架商品与 ES 文档数量，并返回待发布 Outbox 数量。

调用链：

```text
管理员浏览器
→ Gateway 管理员认证与 inspection 权限
→ Java ai-service /api/admin/inspections
→ Python /api/agent/inspections
→ 带 X-Internal-Token 和 X-Admin-Id 的 MCP 调用
→ 各业务服务只读接口
```

接口：

- `POST /api/admin/inspections/run`：执行一次巡检并保存最近报告。
- `GET /api/admin/inspections/latest`：读取最近报告，没有报告时返回 `data=null`。

Python 使用 `GET /latest` 对应的内部路径 `/api/agent/inspections/latest`，管理员 ID 由 Java 传递。原始管理员 token 不进入 Python、MCP 或日志。

报告包含 `SUCCESS`、`PARTIAL`、`FAILED` 三种执行状态，以及 `NONE`、`INFO`、`WARNING`、`CRITICAL` 风险级别。每个数据源独立返回成功或失败，单项失败不会拖垮整份报告。风险等级由固定规则决定，模型不参与计算。

最近报告保存到 Redis，默认保留 24 小时，Redis 不可用时使用当前进程内兜底。实际管理员巡检和普通会员拒绝访问已验证；Java 集成契约测试为 `AgentInspectionClientIntegrationTest`。

### 主动巡检与摘要

`InspectionScheduler` 默认每 3600 秒执行一次，首次延迟 300 秒，支持以下环境变量：

- `INSPECTION_SCHEDULE_ENABLED`：启停定时巡检。
- `INSPECTION_SCHEDULE_INITIAL_DELAY_SECONDS`：首次延迟秒数。
- `INSPECTION_SCHEDULE_INTERVAL_SECONDS`：执行间隔秒数。
- `INSPECTION_ADMIN_ID`：执行巡检的管理员 ID。
- `INSPECTION_SUMMARY_ENABLED`：是否允许模型生成摘要。

定时任务只执行确定性 MCP 查询，不调用模型。手动执行和定时执行通过同一个管理员锁串行，避免互相覆盖正在生成的报告。

管理员手动执行或打开最近报告时，`InspectionSummaryService` 才生成一次摘要并缓存到报告。摘要只允许使用报告中已有的数字和结论：

- 不允许编造报告外数字。
- 有风险时不允许声称“全部正常”。
- 不允许声称已经补货、重建或审核通过。
- 模型、额度或网络异常时使用固定模板。
- 已缓存摘要不会重复调用模型。

短周期临时实例已验证调度能持续执行，真实 `qwen4-max` 摘要及连续读取缓存也已验证。

### 索引重建动作

`action_models.py`、`action_store.py`、`actions.py`、`action_api.py` 和 `audit.py` 实现索引重建的预览、确认、取消、恢复、复检和持久化审计。内部接口位于 `/api/agent/inspections/actions`，Java 管理入口位于 `/api/admin/inspections/actions`：

- `GET /current`：恢复当前管理员未完结操作，不创建新预览。
- `POST /reindex/prepare`：检查数量、Outbox 和最近 5 个上架商品的名称、编号、状态与更新时间。只有存在差异且事件追平时才创建 `PENDING`，预览 5 分钟内可确认。
- `POST /{actionId}/confirm`：再次检查，通过 Redis Lua CAS 将 `PENDING` 原子转为 `EXECUTING`，记录开始时间、是否已发起执行和工具结果。同一操作只调用一次 `reindexProducts`，实际执行前必须成功写入审计。
- `POST /{actionId}/cancel`：取消 `PENDING` 不执行重建；关闭 `UNKNOWN` 只结束当前操作，不重放，之后可重新预览。
- `GET /{actionId}`：只读复检并更新数量、抽样结果、Outbox 和工具结果。`EXECUTING` 超过 120 秒会按中断处理，区分尚未执行与结果未知，不自动重放。

MySQL 与 ES 数量一致、抽样无异常且 Outbox 为零时进入 `SUCCEEDED`；否则保持 `UNKNOWN` 或明确失败。Python 启动时扫描过期 `EXECUTING` 并执行同样的只读恢复。终态和未知状态在 Redis 保留 1 小时，操作审计通过 Java 内部接口追加到商品库 `product_maintenance_audit`，包含管理员、预览、工具结果、是否已发起执行和每次状态变化时间。

动作 Redis 使用单次尝试、1 秒连接/读取超时和 2 秒总体超时，故障时返回 503，不使用内存状态兜底。一次确认内的预检、重建和首次复检复用同一个 MCP 会话，普通工具与重建分别配置超时。MCP 错误转换为明确的降级响应，缺失时间字段使用空字符串满足输出 Schema。

已验证 8 个确定性恢复场景，以及同数量内容异常、Python 进程重启、Redis 停止与恢复、完整重建和审计时间线。完整重建生成 12030 条事件，实测 184.5 秒完成，MySQL/ES 均为 10826、Outbox 为 0。

动作超时可通过 `INSPECTION_ACTION_PREVIEW_SECONDS`、`INSPECTION_ACTION_RESULT_TTL_SECONDS`、`INSPECTION_ACTION_EXECUTION_TIMEOUT_SECONDS` 和 `INSPECTION_ACTION_REDIS_TIMEOUT_SECONDS` 调整。`JAVA_SERVICE_URL` 配置审计内部接口，`MCP_TOOL_TIMEOUT_SECONDS` 与 `MCP_REINDEX_TIMEOUT_SECONDS` 分别控制工具超时。

## 当前边界

- 不接现有会员聊天、购物车、订单或支付流程。
- 不执行真实交易，不做模型压力测试。
- 不安装向量数据库、RAG 工具或 LangSmith 集成。
- 当前只开放索引重建，其他写操作仍通过传统业务页面处理。
