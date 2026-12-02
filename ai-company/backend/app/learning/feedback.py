"""Nhập phản hồi của nhân viên trên website (BRAIN_SPEC §7.4): bản nháp AI được duyệt nguyên văn / sửa rồi đăng / từ chối /
bị gỡ. Mỗi kết quả nối về task đã tạo bản nháp, rồi:

- Evaluation chấm lại task đó (phản hồi người đến muộn; `evaluation.human` đọc `website_feedback`);
- từ chối / sửa / gỡ kèm ghi chú → ghi chú hướng dẫn trong trí nhớ riêng của agent (như góp ý của Owner);
- các ghi chú giống nhau lặp lại → ứng viên quy tắc phong cách (`app.learning.style`).

Bài AI tự xuất bản mà website báo `approved` KHÔNG tính là đồng ý (BRAIN_SPEC §7.4: "không làm gì ≠ đồng ý"); chỉ `retracted`
(nhân viên gỡ) được tính.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import db
from app.core.errors import AppError

log = logging.getLogger(__name__)
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
DECISIVE = ("approved", "edited", "rejected", "retracted")
KEEP = {"pending", "approved", "edited", "rejected", "retracted"}
LABEL = {"approved": "duyệt nguyên văn", "edited": "sửa rồi đăng", "rejected": "từ chối", "retracted": "gỡ bài"}


def _ts(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v).replace(" ", "T")).replace(tzinfo=UTC)  # website lưu UTC (Clock::db)
    except ValueError:
        return None


async def _resolve(conn: AsyncConnection, ref: str) -> tuple[str | None, str | None, bool]:
    """client_ref → (task_id, agent_key, là_bản_nháp). `co:draft:<publish_id|khóa công cụ>` hoặc `co:<publish_id>` (bài đã đăng)."""
    draft = ref.startswith("co:draft:")
    key = ref[9:] if draft else ref[3:]
    if UUID.match(key):
        r = await db.one(conn, "SELECT task_id, agent_key FROM publish_queue WHERE id = CAST(:i AS uuid)", {"i": key})
        if r:
            return (str(r["task_id"]) if r["task_id"] else None), r["agent_key"], draft
    if draft:  # khóa chống trùng của công cụ site.draft (client_ref bị cắt ở 80 ký tự)
        r = await db.one(
            conn,
            "SELECT task_id, agent_key FROM tool_invocations WHERE idempotency_key = :k OR (length(:r) = 80 AND idempotency_key LIKE :p) "
            "ORDER BY at DESC LIMIT 1",
            {"k": key, "r": ref, "p": key.replace("%", r"\%").replace("_", r"\_") + "%"},
        )
        if r:
            return r["task_id"], r["agent_key"], True
    return None, None, draft


async def import_website(conn: AsyncConnection) -> dict[str, int]:
    """Gọi website, ghi `website_feedback`, áp dụng phản hồi mới. Website chưa kết nối → `{"not_configured": 1}`."""
    from app.integrations import website

    try:
        data = await website.feedback(conn)
    except AppError as e:
        if e.code == "NOT_CONFIGURED":
            return {"not_configured": 1}
        raise
    out = {"seen": 0, "new": 0, "changed": 0, "applied": 0, "unmatched": 0}
    for it in data.get("items") or []:
        ref = str(it.get("client_ref") or "")
        if not ref.startswith("co:"):  # bản nháp của văn phòng AI cũ (`ai/`) hoặc nguồn khác
            continue
        out["seen"] += 1
        status = str(it.get("status") or "other")
        status = status if status in KEEP else "other"
        task_id, agent, is_draft = await _resolve(conn, ref)
        if not is_draft and status == "approved":
            status = "other"  # bài AI tự đăng: website báo approved, nhưng không ai duyệt
        if task_id is None:
            out["unmatched"] += 1
        note = (str(it["note"])[:1000] if it.get("note") else None) or None
        row = await db.one(
            conn,
            "INSERT INTO website_feedback (client_ref, kind, task_id, agent_key, status, note, reviewed_at) "
            "VALUES (:r, :k, CAST(:t AS uuid), :a, :s, :n, :rv) "
            "ON CONFLICT (client_ref) DO UPDATE SET status = EXCLUDED.status, note = EXCLUDED.note, reviewed_at = EXCLUDED.reviewed_at, "
            "task_id = coalesce(website_feedback.task_id, EXCLUDED.task_id), agent_key = coalesce(website_feedback.agent_key, EXCLUDED.agent_key), "
            "updated_at = CASE WHEN website_feedback.status IS DISTINCT FROM EXCLUDED.status "
            "OR website_feedback.note IS DISTINCT FROM EXCLUDED.note THEN now() ELSE website_feedback.updated_at END "
            "RETURNING (xmax = 0) AS inserted, *",
            {"r": ref[:200], "k": str(it.get("kind") or "")[:40], "t": task_id, "a": agent, "s": status, "n": note, "rv": _ts(it.get("reviewed_at"))},
        )  # fmt: skip
        assert row is not None
        if row["inserted"]:
            out["new"] += 1
        if row["status"] in DECISIVE and row["applied_status"] != row["status"] and row["task_id"]:
            await _apply(conn, dict(row))
            out["applied"] += 1
            if not row["inserted"]:
                out["changed"] += 1
    return out


async def _apply(conn: AsyncConnection, f: dict[str, Any]) -> None:
    from app.evaluation import service as evaluation
    from app.memory import store as mem

    t = await db.one(conn, "SELECT title, task_type FROM tasks WHERE id = :t", {"t": f["task_id"]})
    if f["note"] and f["status"] in ("edited", "rejected", "retracted") and f["agent_key"] and t:
        await mem.remember_episode(
            conn,
            f["agent_key"],
            title=f'Bài học: nhân viên website {LABEL[f["status"]]} "{t["title"][:140]}"',
            content=f'Bản nháp "{t["title"]}" được nhân viên website {LABEL[f["status"]]}. Ghi chú của người duyệt: {f["note"]}',
            task_id=str(f["task_id"]),
            task_type=t["task_type"],
            outcome="failure" if f["status"] in ("rejected", "retracted") else "partial",
            metadata={"guidance": True, "website_feedback": f["client_ref"]},
            source_ref=f"website:feedback:{f['client_ref']}",
            confidence=0.85,
        )
    await evaluation.mark_dirty(conn, str(f["task_id"]))
    await db.execute(
        conn,
        "UPDATE website_feedback SET applied_status = status, applied_at = now() WHERE client_ref = :r",
        {"r": f["client_ref"]},
    )


async def for_task(conn: AsyncConnection, task_id: str) -> dict[str, Any] | None:
    """Phản hồi website mới nhất có kết luận cho một task (Evaluation dùng)."""
    r = await db.one(
        conn,
        "SELECT client_ref, status, note, reviewed_at FROM website_feedback WHERE task_id = CAST(:t AS uuid) AND status = ANY(:d) "
        "ORDER BY reviewed_at DESC NULLS LAST, updated_at DESC LIMIT 1",
        {"t": task_id, "d": list(DECISIVE)},
    )
    return dict(r) if r else None
