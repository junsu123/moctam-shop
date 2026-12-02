"""Cảnh văn phòng 3D: mỗi agent đang ở đâu, làm gì, vừa trao đổi với ai. Chỉ đọc dữ liệu thật.

Hoạt động của nhân vật (`activity`) suy ra theo thứ tự:
1. `away`: Owner tạm dừng/tắt agent → vắng mặt;
2. `meeting`: đang trong 15 phút giao ban và agent có tên trong danh sách dự họp → ở phòng họp;
3. `working`: có việc `IN_PROGRESS` → ngồi bàn (kèm bước đồ thị đang chạy);
4. `waiting`: chỉ còn việc chờ duyệt/review → ngồi bàn chờ;
5. `idle`: không có việc → ra góc cà phê. Bong bóng chuyện ở góc cà phê là việc **thật** agent vừa làm xong.

`interactions`: tin nhắn giữa hai agent (Message Bus, `agent_messages`) trong `WINDOW` gần nhất: người gửi đi tới bàn người nhận.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import db
from app.office import common, standup
from app.office import settings as office_settings

WINDOW = timedelta(minutes=10)


def activity(state: str, in_meeting: bool, current: Any, waiting: int) -> str:
    if state in common.AWAY_STATES:
        return "away"
    if in_meeting:
        return "meeting"
    if current:
        return "working"
    if waiting:
        return "waiting"
    return "idle"


async def scene(conn: AsyncConnection, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    st = await standup.current(conn, now)
    meeting = bool(st and st["status"] == "held" and st["started_at"] <= now < st["ends_at"])
    present = set(st["attendees"]) if meeting and st else set()
    rows = await db.all_(
        conn,
        "SELECT a.agent_key, a.display_name, a.department, a.kind, a.reports_to, s.state, "
        "(SELECT row_to_json(x) FROM (SELECT id, title, status, graph_node, updated_at FROM tasks WHERE assigned_agent = a.agent_key "
        " AND status = 'IN_PROGRESS' ORDER BY updated_at DESC LIMIT 1) x) AS current, "
        "(SELECT row_to_json(x) FROM (SELECT id, title, finished_at FROM tasks WHERE assigned_agent = a.agent_key "
        " AND status = 'COMPLETED' ORDER BY finished_at DESC LIMIT 1) x) AS last_done, "
        "(SELECT count(*) FROM tasks WHERE assigned_agent = a.agent_key AND status IN ('ASSIGNED','PENDING')) AS queued, "
        "(SELECT count(*) FROM tasks WHERE assigned_agent = a.agent_key AND status IN ('WAITING_REVIEW','WAITING_APPROVAL')) AS waiting, "
        "(SELECT count(*) FROM tasks WHERE assigned_agent = a.agent_key AND status = 'COMPLETED' "
        " AND finished_at > :n - interval '24 hours') AS done_24h "
        "FROM agents a JOIN agent_status s ON s.agent_id = a.id ORDER BY a.sort_order",
        {"n": now},
    )
    agents = []
    for r in rows:
        a = dict(r)
        a["activity"] = activity(a["state"], a["agent_key"] in present, a["current"], int(a["waiting"]))
        agents.append(a)
    keys = [a["agent_key"] for a in agents]
    msgs = await db.all_(
        conn,
        "SELECT m.id, m.message_type, m.sender, m.receiver, m.task_id, t.title AS task_title, m.status, m.created_at "
        "FROM agent_messages m LEFT JOIN tasks t ON t.id = m.task_id "
        "WHERE m.created_at > :since AND m.sender = ANY(:k) AND m.receiver = ANY(:k) ORDER BY m.created_at DESC LIMIT 30",
        {"since": now - WINDOW, "k": [f"agent:{k}" for k in keys]},
    )
    interactions = [
        {
            "id": str(m["id"]),
            "type": m["message_type"],
            "from": m["sender"].removeprefix("agent:"),
            "to": m["receiver"].removeprefix("agent:"),
            "task_id": str(m["task_id"]) if m["task_id"] else None,
            "task_title": m["task_title"],
            "status": m["status"],
            "at": m["created_at"],
        }
        for m in msgs
    ]
    cfg = await office_settings.get(conn)
    return {
        "now": now,
        "agents": agents,
        "interactions": interactions,
        "standup": {**st, "active": meeting} if st else None,
        "next_standup_at": standup.next_slot(cfg, standup.day_end(now) if st else now),
        "standup_minutes": cfg.standup_minutes,
        "need_owner": await common.need_owner(conn),
    }
