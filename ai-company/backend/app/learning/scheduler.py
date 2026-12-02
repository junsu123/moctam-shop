"""Learning Scheduler (BRAIN_SPEC §7.1): phiên học có chủ đích, ghi ở `learning_sessions`.

Ba cách bắt đầu:
- `schedule`: mỗi tối sau 21:30 (giờ Việt Nam, máy Owner bật 8:00–22:00), một phiên toàn công ty;
- `failure`: agent có ≥ 2 việc bị từ chối / thất bại kể từ phiên trước của nó (tối đa 1 phiên mỗi 6 giờ);
- `owner`: Owner bấm "Học ngay" (cả công ty hoặc một agent, kèm mục tiêu).

Một phiên toàn công ty: nhập phản hồi website → gom mẫu sửa lặp lại thành ứng viên quy tắc → chạy 5 cửa cho ứng viên đang chờ
→ với từng agent: thang bằng chứng, gom trí nhớ cũ, liệt kê lỗ hổng (việc bị từ chối/thất bại kèm góp ý) → AI đề xuất cải
thiện bộ não từ bài học L2 (5c: chạy bóng trước, Owner thăng hạng). Phiên của một
agent chỉ làm phần của agent đó. Các bước hiện không gọi model (chi phí 0); `budget_usd` để dành cho bước tra cứu nguồn
ngoài khi có bộ tải trang (Research Collector theo lịch).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import audit, db
from app.core.errors import AppError
from app.core.ids import uuid7

log = logging.getLogger(__name__)
TZ = ZoneInfo("Asia/Ho_Chi_Minh")
NIGHTLY = (21, 30)
FAILURE_MIN = 2
FAILURE_GAP_H = 6
NEGATIVE = ("rejected", "retracted", "web_rejected", "web_retracted")


async def start(conn: AsyncConnection, *, agent_key: str | None, trigger: str, goal: str, actor: str, budget_usd: float = 0.0) -> str:
    sid = str(uuid7())
    try:
        async with conn.begin_nested():
            await db.execute(
                conn,
                "INSERT INTO learning_sessions (id, agent_key, goal, trigger, budget_usd, created_by) VALUES (:i, :a, :g, :t, :b, :by)",
                {"i": sid, "a": agent_key, "g": goal[:500], "t": trigger, "b": budget_usd, "by": actor},
            )
    except IntegrityError as e:
        if "learning_sessions_one_running" in str(e):
            raise AppError("LEARNING_SESSION_RUNNING", "Đang có một phiên học chạy cho phạm vi này.", 409) from e
        raise AppError("AGENT_NOT_FOUND", "Không có agent này.", 404) from e
    await audit.record(conn, actor, "learning.session_started", f"learning_session:{sid}", {"agent": agent_key, "trigger": trigger})
    return sid


async def gaps(conn: AsyncConnection, agent: str, days: int = 14) -> list[dict[str, Any]]:
    """Lỗ hổng: việc gần đây bị từ chối / thất bại, kèm góp ý của người (nếu có)."""
    rows = await db.all_(
        conn,
        "SELECT e.task_id, t.title, e.task_type, e.outcome, e.human_verdict, h.details->>'note' AS note FROM experience_records e "
        "JOIN tasks t ON t.id = e.task_id LEFT JOIN evaluation_results h ON h.experience_id = e.id AND h.evaluator = 'human' "
        "WHERE e.agent_key = :a AND e.created_at >= now() - make_interval(days => :d) "
        "AND (e.outcome = 'failed' OR e.human_verdict = ANY(:n)) ORDER BY e.created_at DESC LIMIT 10",
        {"a": agent, "d": days, "n": list(NEGATIVE)},
    )
    return [
        {"task_id": str(r["task_id"]), "title": r["title"], "task_type": r["task_type"], "why": r["human_verdict"] or r["outcome"],
         "note": r["note"]}
        for r in rows
    ]  # fmt: skip


async def _step(name: str, summary: dict[str, Any], fn: Any) -> Any:
    """Một bước trong giao dịch riêng: lỗi của bước này ghi vào kết quả, không làm hỏng các bước sau."""
    try:
        async with db.engine().begin() as c:
            r = await fn(c)
        summary[name] = r
        return r
    except AppError as e:
        summary[name] = {"error": e.code}
    except Exception as e:  # noqa: BLE001 — một bước lỗi không được làm dừng phiên học
        log.warning("Phiên học: bước %s lỗi %s", name, type(e).__name__)
        summary[name] = {"error": type(e).__name__}
    return None


async def run(session_id: str) -> dict[str, Any]:
    from app.learning import consolidate, experience, feedback, proposals, service, style

    async with db.engine().connect() as c:
        s = await db.one(c, "SELECT * FROM learning_sessions WHERE id = CAST(:i AS uuid)", {"i": session_id})
        if s is None or s["status"] != "running":
            raise AppError("LEARNING_SESSION_NOT_RUNNING", "Phiên học không ở trạng thái đang chạy.", 409)
        agents = (
            [s["agent_key"]]
            if s["agent_key"]
            else [r["agent_key"] for r in await db.all_(c, "SELECT agent_key FROM agents ORDER BY sort_order")]
        )
    summary: dict[str, Any] = {"agents": {}}
    try:
        if s["agent_key"] is None:
            await _step("feedback", summary, feedback.import_website)
            await _step("style", summary, style.propose_rules)
            summary["knowledge"] = await service.run_pending(100)
        for a in agents:
            per: dict[str, Any] = {}
            await _step("lessons", per, lambda c, a=a: experience.evaluate_agent(c, a))
            await _step("consolidation", per, lambda c, a=a: consolidate.consolidate_agent(c, a))
            await _step("gaps", per, lambda c, a=a: gaps(c, a))
            summary["agents"][a] = per
        if s["agent_key"] is None:  # sau khi có bài học mới: AI đề xuất cải thiện bộ não (chạy bóng trước khi Owner duyệt)
            await _step("proposals", summary, proposals.from_lessons)
        totals = {
            k: sum(int((p.get("lessons") or {}).get(k, 0)) for p in summary["agents"].values()) for k in ("L1", "L2", "written", "retired")
        }
        totals["consolidated"] = sum(int((p.get("consolidation") or {}).get("consolidated", 0)) for p in summary["agents"].values())
        totals["gaps"] = sum(len(p.get("gaps") or []) for p in summary["agents"].values())
        summary["totals"] = totals
        status, error = "completed", None
    except Exception as e:  # noqa: BLE001
        log.warning("Phiên học %s lỗi %s", session_id, type(e).__name__)
        status, error = "failed", type(e).__name__
    async with db.engine().begin() as c:
        await db.execute(
            c,
            "UPDATE learning_sessions SET status = :st, summary = CAST(:s AS jsonb), error = :e, finished_at = now() WHERE id = CAST(:i AS uuid)",
            {"st": status, "s": _json(summary), "e": error, "i": session_id},
        )
        await audit.record(
            c, "learning_engine", f"learning.session_{status}", f"learning_session:{session_id}", summary.get("totals") or {}
        )
    return {"id": session_id, "status": status, "summary": summary}


def _json(o: Any) -> str:
    from app.domain.approvals import _json as j

    return j(o)


async def due(conn: AsyncConnection, now: datetime | None = None) -> list[tuple[str | None, str, str]]:
    """Các phiên cần bắt đầu bây giờ: (agent hoặc None, trigger, mục tiêu)."""
    now = now or datetime.now(UTC)
    local = now.astimezone(TZ)
    out: list[tuple[str | None, str, str]] = []
    night = local.replace(hour=NIGHTLY[0], minute=NIGHTLY[1], second=0, microsecond=0)
    if local >= night:
        done = await db.scalar(
            conn,
            "SELECT 1 FROM learning_sessions WHERE agent_key IS NULL AND trigger = 'schedule' AND started_at >= :n",
            {"n": night.astimezone(UTC)},
        )
        if not done:
            out.append((None, "schedule", f"Học hằng đêm {local:%d/%m/%Y}: phản hồi website, bài học từ kinh nghiệm, gom trí nhớ cũ"))
    rows = await db.all_(
        conn,
        "SELECT e.agent_key, count(*) AS n FROM experience_records e "
        "WHERE (e.outcome = 'failed' OR e.human_verdict = ANY(:neg)) "
        "AND coalesce(e.scored_at, e.created_at) > coalesce((SELECT max(started_at) FROM learning_sessions l WHERE l.agent_key = e.agent_key), "
        "now() - interval '1 day') GROUP BY e.agent_key HAVING count(*) >= :m",
        {"neg": list(NEGATIVE), "m": FAILURE_MIN},
    )
    for r in rows:
        recent = await db.scalar(
            conn,
            "SELECT 1 FROM learning_sessions WHERE agent_key = :a AND started_at >= :t",
            {"a": r["agent_key"], "t": now - timedelta(hours=FAILURE_GAP_H)},
        )
        if not recent:
            out.append((r["agent_key"], "failure", f"Xem lại {r['n']} việc bị từ chối / thất bại gần đây và rút bài học"))
    return out


async def tick() -> list[str]:
    """Worker gọi định kỳ: bắt đầu và chạy các phiên đến hạn."""
    started: list[str] = []
    async with db.engine().begin() as c:
        todo = await due(c)
        for agent, trigger, goal in todo:
            try:
                started.append(await start(c, agent_key=agent, trigger=trigger, goal=goal, actor="system:scheduler"))
            except AppError as e:
                log.info("Bỏ qua phiên học %s: %s", agent or "*", e.code)
    for sid in started:
        await run(sid)
    return started
