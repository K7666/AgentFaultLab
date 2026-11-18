"""工具层：Agent 能调用的动作都在这里。这是第一个 —— 查订单。"""

from app.db import get_connection
from app.errors import NonRetryableToolError
from app.models import Order
from app.models import Ticket
from app.models import Refund
import uuid   #Python 标准库，用来生成"全球唯一的一串随机字符"。uuid.uuid4() 生成形如 3f2a9c81-... 的 32 位十六进制串，重复概率低到可以忽略。TK- + 前 8 位，就成了 TK-3f2a9c81 这种工单号。
from datetime import datetime, timezone  #datetime 造时间对象；timezone 用来指定时区。datetime.now(timezone.utc) 拿的是 UTC 时间（世界标准时间），不是电脑的本地时间。

def get_order(order_no: str) -> Order:
    """按订单号查订单。只读操作，不改动任何数据。"""
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT order_no, customer_id, status, total_cents, currency, created_at"
            " FROM orders WHERE order_no = ?",   #? 是占位符，SQLite 会按顺序把元组里的值填到 ? 的位置。
            (order_no,),   #SQLite 的 execute 要求参数是元组或列表，所以必须加逗号。(order_no,)是一个只包含一个元素的元组
        ).fetchone()       #取第一行，没有就返回 None
    finally:
        conn.close()

    if row is None:
        raise NonRetryableToolError(f"订单不存在: {order_no}")

    return Order.model_validate(dict(row))   #model_validate 是 Pydantic 的 BaseModel 提供的一个类方法。 定义的 Order 继承自 BaseModel，所以 Order 也能调用它。它的作用是：把一个字典（或其他数据）按照 Order 定义的字段规则进行校验，校验通过后返回一个 Order 实例，有任何一项不通过，抛出 ValidationError。

def calculate_refund_amount(order_no: str) -> int:
    """算出这单最多能退多少钱（单位：分）。纯只读，没有任何副作用。"""
    order = get_order(order_no)
    return order.total_cents

def create_ticket(order_no: str, reason: str, idempotency_key: str) -> Ticket:
    """开一张售后工单。有副作用：成功时 tickets 表会多一行。"""
    conn = get_connection()
    try:
        order_row = conn.execute(
            "SELECT id FROM orders WHERE order_no = ?", (order_no,)
        ).fetchone()
        if order_row is None:
            raise NonRetryableToolError(f"订单不存在: {order_no}")

        existing = conn.execute(
            "SELECT ticket_no, reason, status, created_at FROM tickets"
            " WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if existing is not None:
            return Ticket(    #因为字段值都已经明确取出来了，直接按关键字传参构造即可。Pydantic 在构造时仍会做类型和约束校验。
                ticket_no=existing["ticket_no"],
                order_no=order_no,
                reason=existing["reason"],
                status=existing["status"],
                created_at=existing["created_at"],
            )

        ticket_no = f"TK-{uuid.uuid4().hex[:8]}"   #uuid.uuid4()：生成一个随机 UUID;.hex：把 UUID 转成 32 位十六进制字符串，比如 "a1b2c3d4e5f6...";[:8]：取前 8 个字符
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")  #datetime.now(timezone.utc)：当前 UTC 时间，带时区;.isoformat(timespec="seconds")：转成 ISO 格式字符串，精确到秒。
        conn.execute(
            "INSERT INTO tickets"
            " (ticket_no, order_id, reason, status, idempotency_key, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (ticket_no, order_row["id"], reason, "open", idempotency_key, created_at),
        )
        conn.commit()
        return Ticket(
            ticket_no=ticket_no,
            order_no=order_no,
            reason=reason,
            status="open",
            created_at=created_at,
        )
    finally:
        conn.close()

def create_refund(order_no: str, amount_cents: int, idempotency_key: str) -> Refund:
    """申请退款。有副作用：成功时 refunds 表多一行，钱少一笔。"""       #“钱少一笔”是业务描述。当前代码只是往 refunds 表插一条 succeeded 记录，并没有真正调用支付网关。在这个项目里，这条记录就代表退款成功。
    conn = get_connection()
    try:
        order_row = conn.execute(
            "SELECT id, total_cents FROM orders WHERE order_no = ?", (order_no,)
        ).fetchone()
        if order_row is None:
            raise NonRetryableToolError(f"订单不存在: {order_no}")

        if amount_cents <= 0:
            raise NonRetryableToolError(f"退款金额必须大于 0，当前: {amount_cents}")
        if amount_cents > order_row["total_cents"]:
            raise NonRetryableToolError(
                f"退款金额 {amount_cents} 超过订单总额 {order_row['total_cents']}"
            )

        existing = conn.execute(
            "SELECT refund_no, amount_cents, status, created_at FROM refunds"
            " WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if existing is not None:
            return Refund(
                refund_no=existing["refund_no"],
                order_no=order_no,
                amount_cents=existing["amount_cents"],
                status=existing["status"],
                created_at=existing["created_at"],
            )

        refund_no = f"RF-{uuid.uuid4().hex[:8]}"
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        conn.execute(
            "INSERT INTO refunds"
            " (refund_no, order_id, amount_cents, status, idempotency_key, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (refund_no, order_row["id"], amount_cents, "succeeded",
             idempotency_key, created_at),
        )
        conn.commit()
        return Refund(
            refund_no=refund_no,
            order_no=order_no,
            amount_cents=amount_cents,
            status="succeeded",
            created_at=created_at,
        )
    finally:
        conn.close()