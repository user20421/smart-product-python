# Smart Product Python Agent

[返回后端项目总览](../smart-product-system/README.md)

Smart Product System 的独立 Python 智能体服务，使用 FastAPI、LangChain、LangGraph、MCP 和 Nacos。当前核心应用是**智能售后助手**：读取真实售后资料，通过初审模型与评审模型生成通过、拒绝或转人工建议，并在严格业务规则下执行。

## 当前能力

- 初审模型理解用户退款理由、提取疑点并生成简短总结。
- 评审模型检查初审依据、逻辑和总结质量，最多要求三轮修订。
- 明确违规可拒绝；金额不超过配置上限且满足全部低风险规则时才可能成为自动通过候选；其余转人工。
- `PREVIEW` 自动分批预审但不执行；`SINGLE_AUTO` 由管理员逐笔触发并自动处理；`ALL_AUTO` 后台持续处理；`DISABLED` 不调用模型。默认停用。
- Python 官方 MCP 客户端通过 SSE 调用 Java 工具，获取业务事实、执行审批、只读对账及追加审计。
- Redis 保存审核预览和原子状态；MySQL 保存不可变审核时间线。
- Nacos 启动注册、定时心跳、失败重试和关闭注销。

默认监听 `127.0.0.1:8090`，Nacos 服务名为 `agent-service`。模型不负责认定金额、库存、支付或订单状态，这些事实始终来自 Java 业务服务。

## 技术版本

- Python `3.12`
- FastAPI `0.170.9`
- Uvicorn `0.58.0`
- LangChain `1.7.1`
- LangGraph `1.3.6`
- `langchain-openai` `1.8.11`
- MCP Python SDK `2.4.1`

`requirements.txt` 记录主要直接依赖，`requirements.lock` 锁定完整依赖版本。Windows 专用依赖带平台标记，Linux 容器使用同一锁文件安装。

## 目录结构

```text
app/
├─ main.py               # FastAPI 入口、健康检查和启动恢复
├─ agent.py              # 通用模型问答实验
├─ config.py             # 环境变量配置
├─ security.py           # 内部凭证与管理员身份校验
├─ discovery.py          # Nacos 注册、心跳和注销
├─ mcp_client.py         # MCP 会话复用、超时和错误转换
└─ after_sales/
   ├─ api.py             # 智能售后内部接口
   ├─ graph.py           # LangGraph 初审、评审、修订和结束路由
   ├─ model.py           # 真实模型调用、结构化输出和证据校验
   ├─ models.py          # 审核与评审数据契约
   ├─ service.py         # 决策、确认、取消、执行和只读复核
   ├─ scheduler.py       # 自动预审/全量审核的分批调度、限额与停止
   ├─ store.py           # Redis 状态、CAS、互斥、每日限额与中断扫描
   └─ usage.py           # 模型调用、失败及输入/输出 Token 的每日统计
scripts/
├─ after_sale_assistant_smoke.py  # 真实业务与模型验收
└─ mcp_echo_client.py             # Java MCP Tool 连通性实验
deploy/docker/agent.Dockerfile    # 非 root 容器镜像
```

## 创建环境

```bash
conda env create -f environment.yml
```

环境已存在时更新依赖：

```bash
conda run -n smart-product-python python -m pip install -r requirements.lock
```

项目只使用 `conda-forge` 创建 Python 环境，不需要修改全局 Conda 频道配置。

## 配置与启动

```bash
cp .env.example .env
conda run -n smart-product-python python -m uvicorn app.main:app --host 127.0.0.1 --port 8090
```

填写 `ALIYUN_API_KEY`，并按环境调整 Nacos、Redis 和内部服务凭证。真实 `.env` 不提交 Git。

主要配置：

