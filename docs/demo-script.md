# 2~3 分钟演示视频脚本

> 目标：向面试官展示“模型自主循环 + 工具故障恢复 + 幂等 + 评测证据”，而不是只展示一个普通聊天机器人。
> 录屏前先确认 Docker Desktop 已启动，项目根目录为 `D:\智能体项目\AgentFaultLab`，不要展示 `.env` 或任何 API Key。

## 0:00–0:20 展示项目定位

画面：GitHub 仓库首页或 README。

口播：

> 这是一个面向电商售后的工具型智能体。模型可以自己查订单、算可退金额、建工单、退款；我给它加了故障注入和可靠性机制，并用 20 个场景对比三个版本。

## 0:20–0:50 展示 Docker Compose 启动

画面：PowerShell。

```powershell
cd D:\智能体项目\AgentFaultLab
docker compose ps
Invoke-RestMethod http://localhost:8000/health
```

口播：

> 项目已经用 Docker Compose 编排成 API 和 MCP 两个服务。API 对外提供 SSE 对话，MCP 服务暴露同一批售后工具。数据通过命名卷持久化。

可以补充：浏览器打开 `http://localhost:8000/docs` 展示 `/chat` 和 `/health`。

## 0:50–1:30 展示真实对话与工具循环

画面：PowerShell 发送真实模型请求，展示 SSE。

```powershell
$bodyPath = Join-Path $env:TEMP "demo-chat.json"
$json = '{"message":"帮我查一下订单 order-001 的当前状态，并算一下最多能退多少钱","user_id":"demo-video","thread_id":"demo-1"}'
[System.IO.File]::WriteAllText($bodyPath, $json, (New-Object System.Text.UTF8Encoding($false)))
curl.exe -N -s -X POST "http://localhost:8000/chat" -H "Content-Type: application/json; charset=utf-8" --data-binary "@$bodyPath"
Remove-Item $bodyPath
```

口播重点：

> 这里不是固定工作流。模型先调用 `get_order`，看到结果后再决定调用 `calculate_refund_amount`，最后自己组织回答。SSE 里能看到每次工具调用和返回。

## 1:30–2:10 展示故障注入评测和响应丢失案例

画面：`reports/latest.md` 或 PPT 表格，展示三个版本对比：

```text
baseline   任务成功率 50%    重复副作用率 0%
naive      任务成功率 85%    重复副作用率 25%
resilient  任务成功率 100%   重复副作用率 0%
```

口播：

> 我们注入了 5 类故障。普通版本不重试；朴素重试版本重试时换了新的幂等键，所以在“退款成功但响应丢失”的场景里会退两次；resilient 版本沿用同一个幂等键，所以只退一次。报告和测试都能复现这个结论。

如果时间允许，可以打开 `reports/latest.md` 展示 `response_lost_refund_once` 这一行。

## 2:10–2:40 展示测试与 CI

画面：终端或 GitHub Actions 页面。

```powershell
.\venv\Scripts\python.exe -m pytest -q
```

口播：

> 本地 86 个测试通过；GitHub Actions 会自动跑 Ruff、pytest，并实际构建 Docker 镜像、启动容器做健康检查。

## 2:40–2:55 展示长期记忆（可选）

画面：查看当前容器里的记忆（不要展示数据库里其他敏感信息）。

```powershell
docker compose exec -T api python -c "from app.memory import list_memories; print(list_memories(user_id='demo-video'))"
```

口播：

> 每轮回答结束后，系统会额外调用一次模型，把长期有效的客户信息（例如 VIP 身份、语言偏好）提取出来，用 BGE 中文向量存入记忆库；下次回答前只检索该用户最相关的 top 3 条记忆。

## 2:55–3:00 结尾

口播：

> 这个项目覆盖了模型自主决策、工具执行、故障注入、重试/熔断/降级/幂等、长期记忆、MCP 和 CI/CD。我的简历数字全部来自 reports/latest.md 和可复现实验。

## 录制注意事项

- 不要打开或录制 `.env` 内容，也不要展示 `docker inspect` 的环境变量输出。
- 所有订单、客户、退款、工单都是 synthetic（合成）数据，可以在视频里说明。
- 视频要展示“一次故障恢复”的证据，而不只是聊天界面。
- 可以用 Windows 自带录屏（Win+G）或 OBS；建议 1080p、麦克风清楚。
- 录完后检查 GitHub Actions 是否为绿色，仓库 README 能否直接照做。
