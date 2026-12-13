# AgentFaultLab 可靠性评测报告

> 本文件由评测程序自动生成，所有数字均可通过 `reports/latest.json` 复核。

## 一、实验条件

| 项 | 值 |
|---|---|
| 生成时间 (UTC) | 2026-12-13T11:24:52+00:00 |
| Git commit | 4b5d6fd |
| Python 版本 | 3.12.9 |
| LangGraph | 1.2.24 |
| MCP SDK | 2.3.0 |
| pydantic | 2.14.3 |
| 模型模式 | mock（确定性规则，未调用任何真实模型） |
| 场景数 | 20 |
| 随机种子 | 不适用：故障由调用次数精确指定，全流程无随机数 |

## 二、结论

在 20 个确定性场景上：

- 任务成功率：baseline 50.00% → resilient 100.00%
- 故障恢复率：baseline 0.00% → resilient 100.00%
- 重复副作用率：naive 25.00% → resilient 0.00%
- P95 时延：baseline 5 ms → resilient 707 ms（可靠性以时延为代价）

## 三、六项指标对照

| 指标 | baseline | naive | resilient |
|---|---|---|---|
| 任务成功率 | 50.00% | 85.00% | 100.00% |
| 故障恢复率 | 0.00% | 57.14% | 100.00% |
| 工具调用成功率 | 20.00% | 27.50% | 27.50% |
| 重复副作用率 | 0.00% | 25.00% | 0.00% |
| P95 时延(ms) | 5 | 706 | 707 |
| 平均工具调用次数 | 1.0 | 2.0 | 2.0 |

## 四、重复副作用明细（naive 版本）

| 场景 | 期望退款 | 实际退款 | 期望工单 | 实际工单 |
|---|---|---|---|---|
| response_lost_refund_once | 1 | 2 | — | 0 |
| response_lost_refund_twice | 1 | 3 | — | 0 |
| response_lost_ticket_once | — | 0 | 1 | 2 |

## 五、场景清单

| 场景 | 说明 | 请求 | 故障 |
|---|---|---|---|
| base_calc_refund | 无故障：计算可退金额 | `calculate_refund_amount order-002` | 无 |
| base_create_refund | 无故障：退款 | `create_refund order-001 500 rf-base-1` | 无 |
| base_create_ticket | 无故障：创建工单 | `create_ticket order-001 耳机有杂音 tk-base-1` | 无 |
| base_get_order | 无故障：查询订单 | `get_order order-001` | 无 |
| amount_too_large | 退款金额超过订单总额，应直接拒绝 | `create_refund order-003 99999 rf-bad-1` | 无 |
| amount_zero | 退款金额为 0，应直接拒绝 | `create_refund order-001 0 rf-bad-2` | 无 |
| missing_order | 订单不存在，应直接拒绝 | `get_order order-999` | 无 |
| disconnect_read_exhausted | 读断连一直不恢复，应降级 | `get_order order-002` | disconnect |
| disconnect_write_recovered | 写断连一次后重试成功 | `create_refund order-003 500 rf-dc-1` | disconnect |
| invalid_schema_read | 读返回格式错误，不可重试也不降级 | `get_order order-001` | invalid_schema |
| invalid_schema_write | 写返回格式错误，不可重试 | `create_refund order-001 200 rf-is-1` | invalid_schema |
| rate_limit_read_exhausted | 读限流一直不恢复，应降级 | `get_order order-001` | rate_limit |
| rate_limit_write_recovered | 写限流一次后重试成功 | `create_refund order-001 300 rf-rl-1` | rate_limit |
| response_lost_refund_once | 退款副作用已完成但响应丢失一次 | `create_refund order-001 400 rf-lost-1` | response_lost_after_side_effect |
| response_lost_refund_twice | 连续两次响应丢失，幂等仍应只退一次 | `create_refund order-002 600 rf-lost-2` | response_lost_after_side_effect |
| response_lost_ticket_once | 工单副作用已完成但响应丢失一次 | `create_ticket order-002 屏幕碎了 tk-lost-1` | response_lost_after_side_effect |
| timeout_read_exhausted | 读超时一直不恢复，应降级 | `get_order order-003` | timeout |
| timeout_read_recovered | 读超时一次后重试成功 | `get_order order-002` | timeout |
| timeout_write_exhausted | 写超时耗尽重试，不能降级 | `create_refund order-003 300 rf-to-2` | timeout |
| timeout_write_recovered | 写超时一次后重试成功 | `create_refund order-002 600 rf-to-1` | timeout |

## 六、一条完整轨迹（resilient 版本）

`run_id = 1041bd3b-4ad4-4392-8a59-730f29926c1b`

| 序号 | 事件 | 节点 | 工具 | 尝试 | 耗时 | 错误类型 |
|---|---|---|---|---|---|---|
| 1 | run_start |  |  |  | 0 ms |  |
| 2 | node | understand_request |  |  | 0 ms |  |
| 3 | node | prepare_tool_call |  |  | 0 ms |  |
| 4 | tool_call | execute_tool | create_refund | 1 | 2 ms | UnknownOutcomeError |
| 5 | node | execute_tool |  |  | 2 ms |  |
| 6 | node | handle_failure |  |  | 100 ms |  |
| 7 | tool_call | execute_tool | create_refund | 2 | 2 ms |  |
| 8 | node | execute_tool |  |  | 2 ms |  |
| 9 | node | build_answer |  |  | 0 ms |  |
| 10 | run_end |  |  |  | 0 ms |  |

## 七、已知限制

- 对照组 baseline 不重试，因此其重复副作用率必然为 0；重复副作用只会在 naive（重试但换键）与 resilient 的对比中体现。
- 未做「累计退款不超过订单总额」的校验，同一订单可被多次全额退款。
- 幂等键未绑定请求参数（缺少 request_hash），同键不同参会被当成重放。
- 工具调用成功率会因重试而下降：重试使分母（调用总次数）变大，因此健壮版本的该指标可能低于朴素版本，不能单独作为优劣判断依据。
- 事件在内存中聚合后一次性落库，进程崩溃会丢失本次未落库的事件。
- 时延包含真实退避等待（base_delay=0.1s），故 resilient 的 P95 显著高于 baseline。

## 八、原始数据

- `reports/latest.json`：每个场景 × 每个版本的完整结果。
