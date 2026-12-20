# 术语表

| 术语 | 解释 |
|---|---|
| Agent（智能体） | 能观察上下文、决定下一步动作、调用工具并根据结果继续决策的程序。本项目里由 LangGraph 图驱动。 |
| LLM / 大模型 | 负责理解自然语言、决定调用哪个工具、写最终回答的模型。本项目默认支持 DeepSeek，也提供 deterministic 的 MockProvider。 |
| Tool（工具） | 智能体可以调用的真实函数，例如查订单、创建工单、退款。工具负责真正读写数据库。 |
| Function Calling / tool_calls | 模型输出的一种结构化决定：我要调用哪个工具、参数是什么。本项目把模型返回的 tool_calls 交给执行器执行。 |
| MCP | Model Context Protocol，一套把工具暴露给 AI 客户端的协议。本项目把四个售后工具通过 MCP stdio 服务提供给外部客户端。 |
| stdio | 通过标准输入/输出通信的方式。MCP 服务不是 HTTP 服务，不监听端口；Compose 里的 mcp 容器用 stdin_open 常驻等待客户端。 |
| Mock / LLM 模式 | `AGENT_MODEL_MODE=mock` 使用确定性假模型，适合测试和评测；`llm` 模式连接真实模型，适合演示。 |
| SSE | Server-Sent Events：服务器边执行边把事件推给客户端。`/chat` 会发送 start、tool_calls、tool_result、answer、done。 |
| thread_id | 对话线程编号。同一用户同一 thread_id 的多轮对话会接续上下文。 |
| user_id | 用户编号。用于会话隔离和长期记忆隔离；目前来自请求体，真实生产应从登录态推导。 |
| checkpointer | LangGraph 的会话状态存储（SQLite），保存 messages 等状态，用于多轮对话恢复。 |
| 短期记忆 | 当前会话的消息历史 + 超长对话的滚动摘要；保存在 checkpointer 中。 |
| 滚动摘要 | 当历史消息超过 16 条时，把旧消息交给模型压缩成一条 system 摘要，只保留最近 6 条。 |
| 长期记忆 | 从多轮对话中提取出来的长期事实或偏好，保存在 `memories` 表，按 user_id 隔离。 |
| Memory kind | 长期记忆的业务分类：profile（客户画像）、preference（偏好）、issue（未解决问题）、commitment（已承诺事项）、constraint（限制）、fact（其他事实）。 |
| embedding | 把一句话编码成向量的模型。本项目默认使用 `BAAI/bge-small-zh-v1.5`（512 维）；测试使用哈希向量。 |
| 向量检索 | 把用户问题和每一条记忆都变成向量，按余弦相似度找最接近的记忆；本项目取 top 3。 |
| 余弦相似度 | 两个向量方向越一致，值越接近 1。BGE 相关记忆通常在 0.5 以上，不相关通常在 0.25~0.35。 |
| Hash 向量 | 测试/CI 使用的离线兜底方案（256 维），只反映字面重合，不理解语义。 |
| 故障注入 | 在调用工具前后人为制造故障，以验证系统能否恢复。本项目有 5 种。 |
| timeout | 工具超时：可重试服务错误。 |
| rate_limit | 工具被限流：可重试服务错误。 |
| disconnect | 工具连接中断：可重试服务错误。 |
| invalid_schema | 返回数据结构不符合预期：不可重试，也不降级。 |
| response_lost_after_side_effect | 写操作已经生效，但响应丢失。重试必须沿用同一个幂等键，否则可能重复退款/重复建工单。 |
| retry / backoff | 重试与退避：对可重试错误最多重试 3 次，等待 0.1、0.2、0.4 秒。 |
| circuit breaker（熔断器） | 同一工具连续可重试失败 3 次后暂停调用 5 秒；期间直接返回 CircuitOpenError；5 秒后允许试探。 |
| degrade（降级） | 只读工具重试耗尽后返回降级结果；写操作不允许降级，避免假装成功。 |
| idempotency_key（幂等键） | 写操作携带的业务唯一键。同一键重复请求只生效一次。 |
| 幂等 | 同一个请求执行一次和执行多次产生相同结果；退款、建工单依赖它避免重复副作用。 |
| baseline | 评测版本：不重试、不熔断、不降级、无幂等保护（工具本身仍要求幂等键）。 |
| naive | 评测版本：会重试/熔断/降级，但每次重试更换幂等键，用来暴露“重复副作用”问题。 |
| resilient | 评测版本：重试沿用同一幂等键，并启用熔断和只读降级。 |
| status | 代码根据工具执行结果计算出的本轮状态：succeeded / degraded / failed。 |
| events | 事件记录：节点事件、工具调用事件、运行开始/结束事件；可存储到 SQLite 并回放。 |
| replay | 回放：只读事件，重组某次运行的时间线，不重新调用工具、不修改数据库。 |
| baseline / resilient 对照报告 | `reports/latest.md`，对比三个版本在 20 个场景上的成功率、恢复率、重复副作用率、时延等。 |
