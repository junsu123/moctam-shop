"""Memory Manager + Knowledge Version Manager (BRAIN_SPEC §7.1, SRS §4.5).

- `write`: ghi kiến thức đã duyệt thành semantic/procedural có phiên bản; cùng chủ đề thì bản mới THAY bản cũ (bản cũ `deprecated`).
- `merge`: trùng kiến thức đã có → gộp bằng chứng, không tạo bản thứ hai.
- `rollback`: trả về bản trước của một chủ đề (bản hiện tại `deprecated`, bản trước `active`).
- Mọi thay đổi ghi `knowledge_changes`: phiên bản tăng theo phạm vi, diff, nguồn, người đề xuất, người duyệt, kết quả kiểm tra, bản trước.
Mọi ghi trí nhớ đi qua `app.memory.store` (RLS, vai trò `aico_learning`).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import audit, db
from app.core.errors import AppError
from app.core.ids import uuid7
from app.domain.approvals import _json
from app.memory import store as mem


async def record_change(
    conn: AsyncConnection,
    *,
    scope: str,
    topic: str | None,
    action: Literal["add", "update", "merge_evidence", "rollback", "retire"],
    memory_id: str | None,
    previous: str | None,
    candidate_id: str | None,
    diff: dict[str, Any],
    sources: list[Any],
    proposed_by: str | None,
    approved_by: str,
    checks: dict[str, Any] | None = None,
) -> int:
    await db.execute(conn, "SELECT pg_advisory_xact_lock(hashtext('knowledge_changes:' || :s))", {"s": scope})
    ver = int(await db.scalar(conn, "SELECT coalesce(max(version), 0) + 1 FROM knowledge_changes WHERE scope = :s", {"s": scope}) or 1)
    await db.execute(
        conn,
        "INSERT INTO knowledge_changes(id, scope, topic, version, action, memory_id, previous_memory_id, candidate_id, diff, sources, "
        "proposed_by, approved_by, checks) VALUES (:id, :s, :t, :v, :a, CAST(:m AS uuid), CAST(:p AS uuid), CAST(:c AS uuid), "
        "CAST(:d AS jsonb), CAST(:src AS jsonb), :pb, :ab, CAST(:ck AS jsonb))",
        {"id": uuid7(), "s": scope, "t": topic, "v": ver, "a": action, "m": memory_id, "p": previous, "c": candidate_id, "d": _json(diff),
         "src": _json(sources), "pb": proposed_by, "ab": approved_by, "ck": _json(checks or {})},
    )  # fmt: skip
    return ver


async def write(
    conn: AsyncConnection,
    *,
    scope: str,
    kind: Literal["semantic", "procedural"],
    title: str,
    content: str,
    trust: Any,
    confidence: float,
    category: str,
    topic: str | None,
    evidence: list[Any],
    approved_by: str,
    proposed_by: str | None,
    candidate_id: str | None = None,
    supersedes: str | None = None,
    extra_meta: dict[str, Any] | None = None,
    checks: dict[str, Any] | None = None,
    evidence_level: str | None = None,
    valid_to: datetime | None = None,
) -> tuple[str, int]:
    """Ghi kiến thức đã duyệt. Trả (memory_id, phiên bản của phạm vi)."""
    old = await mem.get_knowledge(conn, scope, supersedes) if supersedes else None
    mid, new = await mem.add_knowledge(
        conn,
        principal=mem.LEARNING,
        scope=scope,
        type_=kind,
        title=title,
        content=content,
        trust=trust,
        confidence=confidence,
        metadata={
            "category": category,
            **({"topic": topic} if topic else {}),
            **({"candidate_id": candidate_id} if candidate_id else {}),
            "approved_by": approved_by,
            **(extra_meta or {}),
        },  # fmt: skip
        source_ref=candidate_id and f"candidate:{candidate_id}",
        evidence=[e if isinstance(e, dict) else {"source": str(e)} for e in evidence],
        topic=topic,
        supersedes=supersedes,
        evidence_level=evidence_level,
        valid_to=valid_to,
        procedure={"key": topic, "version": datetime.now(UTC).strftime("%Y%m%d%H%M%S%f")} if kind == "procedural" and topic else None,
    )
    if not new:  # đúng nội dung này đã có (vd chạy lại): không ghi thay đổi lần hai
        v = await db.scalar(
            conn, "SELECT version FROM knowledge_changes WHERE memory_id = CAST(:m AS uuid) ORDER BY version DESC LIMIT 1", {"m": mid}
        )
        return mid, int(v or 0)
    diff = {"title": [old["title"], title], "content": [old["content"], content]} if old else {"title": [None, title]}
    ver = await record_change(
        conn, scope=scope, topic=topic, action="update" if old else "add", memory_id=mid, previous=supersedes, candidate_id=candidate_id,
        diff=diff, sources=evidence, proposed_by=proposed_by, approved_by=approved_by, checks=checks,
    )  # fmt: skip
    return mid, ver


async def merge(conn: AsyncConnection, *, scope: str, memory_id: str, evidence: list[Any], candidate_id: str, approved_by: str) -> int:
    added = await mem.merge_evidence(conn, scope, memory_id, [e if isinstance(e, dict) else {"source": str(e)} for e in evidence])
    if added:
        await record_change(
            conn, scope=scope, topic=None, action="merge_evidence", memory_id=memory_id, previous=None, candidate_id=candidate_id,
            diff={"evidence_added": added}, sources=evidence, proposed_by=None, approved_by=approved_by,
        )  # fmt: skip
    return added


async def rollback(conn: AsyncConnection, scope: str, topic: str, actor: str, reason: str = "") -> dict[str, Any]:
    """Trả chủ đề về bản trước: bản hiện tại `deprecated`, bản nó thay (`supersedes_id`) thành `active` (LT-04)."""
    cur = await mem.find_by_topic(conn, scope, topic)
    if cur is None:
        raise AppError("KNOWLEDGE_NOT_FOUND", "Chủ đề này không có kiến thức đang hiệu lực.", 404)
    prev_id = str(cur["supersedes_id"]) if cur["supersedes_id"] else None
    if prev_id is None:
        raise AppError("KNOWLEDGE_NO_PREVIOUS", "Đây là bản đầu tiên của chủ đề, không có bản trước để quay lại.", 409)
    await mem.set_status(conn, scope, str(cur["id"]), "deprecated")
    await mem.set_status(conn, scope, prev_id, "active")
    ver = await record_change(
        conn, scope=scope, topic=topic, action="rollback", memory_id=prev_id, previous=str(cur["id"]), candidate_id=None,
        diff={"from": str(cur["id"]), "to": prev_id, "reason": reason}, sources=[], proposed_by=actor, approved_by=actor,
    )  # fmt: skip
    await audit.record(
        conn, actor, "knowledge.rollback", f"knowledge:{scope}:{topic}", {"to": prev_id, "version": ver}, reason=reason or None
    )
    return {"memory_id": prev_id, "version": ver}


async def retire(conn: AsyncConnection, scope: str, memory_id: str, topic: str | None, actor: str, reason: str) -> int:
    await mem.set_status(conn, scope, memory_id, "retired")
    return await record_change(
        conn, scope=scope, topic=topic, action="retire", memory_id=memory_id, previous=None, candidate_id=None,
        diff={"reason": reason}, sources=[], proposed_by=actor, approved_by=actor,
    )  # fmt: skip
