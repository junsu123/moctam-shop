"""API Trung tâm học tập. 5a: ứng viên kiến thức + 5 cửa, kiến thức đã học + phiên bản/rollback, nguồn tài liệu, sổ thay đổi.
5b: bài học theo thang bằng chứng, phiên học (Learning Scheduler), nhập phản hồi website."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import audit, db, security
from app.core.errors import AppError
from app.learning import feedback, manager, proposals, scheduler, service, sources

router = APIRouter(tags=["learning"])
Owner = Depends(security.require_role("owner", "manager"))
Viewer = Depends(security.current_user)
SCOPE_RE = r"^(company|dept:[a-z_]+|agent:[a-z0-9_]+)$"


@router.get("/learning/stats")
async def learning_stats(conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Viewer) -> dict[str, Any]:
    rows = await db.all_(conn, "SELECT status, count(*) n FROM knowledge_candidates GROUP BY status")
    ch = await db.scalar(conn, "SELECT count(*) FROM knowledge_changes WHERE created_at > now() - interval '7 days'")
    return {"candidates": {r["status"]: int(r["n"]) for r in rows}, "changes_7d": int(ch or 0)}


@router.get("/learning/candidates")
async def candidate_list(
    status: Literal["pending", "review", "accepted", "rejected", "duplicate", "flagged", "all"] = "review",
    limit: int = Query(default=100, ge=1, le=500),
    conn: AsyncConnection = Depends(db.get_db),
    cur: security.Current = Viewer,
) -> list[dict[str, Any]]:
    rows = await db.all_(
        conn,
        "SELECT k.id, k.proposed_by, k.target_scope, k.title, k.claim, k.evidence, k.trust, k.kind, k.category, k.topic, k.status, k.gates, "
        "k.score, k.risk, k.flags, k.dup_of_memory_id, k.resulting_memory_id, k.approval_id, k.decided_by, k.decided_at, k.decision_note, "
        "k.created_at, s.title AS source_title FROM knowledge_candidates k LEFT JOIN research_sources s ON s.id = k.source_id "
        "WHERE :s = 'all' OR k.status = :s ORDER BY k.created_at DESC LIMIT :n",
        {"s": status, "n": limit},
    )
    return [dict(r) for r in rows]


class DecideIn(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=500)


@router.post("/learning/candidates/{cid}/decide")
async def candidate_decide(
    cid: str, body: DecideIn, conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Owner
) -> dict[str, Any]:
    a = await service.decide(conn, cid, body.approve, cur.actor, body.note or None)
    row = await db.one(conn, "SELECT status, resulting_memory_id FROM knowledge_candidates WHERE id = CAST(:i AS uuid)", {"i": cid})
    return {
        "approval": a["status"],
        "status": row["status"] if row else None,
        "memory_id": str(row["resulting_memory_id"]) if row and row["resulting_memory_id"] else None,
    }


@router.post("/learning/run")
async def learning_run(cur: security.Current = Owner) -> dict[str, int]:
    """Chạy ngay các ứng viên đang chờ qua 5 cửa (worker vẫn tự chạy định kỳ)."""
    return await service.run_pending(100)


class SourceIn(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    content: str = Field(default="", max_length=sources.MAX_CHARS)
    url: str | None = Field(default=None, max_length=1000, pattern=r"^https?://")
    target_scope: str = Field(default="company", pattern=SCOPE_RE)
    trust: Literal["owner", "verified_external", "unverified_external"] = "owner"


@router.get("/learning/sources")
async def source_list(conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Viewer) -> list[dict[str, Any]]:
    rows = await db.all_(
        conn,
        "SELECT s.id, s.kind, s.title, s.url, s.trust, s.status, s.added_by, s.created_at, s.extracted_at, s.last_error, length(s.content) AS chars, "
        "(SELECT count(*) FROM knowledge_candidates k WHERE k.source_id = s.id) AS candidates FROM research_sources s ORDER BY s.created_at DESC LIMIT 200",
    )
    return [dict(r) for r in rows]


@router.post("/learning/sources", status_code=201)
async def source_add(body: SourceIn, cur: security.Current = Owner) -> dict[str, Any]:
    """Owner tải tài liệu lên; lưu xong (giao dịch riêng) mới trích kiến thức (đọc cách ly, gọi model ngoài giao dịch đã ghi audit)."""
    async with db.engine().begin() as conn:
        src = await sources.add_source(conn, title=body.title, content=body.content, url=body.url, trust=body.trust, actor=cur.actor)
        await audit.record(
            conn, cur.actor, "learning.source_added", f"source:{src['id']}", {"title": body.title[:200], "chars": len(body.content)}
        )
    res: dict[str, Any] = {"id": str(src["id"]), "status": src["status"]}
    if src["status"] == "new":
        try:
            res.update(await sources.extract(str(src["id"]), body.target_scope))
        except AppError as e:
            res.update({"status": "failed", "error": e.message})
        res["validated"] = await service.run_pending(50)
    return res


@router.get("/learning/changes")
async def change_list(
    scope: str | None = Query(default=None, pattern=SCOPE_RE), conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Viewer
) -> list[dict[str, Any]]:
    rows = await db.all_(
        conn,
        "SELECT id, scope, topic, version, action, memory_id, previous_memory_id, candidate_id, diff, sources, proposed_by, approved_by, created_at "
        "FROM knowledge_changes WHERE CAST(:s AS text) IS NULL OR scope = :s ORDER BY created_at DESC LIMIT 200",
        {"s": scope},
    )
    return [dict(r) for r in rows]


class RollbackIn(BaseModel):
    scope: str = Field(pattern=SCOPE_RE)
    topic: str = Field(min_length=1, max_length=120)
    reason: str = Field(default="", max_length=300)


@router.post("/learning/rollback")
async def knowledge_rollback(body: RollbackIn, conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Owner) -> dict[str, Any]:
    return await manager.rollback(conn, body.scope, body.topic, cur.actor, body.reason)


@router.post("/learning/sync-products")
async def products_sync(conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Owner) -> dict[str, int]:
    out = await sources.sync_products(conn)
    if "not_configured" in out:
        raise AppError("NOT_CONFIGURED", "Chưa kết nối website (Cài đặt → Website).", 503)
    return out


# ------------------------------------------------------------------ 5b: bài học, phiên học, phản hồi website
@router.get("/learning/lessons")
async def lesson_list(
    level: Literal["L1", "L2", "hints_and_lessons", "all"] = "hints_and_lessons",
    agent: str | None = Query(default=None, pattern=r"^[a-z0-9_]+$"),
    conn: AsyncConnection = Depends(db.get_db),
    cur: security.Current = Viewer,
) -> list[dict[str, Any]]:
    lv = {"L1": ["L1"], "L2": ["L2"], "hints_and_lessons": ["L1", "L2"], "all": ["L0", "L1", "L2", "L3"]}[level]
    rows = await db.all_(
        conn,
        "SELECT l.id, l.agent_key, a.display_name AS agent_name, l.task_type, l.feature, l.value, l.label, l.level, l.n_a, l.n_b, "
        "l.mean_a, l.mean_b, l.diff, l.ci_low, l.ci_high, l.p_better, l.p_perm, l.k_tests, l.confounders, l.method_version, "
        "l.memory_id, l.review_at, l.first_seen_at, l.updated_at FROM experience_lessons l LEFT JOIN agents a ON a.agent_key = l.agent_key "
        "WHERE l.level = ANY(:lv) AND (CAST(:a AS text) IS NULL OR l.agent_key = :a) "
        "ORDER BY l.level DESC, abs(l.diff) DESC, l.updated_at DESC LIMIT 300",
        {"lv": lv, "a": agent},
    )
    return [dict(r) for r in rows]


@router.get("/learning/sessions")
async def session_list(conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Viewer) -> list[dict[str, Any]]:
    rows = await db.all_(
        conn,
        "SELECT s.id, s.agent_key, a.display_name AS agent_name, s.goal, s.trigger, s.budget_usd, s.spent_usd, s.status, s.summary, "
        "s.error, s.created_by, s.started_at, s.finished_at FROM learning_sessions s LEFT JOIN agents a ON a.agent_key = s.agent_key "
        "ORDER BY s.started_at DESC LIMIT 50",
    )
    return [dict(r) for r in rows]


class SessionIn(BaseModel):
    agent_key: str | None = Field(default=None, pattern=r"^[a-z0-9_]+$")
    goal: str = Field(default="", max_length=500)


@router.post("/learning/sessions", status_code=201)
async def session_start(body: SessionIn, cur: security.Current = Owner) -> dict[str, Any]:
    """Owner bấm "Học ngay". Chạy ngay trong request (các bước không gọi model, vài giây), giao dịch riêng từng bước."""
    goal = body.goal.strip() or ("Owner yêu cầu học ngay" + (f" cho {body.agent_key}" if body.agent_key else " cho cả công ty"))
    async with db.engine().begin() as c:
        sid = await scheduler.start(c, agent_key=body.agent_key, trigger="owner", goal=goal, actor=cur.actor)
    return await scheduler.run(sid)


@router.post("/learning/feedback/import")
async def feedback_import(conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Owner) -> dict[str, int]:
    out = await feedback.import_website(conn)
    if "not_configured" in out:
        raise AppError("NOT_CONFIGURED", "Chưa kết nối website (Cài đặt → Website).", 503)
    await audit.record(conn, cur.actor, "learning.feedback_imported", "website_feedback", out)
    return out


# ------------------------------------------------------------------ 5c: đề xuất cải thiện bộ não + chạy bóng
@router.get("/learning/proposals")
async def proposal_list(conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Viewer) -> list[dict[str, Any]]:
    rows = await db.all_(
        conn,
        "SELECT p.*, a.display_name AS agent_name, b.brain_version AS to_version, bb.brain_version AS from_version, ap.status AS approval_status, "
        "(SELECT count(*) FROM brain_shadow_runs r WHERE r.proposal_id = p.id AND r.status = 'done') AS runs_done "
        "FROM improvement_proposals p LEFT JOIN agents a ON a.agent_key = p.agent_key LEFT JOIN agent_brains b ON b.id = p.brain_id "
        "LEFT JOIN agent_brains bb ON bb.id = p.base_brain_id LEFT JOIN approvals ap ON ap.id = p.approval_id "
        "ORDER BY (p.status IN ('shadow','ready')) DESC, p.created_at DESC LIMIT 100",
    )
    return [dict(r) for r in rows]


@router.get("/learning/proposals/{pid}/runs")
async def proposal_runs(pid: str, conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Viewer) -> list[dict[str, Any]]:
    rows = await db.all_(
        conn,
        "SELECT r.id, r.task_id, t.title, t.task_type, r.status, r.real_score, r.shadow_score, r.shadow_output, t.output_data AS real_output, "
        "r.cost_usd, r.error, r.finished_at FROM brain_shadow_runs r JOIN tasks t ON t.id = r.task_id "
        "WHERE r.proposal_id = CAST(:p AS uuid) ORDER BY r.created_at",
        {"p": pid},
    )
    return [dict(r) for r in rows]


class ProposalIn(BaseModel):
    agent_key: str = Field(pattern=r"^[a-z0-9_]+$")
    note: str = Field(min_length=5, max_length=400)
    shadow_target: int = Field(default=proposals.DEFAULT_TARGET, ge=1, le=50)


@router.post("/learning/proposals", status_code=201)
async def proposal_create(body: ProposalIn, conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Owner) -> dict[str, Any]:
    """Owner đề xuất một ghi chú làm việc cho agent: tạo bộ não bóng, chạy thử trên các việc thật tiếp theo rồi mới duyệt."""
    pid = await proposals.create(conn, body.agent_key, [body.note], proposed_by=cur.actor, target=body.shadow_target)
    return {"id": pid}


class CancelIn(BaseModel):
    reason: str = Field(default="", max_length=300)


@router.post("/learning/proposals/{pid}/cancel")
async def proposal_cancel(
    pid: str, body: CancelIn, conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Owner
) -> dict[str, str]:
    await proposals.cancel(conn, pid, cur.actor, body.reason or "Owner hủy")
    return {"status": "cancelled"}
