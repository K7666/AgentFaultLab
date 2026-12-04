"""场景文件测试：确保 YAML 都能被正确解析。"""

from pathlib import Path

from app.evaluation.scenario import load_scenarios


def test_all_scenario_files_are_valid():
    scenarios = load_scenarios(Path("scenarios/baseline")) + load_scenarios(
        Path("scenarios/faults")
    )
    assert len(scenarios) >= 3


def test_scenario_ids_are_unique():
    scenarios = load_scenarios(Path("scenarios/baseline")) + load_scenarios(
        Path("scenarios/faults")
    )
    ids = [s.id for s in scenarios]
    assert len(ids) == len(set(ids)), "场景 id 重复了"


def test_every_fault_scenario_has_a_fault():
    for scenario in load_scenarios(Path("scenarios/faults")):
        assert scenario.fault is not None, f"{scenario.id} 没有配置故障"