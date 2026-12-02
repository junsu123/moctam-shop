"""Họp giao ban hằng ngày (DECISIONS lần 6): 8:30 giờ Việt Nam, 15 phút, mỗi agent có mặt báo cáo theo thứ tự cấp bậc.

Biên bản là **số liệu thật, tất định**, tổng hợp từ bảng `tasks` và sổ `model_usage`; không gọi model, không tốn ngân sách:
- *Đã xong*: việc `COMPLETED` từ buổi giao ban trước (hoặc 24 giờ qua) tới lúc họp;
- *Đang làm*: việc `IN_PROGRESS`, `ASSIGNED`, `PENDING`;
- *Vướng*: việc chờ duyệt/review và việc lỗi đã hết lượt thử trong 7 ngày;
- chi phí AI của từng agent trong cùng khoảng.

Giao ban **không chặn** việc đang chạy: worker vẫn làm task như thường, cảnh văn phòng chỉ đưa nhân vật vào phòng họp.

Chống trùng: mỗi ngày một dòng (`standups.day` duy nhất). Máy tắt lúc 8:30 thì họp bù trong vòng `CATCH_UP`;
quá hạn thì ghi `skipped` kèm lý do để Owner thấy hôm đó không họp. Đổi cách tổng hợp thì tăng `VERSION`.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import audit, db
from app.core.errors import AppError
from app.core.ids import uuid7
from app.office import common
from app.office import settings as office_settings
from app.office.common import VN

log = logging.getLogger("aico.office")
VERSION = 1
CATCH_UP = timedelta(hours=2)
SHOW = 5  # số việc nêu tên mỗi mục; phần còn lại chỉ đếm
BLOCKED_DAYS = 7
COLS = "id, day, scheduled_at, started_at, ends_at, status, trigger, attendees, report, method_version, created_by, created_at"
INSERT_SQL = (
    "INSERT INTO standups(id, day, scheduled_at, started_at, ends_at, status, trigger, attendees, report, method_version, created_by) "
    "VALUES (:i, :d, :sch, :st, :en, :s, :t, :att, CAST(:r AS jsonb), :v, :by) ON CONFLICT (day) DO NOTHING RETURNING " + COLS
)
CURRENT_SQL = "SELECT " + COLS + " FROM standups WHERE day = :d"  # noqa: S608 — COLS là hằng


def slot(cfg: office_settings.Office, day: date) -> datetime:
    h, m = (int(x) for x in cfg.standup_time.split(":"))
    return datetime.combine(day, time(h, m), tzinfo=VN).astimezone(UTC)


def next_slot(cfg: office_settings.Office, now: datetime) -> datetime | None:
    if not cfg.standup_enabled:
        return None
    d = now.astimezone(VN).date()
    for i in range(8):
        day = d + timedelta(days=i)
        at = slot(cfg, day)
        if day.isoweekday() in cfg.standup_weekdays and at > now:
            return at
    return None


def day_end(now: datetime) -> datetime:
    """Nửa đêm (giờ Việt Nam) cuối ngày của `now`: hôm nay đã họp thì buổi kế tiếp tính từ ngày mai."""
    d = now.astimezone(VN).date() + timedelta(days=1)
    return datetime.combine(d, time(0, 0), tzinfo=VN).astimezone(UTC) - timedelta(seconds=1)


async def _since(conn: AsyncConnection, now: datetime) -> datetime:
    prev = await db.scalar(conn, "SELECT max(started_at) FROM standups WHERE status = 'held' AND started_at < :n", {"n": now})
    floor = now - timedelta(days=3)
    return prev if prev and prev > floor else now - timedelta(hours=24)


def _brief(r: Any) -> dict[str, Any]:
    return {"id": str(r["id"]), "title": r["title"], "status": r["status"]}


async def build(conn: AsyncConnection, now: datetime) -> dict[str, Any]:
    """Biên bản giao ban tại thời điểm `now` (chưa ghi CSDL)."""
    since = await _since(conn, now)
    p = {"s": since, "n": now, "b": now - timedelta(days=BLOCKED_DAYS)}
    done = await db.all_(
        conn,
        "SELECT assigned_agent AS a, id, title, status FROM tasks WHERE status = 'COMPLETED' AND finished_at > :s AND finished_at <= :n "
        "ORDER BY finished_at DESC LIMIT 2000",
        p,
    )
    doing = await db.all_(
        conn,
        "SELECT assigned_agent AS a, id, title, status FROM tasks WHERE status IN ('IN_PROGRESS','ASSIGNED','PENDING') "
        "ORDER BY (status = 'IN_PROGRESS') DESC, priority, updated_at DESC LIMIT 2000",
    )
    blocked = await db.all_(
        conn,
        "SELECT assigned_agent AS a, id, title, status FROM tasks WHERE status IN ('WAITING_APPROVAL','WAITING_REVIEW') "
        "OR (status = 'FAILED' AND attempt >= max_attempts AND updated_at > :b) ORDER BY updated_at DESC LIMIT 2000",
        p,
    )
    spent = {
        r["agent_key"]: float(r["usd"])
        for r in await db.all_(
            conn,
            "SELECT agent_key, sum(cost_usd) AS usd FROM model_usage WHERE at > :s AND at <= :n AND agent_key IS NOT NULL GROUP BY agent_key",
            p,
        )
    }

    def group(rows: list[Any]) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(str(r["a"]), []).append(_brief(r))
        return out

    g_done, g_doing, g_blocked = group(done), group(doing), group(blocked)
    people = []
    for a in await common.agents(conn):
        k = a["agent_key"]
        d, w, b = g_done.get(k, []), g_doing.get(k, []), g_blocked.get(k, [])
        people.append(
            {
                "agent_key": k,
                "display_name": a["display_name"],
                "department": a["department"],
                "kind": a["kind"],
                "state": a["state"],
                "present": a["state"] not in common.AWAY_STATES,
                "done": d[:SHOW],
                "done_count": len(d),
                "doing": w[:SHOW],
                "doing_count": len(w),
                "blocked": b[:SHOW],
                "blocked_count": len(b),
                "spent_usd": round(spent.get(k, 0.0), 4),
            }
        )
    return {
        "since": since.astimezone(UTC).isoformat(),
        "at": now.astimezone(UTC).isoformat(),
        "people": people,
        "totals": {
            "done": len(done),
            "doing": len(doing),
            "blocked": len(blocked),
            "spent_usd": round(sum(spent.values()), 4),
            "present": sum(1 for x in people if x["present"]),
            "absent": sum(1 for x in people if not x["present"]),
        },
        "need_owner": await common.need_owner(conn),
    }


async def _insert(
    conn: AsyncConnection,
    *,
    day: date,
    scheduled: datetime,
    now: datetime,
    minutes: int,
    status: Literal["held", "skipped"],
    trigger: Literal["schedule", "owner"],
    actor: str,
    report: dict[str, Any],
    attendees: list[str],
) -> dict[str, Any] | None:
    row = await db.one(
        conn,
        INSERT_SQL,
        {
            "i": uuid7(),
            "d": day,
            "sch": scheduled,
            "st": now,
            "en": now + timedelta(minutes=minutes if status == "held" else 0),
            "s": status,
            "t": trigger,
            "att": attendees,
            "r": json.dumps(report, ensure_ascii=False),
            "v": VERSION,
            "by": actor,
        },
    )
    return dict(row) if row else None


async def hold(
    conn: AsyncConnection, *, now: datetime, trigger: Literal["schedule", "owner"], actor: str, request_id: str | None = None
) -> dict[str, Any]:
    """Họp ngay bây giờ (lịch tới giờ, hoặc Owner bấm "Họp ngay"). Hôm nay đã họp thì `STANDUP_EXISTS`."""
    cfg = await office_settings.get(conn)
    day = now.astimezone(VN).date()
    report = await build(conn, now)
    attendees = [p["agent_key"] for p in report["people"] if p["present"]]
    row = await _insert(
        conn, day=day, scheduled=slot(cfg, day), now=now, minutes=cfg.standup_minutes, status="held", trigger=trigger,
        actor=actor, report=report, attendees=attendees,
    )  # fmt: skip
    if row is None:
        raise AppError("STANDUP_EXISTS", "Hôm nay văn phòng đã họp giao ban (hoặc đã ghi lỡ họp).", 409)
    t = report["totals"]
    await audit.record(
        conn, actor, "office.standup", f"standup:{day.isoformat()}",
        {"present": t["present"], "done": t["done"], "doing": t["doing"], "blocked": t["blocked"], "trigger": trigger},
        request_id=request_id,
    )  # fmt: skip
    return row


async def tick(now: datetime | None = None) -> str | None:
    """Worker gọi mỗi vòng: tới giờ thì họp; lỡ quá `CATCH_UP` thì ghi `skipped`. Trả id buổi họp vừa tạo (nếu có)."""
    now = now or datetime.now(UTC)
    async with db.engine().begin() as c:
        cfg = await office_settings.get(c)
        day = now.astimezone(VN).date()
        if not cfg.standup_enabled or day.isoweekday() not in cfg.standup_weekdays:
            return None
        at = slot(cfg, day)
        if now < at or await db.scalar(c, "SELECT 1 FROM standups WHERE day = :d", {"d": day}):
            return None
        if now - at > CATCH_UP:
            reason = (
                f"Lúc {cfg.standup_time} máy tắt hoặc worker không chạy; quá {int(CATCH_UP.total_seconds() // 3600)} giờ nên không họp bù"
            )
            row = await _insert(
                c, day=day, scheduled=at, now=now, minutes=0, status="skipped", trigger="schedule", actor="system:office",
                report={"reason": reason}, attendees=[],
            )  # fmt: skip
            if row:
                await audit.record(c, "system:office", "office.standup_skipped", f"standup:{day.isoformat()}", {}, reason=reason)
                log.info("Bỏ giao ban %s: %s", day, reason)
                return str(row["id"])
            return None
        try:
            row = await hold(c, now=now, trigger="schedule", actor="system:office")
        except AppError:  # worker khác vừa họp xong
            return None
        if now - at > timedelta(minutes=5):
            log.info("Giao ban %s họp bù trễ %d phút", day, int((now - at).total_seconds() // 60))
        return str(row["id"])


async def current(conn: AsyncConnection, now: datetime) -> dict[str, Any] | None:
    """Buổi giao ban gần nhất của hôm nay (đang họp hoặc đã xong), hoặc None."""
    row = await db.one(
        conn,
        CURRENT_SQL,
        {"d": now.astimezone(VN).date()},
    )
    return dict(row) if row else None


async def history(conn: AsyncConnection, limit: int = 14) -> list[dict[str, Any]]:
    rows = await db.all_(conn, f"SELECT {COLS} FROM standups ORDER BY day DESC LIMIT :l", {"l": limit})  # noqa: S608
    return [dict(r) for r in rows]
