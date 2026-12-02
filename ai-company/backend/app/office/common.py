"""Truy vấn dùng chung cho cảnh văn phòng và biên bản giao ban."""

from __future__ import annotations

from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import db

VN = ZoneInfo("Asia/Ho_Chi_Minh")
AWAY_STATES = ("paused", "disabled")  # agent không có mặt ở văn phòng (Owner tạm dừng hoặc tắt)


async def need_owner(conn: AsyncConnection) -> dict[str, int]:
    """Việc đang chờ chính Owner: phê duyệt, review, việc lỗi đã hết lượt thử (cùng cách đếm với /live)."""
    return {
        "approvals": int(await db.scalar(conn, "SELECT count(*) FROM approvals WHERE status = 'pending'") or 0),
        "reviews": int(
            await db.scalar(
                conn,
                "SELECT count(*) FROM tasks WHERE status = 'WAITING_REVIEW' AND coalesce(reviewer, CASE WHEN created_by LIKE 'agent:%' "
                "THEN created_by ELSE 'owner' END) = 'owner'",
            )
            or 0
        ),
        "failed": int(await db.scalar(conn, "SELECT count(*) FROM tasks WHERE status = 'FAILED' AND attempt >= max_attempts") or 0),
    }


async def agents(conn: AsyncConnection) -> list[dict[str, Any]]:
    rows = await db.all_(
        conn,
        "SELECT a.agent_key, a.display_name, a.department, a.kind, a.reports_to, a.sort_order, s.state "
        "FROM agents a JOIN agent_status s ON s.agent_id = a.id ORDER BY a.sort_order",
    )
    return [dict(r) for r in rows]
