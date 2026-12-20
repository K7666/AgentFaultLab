# AgentFaultLab：工具型智能体故障注入与可靠性评测平台

一个面向售后服务场景的**模型驱动智能体**：模型自己决定调用工具、查看工具结果、继续调用或直接回答。
项目内置故障注入、重试/退避、熔断、降级、幂等、长期记忆、MCP 服务和 20 个场景的可靠性评测。

[![CI](https://github.com/K7666/AgentFaultLab/actions/workflows/ci.yml/badge.svg)](https://github.com/K7666/AgentFaultLab/actions/workflows/ci.yml)

当前状态：**可运行**。本地测试 **86 个通过**；Ruff 通过；GitHub Actions CI 通过；Docker Compose 已验证；20 个场景 × 3 个版本共 60 条评测结果已生成到 `reports/latest.md`。

---

## 功能

- **模型自主循环**：`call_model ↔ execute_tools`，最多 6 轮，支持多工具调用
- **双模式模型**：`MockProvider`（测试/评测，确定性）和 `LLMProvider`（DeepSeek OpenAI 兼容接口）
- **4 个业务工具**：查订单、计算可退金额、建工单、退款
- **5 种故障注入**：超时、限流、断连、Schema 格式错误、响应丢失
- **可靠性机制**：指数退避重试、熔断器、只读工具降级、写操作幂等键
- **长期记忆**：真实中文 embedding 模型 + 按用户隔离；自动抽取、语义去重、top-3 检索
- **短期记忆**：LangGraph SQLite checkpointer + 滚动摘要
- **SSE 流式对话**：`/chat` 实时推送开始、工具调用、工具结果、回答、完成事件
- **MCP 服务**：把 4 个工具通过 MCP stdio 协议暴露给外部 AI 客户端
- **评测报告**：baseline / naive / resilient 三个版本对比，输出成功率、恢复率、重复副作用率等

## 为什么普通 Agent 在工具故障时不可靠

一个只有“调工具 → 写回答”的普通 Agent，在真实工具环境下会遇到：

- 超时、限流、断连时直接失败
- 服务持续不可用时仍不断调用，浪费请求并拖慢响应
- 只读查询失败时不能降级，只能把失败直接暴露给用户
- 退款已经写入但响应丢失时，盲目重试可能重复退款

本项目用四种机制兜底：

| 机制 | 做什么 |
|---|---|
| 指数退避重试 | 只对可重试服务错误重试，等待时间 0.1→0.2→0.4 秒 |
| 熔断器 | 同一工具连续失败 3 次后暂停 5 秒，防止持续无效调用 |
| 只读降级 | 只读工具重试耗尽后给出降级结果；写操作不降级 |
| 幂等键 | 写操作重试沿用同一个 `idempotency_key`，后端保证只生效一次 |

在 20 个场景的评测里，baseline 任务成功率为 50%，resilient 为 100%；naive 因重试时更换幂等键，重复副作用率为 25%。

## 架构

```text
客户端
  ├─ HTTP + SSE ──▶ FastAPI（app/api.py）
  │                    │
  │                    ▼
  │                会话层（conversation.py）
  │                    ├─ checkpointer：短期会话记忆
  │                    ├─ 滚动摘要（历史 > 16 条时压缩，保留最近 6 条）
  │                    └─ 每轮结束后自动抽取长期记忆
  │                    │
  │                    ▼
  │                LangGraph（graph.py）
  │                 START → call_model ↔ execute_tools → END
  │                          │               │
  │                          │               ├─ Provider（mock / DeepSeek）
  │                          │               ├─ FaultInjector
  │                          │               ├─ Retry / backoff
  │                          │               ├─ CircuitBreaker
  │                          │               └─ SQLite 业务表
  │                          └─ BGE top-3 记忆检索 + 注入
  │
  └─ MCP（stdio）──▶ app/mcp_server.py ──▶ 同一批业务工具
```

更完整的 MCP 流程见 [docs/mcp-flow.md](docs/mcp-flow.md)。

---

## Docker 部署（一条命令启动）

要求：已安装 Docker Desktop（含 Docker Compose）。

### 1. 准备环境变量

```powershell
Copy-Item .env.example .env
```

然后编辑 `.env`：

- 想使用真实 DeepSeek：设置 `AGENT_MODEL_MODE=llm`，并填写 `DEEPSEEK_API_KEY`
- 只想本地演示：保持 `AGENT_MODEL_MODE=mock`（不需要 API Key）
- 长期记忆默认使用 BGE 中文模型；镜像构建时已下载进镜像

### 2. 启动 API + MCP

```powershell
docker compose up -d --build
```

服务：

| 服务 | 说明 | 端口 |
|---|---|---|
| `api` | FastAPI + SSE 对话服务 | `8000`，映射到宿主机 |
| `mcp` | MCP stdio 服务端，常驻等待客户端连接 | 不监听网络端口 |

第一次启动或代码变化后加 `--build`；Docker 层有缓存时构建很快。

### 3. 确认启动成功

```powershell
docker compose ps
Invoke-RestMethod http://localhost:8000/health
```

应该看到 API 为 `healthy`，`/health` 返回 `{"status":"ok"}`。

查看日志：

```powershell
docker compose logs -f api
```

### 4. 测试对话

```bash
curl -N -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"帮我查一下订单 order-001 的状态","user_id":"u1","thread_id":"t1"}'
```

在 Windows PowerShell 5.1 中，直接把中文 JSON 放进 `-d` 容易受编码影响；可以先把这段 JSON 用 UTF-8 写入临时文件，再用 `curl.exe --data-binary "@文件"` 发送，或使用 Python 客户端发请求。

SSE 正常事件顺序：

```text
start → tool_calls → tool_result → answer → done
```

> **无 API Key 的 Mock 演示**：将 `.env` 中 `AGENT_MODEL_MODE` 设为 `mock` 后，不需要 API Key。
> 此时 `/chat` 的 `message` 要写命令式语句，例如 `get_order order-001`；自然语言对话需要 `llm` 模式。

### 5. 数据卷

- 数据库和场景状态都保存在命名卷 `agentfault-data` 中，挂载到容器的 `/app/data`
- `docker compose down`：停止并删除容器，**保留数据卷**
- `docker compose down -v`：连数据卷一起删除（**会清空订单、工单、退款、会话和记忆**，谨慎使用）
- 如果这个卷曾经用 `docker run` 创建过，第一次 `docker compose up` 会提示“volume already exists but was not created by Docker Compose”。这是提示，不是报错；Compose 会直接复用这个卷，数据不会丢。

### 6. MCP 服务

Compose 里的 `mcp` 运行的是 stdio 服务：

```powershell
docker compose ps
docker compose logs -f mcp
```

MCP 不通过 HTTP 端口访问。要在 MCP 客户端里接它，可以让客户端启动下面这个 stdio 命令：

```text
docker run -i --rm --env-file .env ^
  -v agentfault-data:/app/data ^
  agent-fault-lab:dev python -m app.mcp_server
```

（上例是 Windows `cmd` 换行写法；PowerShell/Linux 把行连接符改成对应写法即可。）

---

## 本地开发

推荐 Python 3.12。

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
.\venv\Scripts\python.exe -m pytest
```

启动 API：

```powershell
.\venv\Scripts\python.exe -m uvicorn app.api:app --reload
```

运行评测：

```powershell
.\venv\Scripts\python.exe -m scripts.run_eval
```

评测脚本会自动强制 `AGENT_MODEL_MODE=mock` 和 `AGENT_EMBEDDING_MODE=hash`，保证结果可复现。
运行后生成 `reports/latest.md` 和 `reports/latest.json`。

Ruff：

```powershell
.\venv\Scripts\python.exe -m ruff check .
```

> 首次使用 BGE 模型时，本地需要下载 `BAAI/bge-small-zh-v1.5`。
> 国内网络可以在 `.env` 中设置 `HF_ENDPOINT=https://hf-mirror.com`；Docker 镜像构建默认使用该镜像地址。

---

## 配置项

| 变量 | 默认值 | 说明 |
|---|---|---|
| `AGENT_MODEL_MODE` | `mock`（代码默认） | `mock` = 确定性假模型；`llm` = 调用真实模型 |
| `DEEPSEEK_API_KEY` | 无 | `AGENT_MODEL_MODE=llm` 时必填 |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | OpenAI 兼容服务地址 |
| `AGENT_MODEL` | `deepseek-chat` | 模型名 |
| `AGENT_EMBEDDING_MODE` | `bge` | `bge` = 本地中文语义向量；`hash` = 测试/CI 兜底 |
| `AGENT_EMBEDDING_MODEL` | `BAAI/bge-small-zh-v1.5` | embedding 模型 |
| `AGENT_EMBEDDING_CACHE_DIR` | 项目根 `fastembed_cache/` | 模型缓存目录 |
| `AGENTFAULT_DB` | `<项目根>/data/agent_fault_lab.db` | SQLite 数据库路径；Compose 固定为 `/app/data/agent_fault_lab.db` |
| `HF_ENDPOINT` | 构建参数，默认 `https://hf-mirror.com` | Docker 构建下载 BGE 模型时的 HuggingFace 镜像 |

**安全说明**：`.env` 已被 `.gitignore` 和 `.dockerignore` 排除，不会进入镜像；Docker 运行时通过 `env_file` / `--env-file` 传入。
注意 `docker inspect` 可以看到容器环境变量，密钥不要随意分享容器 inspect 输出。

---

## API

### `GET /health`

```json
{"status": "ok"}
```

### `POST /chat`

请求体：

```json
{
  "message": "帮我查一下订单 order-001 的状态",
  "user_id": "u1",
  "thread_id": "t1"
}
```

- `message` 必填
- `user_id` 用于会话隔离和长期记忆隔离，默认 `default`
- `thread_id` 用于同一用户的对话线程，不传则自动生成

返回 `text/event-stream` SSE 事件：

| 事件 | 说明 |
|---|---|
| `start` | 本轮开始（含 `run_id`） |
| `tool_calls` | 模型决定调用哪些工具 |
| `tool_result` | 工具返回的真实结果 |
| `answer` | 模型写的最终回答 |
| `done` | 本轮结束（含最终 `status`） |
| `error` | 流式处理异常 |

`status` 取值：

- `succeeded`：本轮至少有一次工具成功执行
- `degraded`：只读工具失败后走了降级
- `failed`：工具失败、模型没调用工具、超过 6 轮或模型/流程异常

详细执行逻辑见 `app/agent/graph.py`、`app/agent/nodes.py`、`app/agent/conversation.py`。

---

## 评测结果

20 个场景（4 个无故障基线 + 3 个业务规则 + 13 个故障注入）× 3 个版本 = 60 条结果：

| 版本 | 任务成功率 | 故障恢复率 | 重复副作用率 | P95 时延 |
|---|---:|---:|---:|---:|
| baseline | 50.00% | 0.00% | 0.00% | 7 ms |
| naive | 85.00% | 57.14% | 25.00% | 705 ms |
| resilient | 100.00% | 100.00% | 0.00% | 705 ms |

完整指标、逐场景结果和 `git_commit` 见 [reports/latest.md](reports/latest.md) 与 `reports/latest.json`。

三个版本的差异：

- `baseline`：不重试、不熔断、不降级
- `naive`：会重试、熔断、降级，但每次重试都换新的幂等键 → 响应丢失时会产生重复副作用
- `resilient`：重试时沿用同一幂等键，加上熔断和只读降级

### 一个响应丢失但副作用已完成的案例

场景 `response_lost_refund_once`：

```text
请求：create_refund order-001 400 rf-lost-1
故障：退款已写入数据库，但响应丢失 1 次（response_lost_after_side_effect）
```

| 版本 | 实际行为 | 结果 |
|---|---|---|
| baseline | 不重试，看到响应丢失 | 状态 `failed`；但退款已经 +1（副作用已经发生） |
| naive | 换一个新的幂等键重试 | 状态 `succeeded`，但退款 +2，评测判未达标 |
| resilient | 用同一个幂等键重试 | 后端识别为同一笔退款，退款只 +1，评测达标 |

这个场景说明了“模型说成功”与“真实副作用”是两回事，也说明了幂等键为什么必须在重试时保持不变。

---

## MCP 工具

MCP 服务端提供 4 个工具，与内部 Agent 使用同一套领域函数：

- `get_order(order_no)`
- `calculate_refund_amount(order_no)`
- `create_ticket(order_no, reason, idempotency_key)`
- `create_refund(order_no, amount_cents, idempotency_key)`

---

## 目录结构

```text
app/
  api.py                  FastAPI / SSE 入口
  agent/                  状态、节点、图、会话、Provider
  memory.py               BGE/hash 向量记忆（SQLite + 余弦检索）
  reliability/            故障注入、执行器、熔断器、错误分类
  observability/          事件采集、存储、回放
  evaluation/             场景、运行器、指标、报告
  mcp_server.py           MCP stdio 服务端
  mcp_client.py           MCP 客户端工具
scenarios/                20 个 YAML 场景
scripts/run_eval.py       一键评测
tests/                    86 个测试
reports/                  最新评测报告
.github/workflows/ci.yml  GitHub Actions：Ruff + Pytest + Docker build
docs/mcp-flow.md          MCP 调用流程
docs/glossary.md          项目术语表
docs/demo-script.md       2~3 分钟演示视频脚本
Dockerfile                镜像构建
docker-compose.yml        API + MCP 编排
```

---

## 已知边界

- 当前 `status` 是“单次运行的执行状态”：如果模型直接依据历史消息或记忆回答、没有调用工具，该轮可能被标为 `failed`；多工具场景下“曾有一次成功”也可能掩盖后面的写失败。生产使用时应按业务目标细化成功判定。
- `user_id` 目前由请求体传入；真实多用户系统应从登录态/鉴权系统推导。
- 响应丢失场景依赖“同一幂等键重试”和后端幂等约束；高风险资金操作建议再对接支付台账查询。
- 长期记忆抽取是模型调用，可能提取错误；生产环境建议保留来源、置信度和人工/规则校验。
- 当前存储为单机 SQLite；高并发、多实例部署时需要替换为独立的数据库服务。
- 目前未接入专门的向量数据库；数据量增长后可替换 `search_memories()` 内部实现。

## 后续计划

- 接入真实登录鉴权，由登录态推导 `user_id`，而不是由请求体传入
- 为资金操作增加支付台账/外部系统核对，特别是 `UnknownOutcomeError` 场景
- 在最终回答前增加证据核对节点，避免模型文案与真实工具结果不一致
- 引入 OpenTelemetry/Phoenix 等生产级可观测性（当前已有事件记录与回放）
- 规模增长后迁移到独立数据库与向量检索服务
- 用 GitHub Actions 自动构建并发布镜像到容器仓库
