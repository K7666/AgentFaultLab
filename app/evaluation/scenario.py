"""评测场景：用 YAML 描述「什么请求 + 什么故障 + 期望什么结果」。"""

from pathlib import Path

import yaml     #yaml：PyYAML 库，用来读 YAML 文件。
from pydantic import BaseModel, ConfigDict, Field

from app.reliability.faults import FaultSpec


class Expectations(BaseModel):
    """这个场景的「正确答案」。

    注意：它描述的是「一个理想的智能体应该达成什么」，
    不是「某个特定版本应该达成什么」。baseline 达不到是正常的，
    resilient 达不到就是 bug。
    """

    model_config = ConfigDict(frozen=True)  #model_config 是 Pydantic v2 里固定的特殊属性名。
                                            #ConfigDict 是 Pydantic v2 提供的一个函数/类型，用来构造“配置字典”。frozen 是 ConfigDict 的一个配置项，值是布尔值。frozen=True：模型冻结，创建后不可修改。
    status: str = "succeeded"      #最终状态应该是什么
    refund_count: int | None = None#退款表应该有几行
    ticket_count: int | None = None#工单表应该有几行
    min_retries: int = 0           #至少重试几次


class Scenario(BaseModel):
    """一个可复现的测试场景。"""

    model_config = ConfigDict(frozen=True)  #模型冻结，创建后不可修改。

    id: str                                                        #场景唯一编号，比如 refund_response_lost
    description: str = ""                                          #场景说明，给人看的
    request: str                                                   #用户请求，比如 create_refund order-001 500 key-1
    fault: FaultSpec | None = None                                 #故障配置，不填表示无故障
    expected: Expectations = Field(default_factory=Expectations)   #期望结果,默认为Expectations对象
                             #Field 是 Pydantic 提供的函数，用来给字段加额外配置。Field(...) 返回一个“字段配置对象”，Pydantic 在创建模型时读取它。
                             #default_factory：给一个函数，每次调用它造新值

def load_scenario(path: Path) -> Scenario:
    """从单个 YAML 文件读出场景。"""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))   #path.read_text(encoding="utf-8")：读文件内容，返回一个字符串。用 UTF-8 编码，支持中文。yaml.safe_load(...)：把 YAML 字符串解析成 Python 字典。
    return Scenario.model_validate(data)                      #用 Scenario 模型校验这个字典，返回一个 Scenario 对象。


def load_scenarios(directory: Path) -> list[Scenario]:
    """读一个目录下所有 YAML，按文件名排序（保证顺序稳定）。"""
    return [load_scenario(p) for p in sorted(directory.glob("*.yaml"))]
#directory.glob("*.yaml")：glob 是 Path 的方法，找出目录下所有匹配 *.yaml 的文件。*.yaml 表示“以 .yaml 结尾的文件”。
#sorted(directory.glob("*.yaml"))：把找到的文件列表排序。
#[load_scenario(p) for p in ...]：列表推导式。对每个文件路径 p，调用 load_scenario(p)，把结果收集成列表。最终返回 list[Scenario]，里面是三个 Scenario 对象。