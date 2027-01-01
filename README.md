# Smart Product Python Agent

Smart Product System 的独立 Python 智能体服务基础项目，使用 FastAPI、LangChain、LangGraph 和 Nacos。当前只验证服务发现、Java 调用和百炼模型访问，不承载实际交易或会员 AI 业务。

## 当前能力

- FastAPI 健康检查、内部凭证校验和消息回显。
- Nacos 启动注册、定时心跳、失败重试和关闭注销。
- 单节点 `StateGraph`，支持普通模型问答和结构化商品意图输出。
- Java `ai-service` 通过 `agent-service` 服务名调用 Python。
- Python 官方 MCP 客户端通过 SSE 发现并调用 Java `agentEcho` Tool。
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
└─ discovery.py     # Nacos 注册、心跳和注销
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

MCP Server 默认关闭，仅在实验启动时通过 `MCP_SERVER_ENABLED=true` 开启。当前端点只用于回环地址实验，生产启用需要鉴权和访问保护。

## 当前边界

- 不接现有会员聊天、购物车、订单或支付流程。
- 不执行真实交易，不做模型压力测试。
- 不安装向量数据库、RAG 工具或 LangSmith 集成。
- 后续再在此基础上增加 LangGraph 节点、状态模型和受控业务调用。
