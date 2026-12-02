"""Mẫu sửa lặp lại → ứng viên quy tắc phong cách (BRAIN_SPEC §7.4 "Mới so với bản hiện tại").

Nguồn ghi chú (120 ngày): nhân viên website sửa / từ chối / gỡ bản nháp AI kèm ghi chú (`website_feedback`), và người
review (Owner) yêu cầu sửa hoặc từ chối kèm ghi chú (`task_reviews`). Ghi chú được bỏ dấu, tách từ khóa, gom nhóm theo độ
giống (Jaccard từ khóa ≥ 0,5). Nhóm có ≥ 3 ghi chú từ ≥ 3 việc khác nhau → một ứng viên **quy trình** (procedural) đưa qua
5 cửa của Validator; quy trình không bao giờ tự duyệt, nên luôn chờ Owner.

Không dùng LLM: câu chữ của quy tắc là nguyên văn ghi chú ngắn nhất trong nhóm, kèm số lần và nơi lặp lại.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import db
from app.memory import textnorm

WINDOW_DAYS = 120
MIN_REPEATS = 3
SIMILAR = 0.5
STOP = set(
    "cua va la cho khi thi cac nhung mot nay do de duoc bi khong co nen vao ra len den voi trong tren duoi bai viet ban nhap "
    "can phai hay rat qua lai nua cung van da dang se roi theo nhu".split()
)


def tokens(text: str) -> frozenset[str]:
    return frozenset(w for w in re.findall(r"[a-z0-9]+", textnorm.fold(text)) if len(w) >= 3 and w not in STOP)


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


async def notes(conn: AsyncConnection) -> list[dict[str, Any]]:
    web = await db.all_(
        conn,
        "SELECT 'feedback:' || client_ref AS ref, task_id::text AS task_id, agent_key, note, coalesce(reviewed_at, updated_at) AS at "
        "FROM website_feedback WHERE status IN ('edited','rejected','retracted') AND note IS NOT NULL AND length(trim(note)) >= 8 "
        "AND updated_at >= now() - make_interval(days => :d)",
        {"d": WINDOW_DAYS},
    )
    rev = await db.all_(
        conn,
        "SELECT 'review:' || r.task_id || ':' || r.round AS ref, r.task_id::text AS task_id, t.assigned_agent AS agent_key, "
        "r.notes AS note, r.created_at AS at FROM task_reviews r JOIN tasks t ON t.id = r.task_id "
        "WHERE (r.reviewer LIKE 'user:%' OR r.reviewer = 'owner') AND r.verdict <> 'approve' AND r.notes IS NOT NULL "
        "AND length(trim(r.notes)) >= 8 AND r.created_at >= now() - make_interval(days => :d)",
        {"d": WINDOW_DAYS},
    )
    return sorted([dict(r) for r in [*web, *rev]], key=lambda r: r["at"])


def cluster(items: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    groups: list[tuple[frozenset[str], list[dict[str, Any]]]] = []
    for it in items:
        tk = tokens(it["note"])
        if len(tk) < 2:
            continue
        best = max(groups, key=lambda g: jaccard(g[0], tk), default=None)
        if best is not None and jaccard(best[0], tk) >= SIMILAR:
            best[1].append(it)
        else:
            groups.append((tk, [it]))
    return [g for _, g in groups]


async def propose_rules(conn: AsyncConnection) -> dict[str, int]:
    from app.learning import service

    out = {"notes": 0, "groups": 0, "proposed": 0, "already": 0}
    items = await notes(conn)
    out["notes"] = len(items)
    for g in cluster(items):
        tasks = {it["task_id"] for it in g if it["task_id"]}
        if len(g) < MIN_REPEATS or len(tasks) < MIN_REPEATS:
            continue
        out["groups"] += 1
        rep = min((it["note"].strip() for it in g), key=len)
        topic = "style:" + hashlib.sha256(" ".join(sorted(tokens(rep))).encode()).hexdigest()[:12]
        if await db.scalar(conn, "SELECT 1 FROM knowledge_candidates WHERE topic = :t LIMIT 1", {"t": topic}):
            out["already"] += 1
            continue
        agents = sorted({it["agent_key"] for it in g if it["agent_key"]})
        depts = {r["department"] for r in await db.all_(conn, "SELECT department FROM agents WHERE agent_key = ANY(:a)", {"a": agents})}
        scope = f"dept:{depts.pop()}" if len(depts) == 1 else "company"
        where = sum(1 for it in g if it["ref"].startswith("feedback:"))
        await service.propose(
            conn,
            proposed_by="learning_engine",
            target_scope=scope,
            title=f"Quy tắc phong cách: {rep[:120]}",
            claim=(
                f"Người duyệt đã góp ý cùng một ý {len(g)} lần cho {len(tasks)} việc của {', '.join(agents) or 'agent'} "
                f"({where} lần trên website, {len(g) - where} lần khi review). Đề xuất thành quy tắc khi viết: {rep}"
            ),
            evidence=[{"source": it["ref"]} for it in g[:30]],
            trust="internal",
            kind="procedural",
            category="brand",
            topic=topic,
        )
        out["proposed"] += 1
    return out
