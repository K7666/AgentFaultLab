"""报告生成：把真实评测结果写成 Markdown 与原始 JSON。"""

import json      # 导出原始 JSON。
import platform  # 拿 Python 版本。
import subprocess # 跑 git 命令拿 commit。
from datetime import datetime, timezone  # 生成报告时间。
from importlib.metadata import PackageNotFoundError, version  # 查已安装包的版本。

from app.evaluation.metrics import METRIC_LABELS, TaskResult, summarize  # METRIC_LABELS：指标键到中文标签的映射。TaskResult, summarize：指标模块。
from app.observability.event_store import EventStore  #EventStore：读事件，用于展示一条完整轨迹。

VERSIONS = ("baseline", "naive", "resilient")


def _git_sha() -> str:  # 拿当前 git commit
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], text=True
        )
        return out.strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def _pkg(name: str) -> str:  # _pkg：查包版本
    try:
        return version(name)
    except PackageNotFoundError:
        return "未安装"


def collect_meta(scenario_count: int) -> dict[str, object]:  # 收集实验条件
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_sha": _git_sha(),
        "python": platform.python_version(),
        "langgraph": _pkg("langgraph"),
        "mcp": _pkg("mcp"),
        "pydantic": _pkg("pydantic"),
        "model_mode": "mock（确定性规则，未调用任何真实模型）",
        "scenario_count": scenario_count,
        "random_seed": "不适用：故障由调用次数精确指定，全流程无随机数",
    }  # 返回一个字典，描述“这次评测是在什么条件下跑的”。


def _pct(value: float) -> str:  # 格式化成百分比
    return f"{value:.2%}"


def _metric_table(results: list[TaskResult]) -> list[str]:  # 生成六项指标对照表
    rows = []
    snaps = {v: summarize([r for r in results if r.version == v]) for v in VERSIONS}
    keys = [
        "task_success_rate",
        "fault_recovery_rate",
        "tool_call_success_rate",
        "duplicate_side_effect_rate",
        "p95_latency_ms",
        "avg_tool_calls",
    ]
    rows.append("| 指标 | " + " | ".join(VERSIONS) + " |")
    rows.append("|---|" + "---|" * len(VERSIONS))
    for key in keys:
        label = METRIC_LABELS.get(key, key)
        cells = []
        for v in VERSIONS:
            value = snaps[v][key]
            if key == "p95_latency_ms":
                cells.append(str(value))
            elif key.endswith("_rate"):
                cells.append(_pct(float(value)))
            else:
                cells.append(str(value))
        rows.append(f"| {label} | " + " | ".join(cells) + " |")
    return rows


def _duplicate_section(results: list[TaskResult]) -> list[str]:  # 重复副作用明细
    lines = ["", "## 四、重复副作用明细（naive 版本）", ""]
    dup = [r for r in results if r.version == "naive" and r.duplicated]
    if not dup:
        lines.append("本次运行未出现重复副作用。")
        return lines
    lines.append("| 场景 | 期望退款 | 实际退款 | 期望工单 | 实际工单 |")
    lines.append("|---|---|---|---|---|")
    for r in dup:
        lines.append(
            f"| {r.scenario_id} | {_show(r.expected_refund_count)} | {r.refund_delta} "
            f"| {_show(r.expected_ticket_count)} | {r.ticket_delta} |"
        )
    return lines


def _trace_section(run_id: str, limit: int = 20) -> list[str]:  # 展示一条完整轨迹
    if not run_id:
        return []
    events = EventStore().list_by_run(run_id)
    if not events:
        return []
    lines = ["", "## 六、一条完整轨迹（resilient 版本）", ""]
    lines.append(f"`run_id = {run_id}`")
    lines.append("")
    lines.append("| 序号 | 事件 | 节点 | 工具 | 尝试 | 耗时 | 错误类型 |")
    lines.append("|---|---|---|---|---|---|---|")
    for index, event in enumerate(events[:limit], start=1):
        lines.append(
            f"| {index} | {event.event_type} | {event.node_name or ''} "
            f"| {event.tool_name or ''} | {event.attempt or ''} "
            f"| {event.latency_ms or 0} ms | {event.error_type or ''} |"
        )
    return lines