- `APP_NAME`、`APP_HOST`、`APP_PORT`、`APP_VERSION`
- `NACOS_SERVER_ADDR`、`NACOS_NAMESPACE`、`NACOS_GROUP`
- `NACOS_USERNAME`、`NACOS_PASSWORD`、`NACOS_DISCOVERY_ENABLED`
- `NACOS_CONFIG_ENABLED`、`NACOS_CONFIG_REQUIRED`、`NACOS_CONFIG_DATA_ID`、`NACOS_CONFIG_TIMEOUT_SECONDS`
- `NACOS_DISCOVERY_IP`：向 Nacos 广告的可访问地址；本地默认回退到 `APP_HOST`，容器设为 `agent-service`
- `INTERNAL_SERVICE_TOKEN`：必须与 Java 内部服务凭证一致
- `REDIS_HOST`、`REDIS_PORT`、`REDIS_PASSWORD`、`REDIS_DATABASE`
- `JAVA_MCP_SSE_URL`、`MCP_TOOL_TIMEOUT_SECONDS`、`MCP_AFTER_SALE_WRITE_TIMEOUT_SECONDS`
- `AFTER_SALE_REVIEW_TTL_SECONDS`、`AFTER_SALE_EXECUTION_TIMEOUT_SECONDS`
- `AFTER_SALE_AUTO_SCHEDULER_ENABLED`、`AFTER_SALE_AUTO_ADMIN_ID`
- `AFTER_SALE_AUTO_INTERVAL_SECONDS`、`AFTER_SALE_AUTO_BATCH_SIZE`、`AFTER_SALE_AUTO_DAILY_LIMIT`
- `ALIYUN_API_KEY`、`OPENAI_BASE_URL`、`OPENAI_MODEL`；后端 Compose 使用独立的 `AGENT_OPENAI_BASE_URL` 注入 Python 地址，避免与 Java 地址格式混用

默认模型为 `qwen4-max`，温度 0、非思考模式。单次模型调用超时 30 秒，不自动重试，避免重复消耗额度。

启动时会读取 Nacos 中 `agent-service.yaml` 的非敏感白名单配置，包括模型、超时、预览期限和调度参数。优先级为：**进程环境变量 > Nacos > 本地 `.env` > 默认值**。本地读取失败会使用本地配置；生产通过 `NACOS_CONFIG_REQUIRED=true` 强制读取成功。当前配置在启动时固定，修改 Nacos 后重启 Python 实例，不默认提供动态监听。密钥、内部凭证和基础设施地址不从 Nacos 下发。

Nacos 开启鉴权时，客户端通过 `/nacos/v3/auth/user/login` 获取并缓存访问令牌，配置读取、实例注册、心跳和注销共用该鉴权方式，日志不输出凭证或令牌。

## 审核调用链

```text
管理员浏览器
→ Gateway 管理员认证与订单权限
→ Java ai-service /api/admin/after-sales/assistant
→ Python /api/agent/after-sales
→ 带 X-Internal-Token 和 X-Admin-Id 的 MCP 调用
→ Java 售后 MCP 工具
→ order-service 内部接口与 MySQL
```

原始管理员 token 不进入 Python、MCP 或日志。Python 只接收 Java 已验证的管理员 ID，所有内部接口仍校验服务凭证。

## 决策与安全边界

1. Java 聚合订单、支付、售后明细、历史申请和当前配置，并计算硬性规则建议。
2. 初审模型只输出结构化建议、证据引用和总结；证据 ID 必须存在于资料白名单，总结中的数字必须来自真实资料。
3. 评审模型返回 `PASS`、`REVISE` 或 `MANUAL`。修订最多三轮，模型异常、结构错误或评审仍不合格均转人工。
4. 模型只能降低自动化等级，不能把 Java 判定的高风险或违规申请升级为自动通过。
5. 默认自动通过金额上限为 `100.00` 元，超过即转人工；100 元整仍需通过其他全部规则。
6. 确认或自动执行前重新读取售后状态与版本。自动执行还会复核当前模式和 Java 策略。
7. 执行异常先只读对账，不自动重放写操作；结果未知时由管理员刷新或交由现有售后恢复任务处理。

