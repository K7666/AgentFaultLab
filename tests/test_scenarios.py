"""场景文件测试：确保 YAML 都能被正确解析，且目录语义不混淆。"""

from pathlib import Path

from app.evaluation.runner import load_all_scenarios
from app.evaluation.scenario import load_scenarios


def test_all_scenario_files_are_valid():
    scenarios = load_all_scenarios()
    assert len(scenarios) >= 20


def test_scenario_ids_are_unique():
    ids = [s.id for s in load_all_scenarios()]
    assert len(ids) == len(set(ids)), "场景 id 重复了"


def test_every_fault_scenario_has_a_fault():
    for scenario in load_scenarios(Path("scenarios/faults")):
        assert scenario.fault is not None, f"{scenario.id} 没有配置故障"


def test_business_scenarios_have_no_fault():
    for scenario in load_scenarios(Path("scenarios/business")):
        assert scenario.fault is None, f"{scenario.id} 不该配置故障"