META_LABELS = {
    "generated_at": "生成时间 (UTC)",
    "git_sha": "Git commit",
    "python": "Python 版本",
    "langgraph": "LangGraph",
    "mcp": "MCP SDK",
    "pydantic": "pydantic",
    "model_mode": "模型模式",
    "scenario_count": "场景数",
    "random_seed": "随机种子",
}


def _show(value):
    """None 在表格里显示成破折号。"""
    return "—" if value is None else value


def _scenario_section(scenarios) -> list[str]:
    lines = [
        "",
        "## 五、场景清单",
        "",
        "| 场景 | 说明 | 请求 | 故障 |",
        "|---|---|---|---|",
    ]
    for s in scenarios:
        fault = s.fault.type if s.fault else "无"
        lines.append(f"| {s.id} | {s.description} | `{s.request}` | {fault} |")
    return lines

def render_report(results: list[TaskResult], scenarios) -> str:  # 组装完整报告
    scenario_count = len(scenarios)
    meta = collect_meta(scenario_count)
    resilient = [r for r in results if r.version == "resilient"]
    flag_run = next(
        (r.run_id for r in resilient if r.scenario_id == "response_lost_refund_once"),
        "",
    )
    base = summarize([r for r in results if r.version == "baseline"])
    naive = summarize([r for r in results if r.version == "naive"])
    resi = summarize(resilient)

    lines = [
        "# AgentFaultLab 可靠性评测报告",
        "",
        "> 本文件由评测程序自动生成，所有数字均可通过 `reports/latest.json` 复核。",
        "",
        "## 一、实验条件",
        "",
        "| 项 | 值 |",
        "|---|---|",
    ]
    for key, value in meta.items():
        lines.append(f"| {META_LABELS.get(key, key)} | {value} |")

    lines += [
        "",
        "## 二、结论",
        "",
        f"在 {scenario_count} 个确定性场景上：",
        "",
        f"- 任务成功率：baseline {_pct(base['task_success_rate'])} "
        f"→ resilient {_pct(resi['task_success_rate'])}",
        f"- 故障恢复率：baseline {_pct(base['fault_recovery_rate'])} "
        f"→ resilient {_pct(resi['fault_recovery_rate'])}",
        f"- 重复副作用率：naive {_pct(naive['duplicate_side_effect_rate'])} "
        f"→ resilient {_pct(resi['duplicate_side_effect_rate'])}",
        f"- P95 时延：baseline {base['p95_latency_ms']} ms "
        f"→ resilient {resi['p95_latency_ms']} ms（可靠性以时延为代价）",
        "",
        "## 三、六项指标对照",
        "",
    ]
    lines += _metric_table(results)
    lines += _duplicate_section(results)
    lines += _scenario_section(scenarios)
    lines += _trace_section(flag_run)

    lines += [
        "",
        "## 七、已知限制",
        "",
        "- 对照组 baseline 不重试，因此其重复副作用率必然为 0；"
        "重复副作用只会在 naive（重试但换键）与 resilient 的对比中体现。",
        "- 未做「累计退款不超过订单总额」的校验，同一订单可被多次全额退款。",
        "- 幂等键未绑定请求参数（缺少 request_hash），同键不同参会被当成重放。",
        "- 工具调用成功率会因重试而下降：重试使分母（调用总次数）变大，"
        "因此健壮版本的该指标可能低于朴素版本，不能单独作为优劣判断依据。",
        "- 事件在内存中聚合后一次性落库，进程崩溃会丢失本次未落库的事件。",
        "- 时延包含真实退避等待（base_delay=0.1s），故 resilient 的 P95 显著高于 baseline。",
        "",
        "## 八、原始数据",
        "",
        "- `reports/latest.json`：每个场景 × 每个版本的完整结果。",
        "",
    ]
    return "\n".join(lines)


def dump_json(results: list[TaskResult], scenario_count: int) -> str:  # 导出原始 JSON
    payload = {
        "meta": collect_meta(scenario_count),
        "results": [r.__dict__ for r in results],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)