审核预览默认保留 30 分钟。重复审核和确认使用 Redis 原子状态与互斥控制；Redis 故障时明确失败，不使用进程内状态替代。每次状态变化通过 MCP 追加到订单库 `after_sale_review_audit`，便于事后追踪和补偿。

`PREVIEW` 和 `ALL_AUTO` 共用后台调度器，默认每 30 秒领取最多 2 笔、每日最多 100 笔。Java 待审查询通过自动模式审计排除已处理申请，Redis 原子状态防止多实例同时分析同一申请；切换到 `ALL_AUTO` 时，有效预审结果可复用并直接进入 Java 执行复核。切换为 `SINGLE_AUTO` 或 `DISABLED` 后不再领取新任务，已发起执行仍按只读复核处理。

模型 `riskFlags` 只能输出白名单中的固定代码，不能附带自由技术表达式；前端映射为中文，原始代码保留在折叠技术详情和审计中。

模型调用通过 LangChain 回调采集次数、失败次数和输入/输出 Token，按中国业务日期保存到 Redis，默认保留 48 小时。统计写入失败不影响审核。管理端状态接口同时返回 Java/MySQL 的今日审核结果、Python 调度运行状态及 Redis 任务和模型用量。

## 接口验证

```bash
curl http://127.0.0.1:8090/healthz
curl http://127.0.0.1:8090/api/agent/health
```

Nacos 实例列表：

```text
http://127.0.0.1:8848/nacos/v1/ns/instance/list?serviceName=agent-service&groupName=DEFAULT_GROUP
```

Java 通过 Nacos 调用 Python 的显式测试：

```bash
cd ../smart-product-system
AGENT_SMOKE_ENABLED=true ./mvnw -pl ai-service -am \
  -Dtest=AgentClientIntegrationTest -Dsurefire.failIfNoSpecifiedTests=false test
```

未设置 `AGENT_SMOKE_ENABLED=true` 时，该外部依赖测试自动跳过。

## 智能售后真实验收

先启动基础设施、六个 Java 服务及本服务，并以 `MCP_SERVER_ENABLED=true` 启动 Java `ai-service`。然后执行：

```bash
conda run --no-capture-output -n smart-product-python python scripts/after_sale_assistant_smoke.py all
```

也可选择 `review-only`、`auto-approve`、`auto-reject`、`high-amount`、`evidence`、`disabled` 或 `preview-to-all`；最后一种验证复用预审结果且审核 ID、创建时间保持不变。脚本会真实调用模型和完整管理链路，覆盖预审后人工同意、自动通过、自动拒绝、高额转人工、证据不足和停用模式；使用隔离测试数据，结束后恢复库存并清理订单、审计和 Redis 状态。运行前确保模型额度可用。

## Java MCP Tool 实验

```bash
conda run -n smart-product-python python scripts/mcp_echo_client.py
```

客户端连接 `JAVA_MCP_SSE_URL`，执行 `list_tools` 并调用 `agentEcho`。MCP Server 默认关闭，智能售后或实验启动时设置 `MCP_SERVER_ENABLED=true`；端点由 Java `McpSecurityFilter` 校验内部凭证。

## 容器部署

在后端项目执行完整容器编排：

```bash
cd ../smart-product-system
docker compose -f compose.yaml -f compose.deploy.yaml up -d --build agent-service
```

Compose 使用 Python 3.12、锁定依赖、UID/GID `10001` 非 root 用户及 `/healthz` 健康检查，并配置容器内 Nacos、Redis 和 MCP 地址。生产镜像与必需密钥由后端 `compose.prod.yaml` 管理。

## 当前边界

- 不接管会员 AI 对话，也不让模型直接访问数据库或生成业务事实。
- 不做模型压力测试，不安装向量数据库、RAG 工具或 LangSmith 集成。
- 支付、退款和物流仍为项目既有模拟实现；智能审核复用传统售后业务，不另建退款链路。
