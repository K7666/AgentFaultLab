"""领域模型：所有工具的输入输出都在这里定义。"""

from datetime import datetime
from typing import Literal  #Literal 工具。它的作用是限定一个字段只能填指定的几个词

from pydantic import BaseModel, Field   #BaseModel:数据模板(pydantic会自动检查：少字段、填错类型等等);Field:给字段加规则


class Order(BaseModel):
    """订单：一张买东西的凭证。只能查，不能改。"""

    order_no: str
    customer_id: str
    status: Literal["paid", "shipped", "delivered", "refunded"]  #状态字段。方括号里列了 4 个允许值：已付款 / 已发货 / 已签收 / 已退款。
    total_cents: int = Field(gt=0)   # greater than的意思是大于；gt=0就是这个值必须 大于 0；
    created_at: datetime