"""API Trung tâm học tập (Sprint 5a): ứng viên kiến thức + 5 cửa, kiến thức đã học + phiên bản/rollback, nguồn tài liệu, sổ thay đổi."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import audit, db, security
from app.core.errors import AppError
from app.learning import manager, service, sources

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
