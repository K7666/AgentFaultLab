# 一次 MCP 工具调用的完整链路

以 `create_refund`（退款）为例，从客户端发起请求到拿回结果的完整过程。

## 一、参与的三方

| 角色 | 在我们项目里是什么 | 进程 |
|---|---|---|
| 客户端 | `app/mcp_client.py` | 父进程 |
| 服务端 | `app/mcp_server.py` | 子进程（客户端启动的） |
| 数据库 | `data/agent_fault_lab.db` | 磁盘上的文件 |

## 二、时序

```mermaid
sequenceDiagram
    participant C as Client（父进程）
    participant S as MCP Server（子进程）
    participant D as SQLite

    C->>S: 启动子进程 python -m app.mcp_server
    C->>S: initialize（握手，交换协议版本与能力）
    S-->>C: initialize result
    C->>S: tools/list
    S-->>C: 四个工具的 name + inputSchema + outputSchema
    C->>S: tools/call {name: create_refund, arguments: {...}}
    S->>S: 按 inputSchema 校验参数
    S->>D: SELECT id, total_cents FROM orders WHERE order_no = ?
    D-->>S: 订单行
    S->>S: 校验金额 > 0 且 <= 订单总额
    S->>D: SELECT ... FROM refunds WHERE idempotency_key = ?
    D-->>S: 命中则直接返回上次结果
    S->>D: INSERT INTO refunds ... + COMMIT
    S-->>C: result {content, structuredContent, isError: false}
    C->>S: 关闭连接
    S->>S: 子进程退出