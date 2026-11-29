"""Learning Engine 5a: chạy ứng viên kiến thức qua 5 cửa và thực hiện quyết định (BRAIN_SPEC §7.2).

- Worker gọi `run_pending` định kỳ; mỗi ứng viên một giao dịch, lỗi một ứng viên không chặn ứng viên khác.
- Quyết định: chấp nhận (ghi trí nhớ có phiên bản) · trùng (gộp bằng chứng) · cần duyệt (yêu cầu duyệt cho Owner) · gắn cờ
  (mâu thuẫn dữ liệu website, KHÔNG vào trí nhớ, báo Owner) · từ chối.
- Owner duyệt/từ chối trên trang Phê duyệt, Telegram hoặc Trung tâm học tập (`approvals` loại `knowledge`).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import db
from app.core.errors import AppError
from app.core.ids import uuid7
from app.domain import approvals, notify
from app.domain.approvals import _json
from app.learning import manager, validator

log = logging.getLogger("aico.learning")
SUBJECT = "knowledge"


def _now() -> datetime:
    return datetime.now(UTC)


CATEGORY_TEXT = {
    "product": "sản phẩm",
    "brand": "thương hiệu",
    "goal": "mục tiêu",
    "strategy": "chiến lược",
    "policy": "chính sách",
    "other": "khác",
}


async def _decide_row(conn: AsyncConnection, cid: str, decision: str, by: str, reason: str, memory_id: str | None = None) -> None:
    await db.execute(
        conn,
        "INSERT INTO knowledge_approvals(id, candidate_id, decision, decided_by, reason, resulting_memory_id) VALUES (:id, CAST(:c AS uuid), :d, :b, :r, "
        "CAST(:m AS uuid))",
        {"id": uuid7(), "c": cid, "d": decision, "b": by, "r": reason[:1000], "m": memory_id},
    )


async def _set(conn: AsyncConnection, cid: str, **f: Any) -> None:
    sets = ", ".join(f"{k} = :{k}" for k in f)
    for k in ("gates",):
        if k in f:
            f[k] = _json(f[k])
            sets = sets.replace(f"{k} = :{k}", f"{k} = CAST(:{k} AS jsonb)")
    await db.execute(conn, f"UPDATE knowledge_candidates SET {sets}, updated_at = now() WHERE id = CAST(:_id AS uuid)", {**f, "_id": cid})  # noqa: S608


async def accept(conn: AsyncConnection, c: dict[str, Any], v: validator.Verdict, by: str) -> str:
    """Ghi ứng viên thành kiến thức (đã qua 5 cửa hoặc Owner duyệt)."""
    owner = by.startswith(("user:", "telegram:"))
    mid, ver = await manager.write(
        conn,
        scope=c["target_scope"],
        kind=c["kind"],
        title=c["title"],
        content=c["claim"],
        trust="owner" if owner and v.trust != "verified_external" else v.trust,
        confidence=max(v.score, 0.9 if owner else 0.0),
        category=c["category"],
        topic=c.get("topic"),
        evidence=list(c["evidence"] or []) + ([{"source": by, "note": "Owner duyệt"}] if owner else []),
        approved_by=by,
        proposed_by=c["proposed_by"],
        candidate_id=str(c["id"]),
        supersedes=v.supersedes,
        checks={"gates": v.gates, "score": v.score, "validator": validator.VERSION},
    )
    await _set(
        conn, str(c["id"]), status="accepted", resulting_memory_id=mid, decided_by=by, decided_at=_now(), decision_note=f"phiên bản {ver}"
    )
    await _decide_row(conn, str(c["id"]), "accepted", by, v.reason, mid)
    return mid


async def process(conn: AsyncConnection, c: dict[str, Any]) -> str:
    """Chạy một ứng viên qua 5 cửa và thực hiện quyết định. Trả quyết định."""
    v = await validator.validate(conn, c)
    cid = str(c["id"])
    auto = f"auto:validator@{validator.VERSION}"
    await _set(conn, cid, gates=v.gates, score=v.score, risk=v.risk, flags=v.flags)
    if v.decision == "accept":
        await accept(conn, c, v, auto)
    elif v.decision == "duplicate":
        assert v.dup_of
        added = await manager.merge(
            conn, scope=c["target_scope"], memory_id=v.dup_of, evidence=list(c["evidence"] or []), candidate_id=cid, approved_by=auto
        )
        await _set(
            conn,
            cid,
            status="duplicate",
            dup_of_memory_id=v.dup_of,
            decided_by=auto,
            decided_at=_now(),
            decision_note=f"gộp {added} bằng chứng",
        )
        await _decide_row(conn, cid, "duplicate", auto, v.reason, v.dup_of)
    elif v.decision == "flagged":
        await _set(conn, cid, status="flagged", decided_by=auto, decided_at=_now(), decision_note=v.reason[:1000])
        await _decide_row(conn, cid, "flagged", auto, v.reason)
        await notify.enqueue(
            conn, "alert", f"⚠️ Kiến thức mâu thuẫn dữ liệu sản phẩm trên website, đã gắn cờ (không vào trí nhớ): {c['title'][:150]}",
            dedupe_key=f"knowledge-flag:{cid}",
        )  # fmt: skip
    elif v.decision == "review":
        a = await approvals.create(
            conn,
            subject_type=SUBJECT,
            subject_id=cid,
            action=f"knowledge.{c['kind']}",
            title=f"Kiến thức mới ({CATEGORY_TEXT.get(c['category'], c['category'])}, {c['target_scope']}): {c['title']}"[:200],
            summary=f"{c['claim'][:600]}\nVì sao cần anh/chị duyệt: {v.reason}",
            payload={
                "candidate_id": cid,
                "claim": c["claim"],
                "scope": c["target_scope"],
                "evidence": c["evidence"],
                "gates": v.gates,
                "flags": v.flags,
                "supersedes": v.supersedes,
            },  # fmt: skip
            risk=v.risk if v.risk != "low" else "medium",
            requested_by="learning_engine",
            ttl_hours=24 * 14,
        )
        await _set(conn, cid, status="review", approval_id=str(a["id"]), decision_note=v.reason[:1000])
        await _decide_row(conn, cid, "review", auto, v.reason)
    else:
        await _set(conn, cid, status="rejected", decided_by=auto, decided_at=_now(), decision_note=v.reason[:1000])
        await _decide_row(conn, cid, "rejected", auto, v.reason)
    return v.decision


async def run_pending(limit: int = 20) -> dict[str, int]:
    out: dict[str, int] = {}
    async with db.engine().connect() as c:
        ids = [
            str(r["id"])
            for r in await db.all_(
                c, "SELECT id FROM knowledge_candidates WHERE status = 'pending' ORDER BY created_at LIMIT :n", {"n": limit}
            )
        ]
    for i in ids:
        try:
            async with db.engine().begin() as c:
                row = await db.one(
                    c,
                    "SELECT * FROM knowledge_candidates WHERE id = CAST(:i AS uuid) AND status = 'pending' FOR UPDATE SKIP LOCKED",
                    {"i": i},
                )
                if row is None:
                    continue
                d = await process(c, dict(row))
            out[d] = out.get(d, 0) + 1
        except Exception as e:  # noqa: BLE001 — một ứng viên lỗi không chặn các ứng viên khác
            log.warning("Thẩm định ứng viên %s lỗi %s", i, type(e).__name__)
    return out


async def propose(
    conn: AsyncConnection,
    *,
    proposed_by: str,
    target_scope: str,
    title: str,
    claim: str,
    evidence: list[Any],
    trust: str = "internal",
    kind: str = "semantic",
    category: str = "other",
    topic: str | None = None,
    source_id: str | None = None,
) -> str:
    cid = str(uuid7())
    await db.execute(
        conn,
        "INSERT INTO knowledge_candidates(id, proposed_by, target_scope, title, claim, evidence, trust, kind, category, topic, source_id) "
        "VALUES (:id, :by, :sc, :ti, :cl, CAST(:ev AS jsonb), :tr, :k, :ca, :tp, CAST(:src AS uuid))",
        {"id": cid, "by": proposed_by, "sc": target_scope, "ti": title[:200], "cl": claim[:4000], "ev": _json(evidence), "tr": trust,
         "k": kind, "ca": category, "tp": topic, "src": source_id},
    )  # fmt: skip
    return cid


# ------------------------------------------------------------------ Owner quyết (Phê duyệt, Telegram, Trung tâm học tập)
async def _on_approve(conn: AsyncConnection, appr: dict[str, Any], actor: str) -> None:
    c = await db.one(conn, "SELECT * FROM knowledge_candidates WHERE id = CAST(:i AS uuid) FOR UPDATE", {"i": appr["subject_id"]})
    if c is None or c["status"] != "review":
        return
    v = await validator.validate(conn, dict(c))
    if v.decision == "flagged":  # website đổi dữ liệu trong lúc chờ: không ghi kiến thức mâu thuẫn
        await _set(conn, str(c["id"]), status="flagged", decided_by=actor, decided_at=_now(), decision_note=v.reason[:1000])
        await _decide_row(conn, str(c["id"]), "flagged", actor, v.reason)
        return
    if v.decision == "duplicate" and v.dup_of:
        await manager.merge(
            conn,
            scope=c["target_scope"],
            memory_id=v.dup_of,
            evidence=list(c["evidence"] or []),
            candidate_id=str(c["id"]),
            approved_by=actor,
        )
        await _set(conn, str(c["id"]), status="duplicate", dup_of_memory_id=v.dup_of, decided_by=actor, decided_at=_now())
        await _decide_row(conn, str(c["id"]), "duplicate", actor, "Owner duyệt; trùng kiến thức đã có")
        return
    await accept(conn, dict(c), v, actor)


async def _on_reject(conn: AsyncConnection, appr: dict[str, Any], actor: str) -> None:
    c = await db.one(conn, "SELECT id, status FROM knowledge_candidates WHERE id = CAST(:i AS uuid) FOR UPDATE", {"i": appr["subject_id"]})
    if c is None or c["status"] != "review":
        return
    why = appr.get("decision_note") or ("hết hạn, không ai duyệt" if appr["status"] == "expired" else "Owner từ chối")
    await _set(conn, str(c["id"]), status="rejected", decided_by=actor, decided_at=_now(), decision_note=str(why)[:1000])
    await _decide_row(conn, str(c["id"]), "rejected", actor, str(why))


approvals.ON_APPROVE.setdefault(SUBJECT, _on_approve)
approvals.ON_REJECT.setdefault(SUBJECT, _on_reject)
approvals.ON_EXPIRE.setdefault(SUBJECT, _on_reject)


async def decide(conn: AsyncConnection, cid: str, approve: bool, actor: str, note: str | None) -> dict[str, Any]:
    """Quyết từ Trung tâm học tập: đi qua đúng yêu cầu duyệt của ứng viên (một nguồn sự thật, có audit)."""
    aid = await db.scalar(
        conn, "SELECT approval_id FROM knowledge_candidates WHERE id = CAST(:i AS uuid) AND status = 'review'", {"i": cid}
    )
    if aid is None:
        raise AppError("KNOWLEDGE_NOT_IN_REVIEW", "Ứng viên này không ở bước chờ duyệt.", 409)
    return await approvals.decide(conn, str(aid), approve, actor, note)
