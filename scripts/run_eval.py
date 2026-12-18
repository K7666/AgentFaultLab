"""一键评测：跑全部场景，生成 reports/latest.md 与 reports/latest.json。

用法（在项目根目录）：
    .\\venv\\Scripts\\python.exe -m scripts.run_eval
"""

import os

os.environ.setdefault("AGENT_MODEL_MODE", "mock")
os.environ.setdefault("AGENT_EMBEDDING_MODE", "hash")
from pathlib import Path

from app.db import init_db
from app.evaluation.report import dump_json, render_report
from app.evaluation.runner import load_all_scenarios, run_all

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    init_db()

    scenarios = load_all_scenarios(ROOT / "scenarios")
    results = run_all(scenarios)

    reports = ROOT / "reports"
    reports.mkdir(exist_ok=True)

    markdown = render_report(results, scenarios)
    (reports / "latest.md").write_text(markdown, encoding="utf-8")

    raw = dump_json(results, len(scenarios))
    (reports / "latest.json").write_text(raw, encoding="utf-8")

    print(f"场景数: {len(scenarios)}")
    print(f"结果数: {len(results)}")
    print(f"已生成: {reports / 'latest.md'}")
    print(f"已生成: {reports / 'latest.json'}")


if __name__ == "__main__":
    main()
