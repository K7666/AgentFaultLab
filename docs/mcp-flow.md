# 一次 MCP 工具调用的完整链路

以 `create_refund`（退款）为例，从客户端发起请求到拿回结果的完整过程。

## 一、参与的三方

| 角色 | 在我们项目里是什么 | 进程 |
|---|---|---|
| 客户端 | `app/mcp_client.py` | 父进程 |
| 服务端 | `app/mcp_server.py` | 子进程（由客户端启动） |
| 数据库 | `data/agent_fault_lab.db` | 磁盘上的一个文件 |

## 二、时序

```mermaid
sequenceDiagram
    participant C as Client 父进程
    participant S as MCP Server 子进程
    participant D as SQLite

    C->>S: 启动子进程 python -m app.mcp_server
    C->>S: initialize 握手
    S-->>C: initialize result
    C->>S: tools/list
    S-->>C: 四个工具的 name + inputSchema + outputSchema
    C->>S: tools/call name=create_refund
    S->>S: 按 inputSchema 校验参数
    S->>D: SELECT id, total_cents FROM orders WHERE order_no = ?
    D-->>S: 订单行
    S->>S: 校验金额大于 0 且不超过订单总额
    S->>D: SELECT ... FROM refunds WHERE idempotency_key = ?
    D-->>S: 命中则直接返回上次结果
    S->>D: INSERT INTO refunds 并 COMMIT
    S-->>C: result content / structuredContent / isError=false
    C->>S: 关闭连接
    S->>S: 子进程退出
```

## 三、真实报文（字段已简化）

报文就是两个程序之间传递的那一条消息本身。在 MCP 里，它是一段 JSON 文本。

### 请求

```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "method": "tools/call",
  "params": {
    "name": "create_refund",
    "arguments": {
      "order_no": "order-001",
      "amount_cents": 100,
      "idempotency_key": "mcp-key-1"
    }
  }
}
```

字段含义：

| 字段 | 含义 |
|---|---|
| `jsonrpc` | 协议版本，固定 `2.0` |
| `id` | 请求编号，响应会带回同一个，用于配对 |
| `method` | 要执行的动作 |
| `params.name` | 调哪个工具 |
| `params.arguments` | 传给工具的实参 |

### 成功响应

```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "result": {
    "content": [{"type": "text", "text": "{\"refund_no\": \"RF-9cd3b055\"}"}],
    "structuredContent": {
      "refund_no": "RF-9cd3b055",
      "order_no": "order-001",
      "amount_cents": 100,
      "status": "succeeded",
      "created_at": "2026-11-19T09:51:50Z"
    },
    "isError": false
  }
}
```

### 失败响应（订单不存在）

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "result": {
    "content": [
      {"type": "text", "text": "Error executing tool get_order: 订单不存在: order-999"}
    ],
    "isError": true
  }
}
```

注意：失败时协议层没有报错，`isError: true` 是工具层面的失败。
客户端可以据此决定重试还是放弃，而不是连接直接断掉。

## 四、三个必须记住的边界

### 1. 进程边界

服务端是独立进程。所以：

- 父进程 `monkeypatch` 改不到子进程的变量，配置必须走环境变量
- 父进程和子进程各有各的内存，验证结果必须回到数据库层面看
- 子进程启动约需 1 秒，集成测试因此比单元测试慢

### 2. 协议边界

客户端发来的参数会先按 `inputSchema` 校验，再进你的函数。

这意味着：工具函数的类型标注就是对外契约。把 `amount_cents: int` 改成 `str`，
所有客户端的调用都会立刻失败——这是好事，错误在边界上就暴露了。

### 3. 事务边界

`commit()` 之前，写入只存在于子进程的那条连接里。

所以"工具返回成功"和"数据真的落盘"是两件事。
第 5 天做评测时，我们只认数据库的最终状态，不认协议返回的 `isError: false`。

## 五、这条链路在第 4 天的变化

第 4 天会在这里插入故障注入：

```text
Client -> MCP Server -> [FaultInjector] -> 真实工具 -> SQLite
                              ^
                    按 YAML 场景在这里制造超时 / 断连 / 响应丢失
```

故障注入点必须夹在协议层和业务层之间：
在业务层里面注入，就测不到协议层的行为；
在协议层外面注入，就分不清是网络问题还是工具问题。
