"""运行器测试：隔离、判据、报告生成。"""

import json

from app.evaluation.report import dump_json, render_report
from app.evaluation.runner import load_all_scenarios, run_all, run_one
from app.evaluation.scenario import Expectations, Scenario
from app.observability.event_store import EventStore
from app.reliability.faults import FaultSpec


def _scenario():
    return Scenario(
        id="tmp",
        request="create_refund order-001 500 k-1",
        fault=FaultSpec(
            tool="create_refund",
            type="response_lost_after_side_effect",
        ),
        expected=Expectations(status="succeeded", refund_count=1),
    )


def test_resilient_recovers_response_lost_with_one_refund(fresh_db):
    result = run_one(_scenario(), "resilient", EventStore(), base_delay=0)
    assert result.status == "succeeded"
    assert result.refund_delta == 1
    assert result.retry_count == 1
    assert result.tool_calls_total == 2
    assert result.tool_calls_ok == 1
    assert result.reached_expected is True


def test_baseline_fails_response_lost_but_still_wrote_once(fresh_db):
    result = run_one(_scenario(), "baseline", EventStore(), base_delay=0)
    assert result.status == "failed"
    assert result.refund_delta == 1
    assert result.reached_expected is False


def test_naive_duplicates_refund(fresh_db):
    result = run_one(_scenario(), "naive", EventStore(), base_delay=0)
    assert result.refund_delta == 2
    assert result.duplicated is True


def test_run_all_and_report(fresh_db):
    scenarios = load_all_scenarios()
    results = run_all(scenarios, base_delay=0)

    assert len(results) == len(scenarios) * 3
    assert {r.version for r in results} == {"baseline", "naive", "resilient"}
    assert all(r.reached_expected for r in results if r.version == "resilient")

    markdown = render_report(results, scenarios)
    assert "六项指标对照" in markdown
    assert "场景清单" in markdown
    assert "重复副作用明细" in markdown
    assert "一条完整轨迹" in markdown
    assert "已知限制" in markdown

    data = json.loads(dump_json(results, len(scenarios)))
    assert data["meta"]["scenario_count"] == len(scenarios)
    assert len(data["results"]) == len(results)
