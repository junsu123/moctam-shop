"""Giải quyết bất đồng (SRS §6.3, AGENT_DESIGN §6, IT-A2A-03).

Cấp trên "hỏi ý kiến" nhiều agent cùng một câu hỏi: các bước `task.delegate` có cùng `consult` tạo một `collaboration_sessions`.
Mỗi agent nộp một phương án (`proposal`: option, rationale, evidence). Khi đủ phương án:
1. Giống nhau → đồng thuận.
2. Khác nhau → Evaluation chấm từng phương án (tất định: bằng chứng KIỂM CHỨNG ĐƯỢC + lý do). Chênh ≥ `MARGIN` → chọn phương án cao.
3. Không rõ → người hỏi (Director) quyết trong kết quả của mình (`decisions`).
4. Director thấy vượt tầm (`escalate`) → AI CEO quyết (việc `decision`); CEO thấy vượt thẩm quyền → Owner duyệt.
5. Quyết định + lý do ghi vào trí nhớ trải nghiệm (episodic) của mọi bên.
Mọi hàm ở đây chống trùng: chạy lại từ checkpoint không tạo phiên, việc hay bài học thứ hai.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import db
from app.core.ids import uuid7
from app.domain.approvals import _json
from app.memory.textnorm import fold

MARGIN = 0.2  # chênh điểm tối thiểu để Evaluation tự chọn
PROPOSAL_CRITERIA = [
    {"type": "required_fields", "fields": ["option", "rationale", "evidence"], "description": "có phương án, lý do và bằng chứng"}
]


def topic_key(topic: str) -> str:
    return "_".join(fold(topic).split())[:80] or "y_kien"


async def add_option(conn: AsyncConnection, task_id: str, root_id: str, topic: str, agent: str, child_id: str) -> str:
    """Ghi một phương án sẽ nộp vào phiên hỏi ý kiến của việc `task_id` (tạo phiên nếu chưa có)."""
    key = topic_key(topic)
    await db.execute(
        conn,
        "INSERT INTO collaboration_sessions(id, root_task_id, task_id, topic_key, topic) VALUES (:id, CAST(:r AS uuid), CAST(:t AS uuid), :k, :tp) "
        "ON CONFLICT (task_id, topic_key) DO NOTHING",
        {"id": uuid7(), "r": root_id, "t": task_id, "k": key, "tp": topic[:300]},
    )
    opt = {"agent": agent, "task_id": child_id}
    await db.execute(
        conn,
        "UPDATE collaboration_sessions SET options = options || CAST(:o AS jsonb) WHERE task_id = CAST(:t AS uuid) AND topic_key = :k "
        "AND NOT options @> CAST(:o AS jsonb)",
        {"o": _json([opt]), "t": task_id, "k": key},
    )
    return key


async def _score(conn: AsyncConnection, child: dict[str, Any]) -> dict[str, Any]:
    """Điểm của một phương án: rubric `proposal` (tất định) + tỉ lệ bằng chứng kiểm chứng được. Không gọi model."""
    from app.evaluation import rubric

    det = await rubric.deterministic(conn, {**child, "task_type": "proposal"}, [])
    out = child["output_data"] or {}
    ev = out.get("evidence") or []
    ev = ev if isinstance(ev, list) else [ev]
    good, half, _bad = await rubric.verified_sources(conn, str(child["id"]), ev)
    ratio = (good + 0.5 * half) / len(ev) if ev else 0.0
    return {"score": round(0.5 * det.score + 0.5 * ratio, 3), "verified": good, "evidence": len(ev), "gate_failed": det.gate_failed}


async def resolve(conn: AsyncConnection, task_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Sau khi các phương án đã về: trả (đã quyết, còn tranh chấp cần người hỏi quyết)."""
    settled: list[dict[str, Any]] = []
    disputes: list[dict[str, Any]] = []
    rows = await db.all_(conn, "SELECT * FROM collaboration_sessions WHERE task_id = CAST(:t AS uuid) ORDER BY created_at", {"t": task_id})
    for row in rows:
        s: dict[str, Any] = dict(row)
        if s["status"] == "decided":
            settled.append(_settled(s))
            continue
        if s["status"] == "escalated":
            await _from_decision_task(conn, s)
            s = dict(await db.one(conn, "SELECT * FROM collaboration_sessions WHERE id = :i", {"i": s["id"]}) or s)
            if s["status"] == "decided":
                settled.append(_settled(s))
            continue
        ids = [o["task_id"] for o in s["options"]]
        kids = {str(r["id"]): dict(r) for r in await db.all_(conn, "SELECT * FROM tasks WHERE id = ANY(CAST(:i AS uuid[]))", {"i": ids})}
        opts = []
        for o in s["options"]:
            k = kids.get(o["task_id"])
            if k is None or k["status"] != "COMPLETED" or not (k["output_data"] or {}).get("option"):
                continue
            sc = await _score(conn, k)
            out = k["output_data"]
            opts.append({"agent": o["agent"], "task_id": o["task_id"], "option": str(out["option"])[:500],
                         "rationale": str(out.get("rationale") or "")[:800], "evidence": out.get("evidence") or [], **sc})  # fmt: skip
        await db.execute(
            conn, "UPDATE collaboration_sessions SET evidence = CAST(:e AS jsonb) WHERE id = :i",
            {"e": _json({"options": opts}), "i": s["id"]},
        )  # fmt: skip
        if not opts:
            await record(conn, s, None, "không có phương án nào hoàn thành", "evaluation")
        elif len({fold(o["option"]) for o in opts}) == 1:
            await record(conn, s, opts[0]["agent"], "các bên cùng một phương án", "consensus", opts)
        else:
            ranked = sorted(opts, key=lambda o: o["score"], reverse=True)
            if len(ranked) == 1 or ranked[0]["score"] - ranked[1]["score"] >= MARGIN:
                why = f"bằng chứng kiểm chứng được tốt hơn rõ ({ranked[0]['score']:.2f} so với {ranked[1]['score'] if len(ranked) > 1 else 0:.2f})"
                await record(conn, s, ranked[0]["agent"], why, "evaluation", opts)
            else:
                disputes.append({"session_id": str(s["id"]), "topic": s["topic"], "options": ranked})
                continue
        s = dict(await db.one(conn, "SELECT * FROM collaboration_sessions WHERE id = :i", {"i": s["id"]}) or s)
        settled.append(_settled(s))
    return settled, disputes


def _settled(s: dict[str, Any]) -> dict[str, Any]:
    d = s["decision"] or {}
    return {"topic": s["topic"], "chosen_agent": d.get("chosen_agent"), "option": d.get("option"), "reason": d.get("reason"),
            "decided_by": s["decided_by"]}  # fmt: skip


async def record(
    conn: AsyncConnection,
    s: dict[str, Any],
    chosen: str | None,
    reason: str,
    decided_by: str,
    opts: list[dict[str, Any]] | None = None,
) -> None:
    """Chốt quyết định (một lần) và ghi vào trí nhớ trải nghiệm của mọi bên (BRAIN_SPEC §7.2: episodic, không ghi thẳng bài học)."""
    from app.memory import store

    if opts is None:
        opts = list((s.get("evidence") or {}).get("options") or [])
    option = next((o["option"] for o in opts if o["agent"] == chosen), None)
    row = await db.one(
        conn,
        "UPDATE collaboration_sessions SET status = 'decided', decision = CAST(:d AS jsonb), decided_by = :by, decided_at = now() "
        "WHERE id = :i AND status <> 'decided' RETURNING *",
        {"d": _json({"chosen_agent": chosen, "option": option, "reason": reason[:800]}), "by": decided_by, "i": s["id"]},
    )
    if row is None:
        return
    who = {"evaluation": "Evaluation (bằng chứng)", "consensus": "đồng thuận"}.get(decided_by, decided_by.removeprefix("agent:"))
    text = (
        f'Bất đồng "{s["topic"]}". Các phương án: '
        + "; ".join(f"{o['agent']}: {o['option'][:160]} (điểm {o.get('score', '?')})" for o in opts)
        + f". Quyết định ({who}): "
        + (f"chọn phương án của {chosen}" if chosen else "không chọn phương án nào")
        + f". Lý do: {reason}"
    )
    parties = {o["agent"] for o in opts}
    if decided_by.startswith("agent:"):
        parties.add(decided_by.removeprefix("agent:"))
    owner = await db.scalar(conn, "SELECT assigned_agent FROM tasks WHERE id = :t", {"t": s["task_id"]})
    if owner:
        parties.add(str(owner))
    for a in sorted(parties):
        mine = next((o for o in opts if o["agent"] == a), None)
        await store.remember_episode(
            conn,
            a,
            title=f"Quyết định bất đồng: {s['topic']}"[:200],
            content=text[:3000],
            task_id=mine["task_id"] if mine else str(s["task_id"]),
            task_type="proposal" if mine else "decision",
            outcome="success" if (mine is None or chosen == a) else "partial",
            metadata={"collab_session": str(s["id"]), "chosen": chosen, "decided_by": decided_by},
            confidence=0.8,
        )


async def escalate(conn: AsyncConnection, parent: dict[str, Any], dispute: dict[str, Any], view: dict[str, Any]) -> str:
    """Director thấy vượt tầm: giao AI CEO quyết (việc `decision`, con của việc hiện tại; chống trùng theo phiên)."""
    from app.tasks import engine

    sid = dispute["session_id"]
    budget = round(max(0.01, min(0.1, float(parent["budget_usd"]) - float(parent["spent_usd"]))), 4)
    deadline = parent["deadline"] or datetime.now(UTC) + timedelta(hours=24)
    t = await engine.create(
        conn,
        title=f"Quyết bất đồng: {dispute['topic']}"[:300],
        description="Hai agent đưa phương án khác nhau, Evaluation không phân định rõ, cấp dưới đề nghị anh/chị quyết. "
        "Kết quả: chosen_agent, reason; vượt thẩm quyền (giá, ngân sách, chính sách) thì escalate = true để Owner quyết.",
        created_by=f"agent:{parent['assigned_agent']}",
        assigned_agent="ai_ceo",
        task_type="decision",
        parent_id=str(parent["id"]),
        input_data={"session_id": sid, "topic": dispute["topic"], "options": dispute["options"], "director_view": view},
        success_criteria=[{"type": "required_fields", "fields": ["chosen_agent", "reason"], "description": "có phương án chọn và lý do"}],
        budget_usd=budget,
        deadline=deadline,
        autonomy_max=int(parent["autonomy_max"]),
        idempotency_key=f"decide:{sid}",
    )
    await engine.add_dependency(conn, str(parent["id"]), str(t["id"]))
    await db.execute(
        conn, "UPDATE collaboration_sessions SET status = 'escalated' WHERE id = CAST(:i AS uuid) AND status = 'open'", {"i": sid}
    )
    await engine.log_event(
        conn, str(parent["id"]), "escalated", f"Đưa AI CEO quyết bất đồng: {dispute['topic'][:200]}", data={"session": sid}
    )
    return str(t["id"])


async def _from_decision_task(conn: AsyncConnection, s: dict[str, Any]) -> None:
    t = await db.one(
        conn,
        "SELECT * FROM tasks WHERE parent_id = CAST(:p AS uuid) AND task_type = 'decision' AND input_data->>'session_id' = :s "
        "ORDER BY created_at DESC LIMIT 1",
        {"p": s["task_id"], "s": str(s["id"])},
    )
    if t is None or t["status"] not in ("COMPLETED", "CANCELLED") and not (t["status"] == "FAILED" and t["attempt"] >= t["max_attempts"]):
        return
    owner = await db.one(
        conn,
        "SELECT status, decided_by, decision_note FROM approvals WHERE subject_type = 'task_output' AND subject_id = :t "
        "AND status IN ('approved','rejected') ORDER BY decided_at DESC LIMIT 1",
        {"t": str(t["id"])},
    )
    out = t["output_data"] or {}
    if t["status"] == "COMPLETED":
        by = str(owner["decided_by"]) if owner and owner["status"] == "approved" else "agent:ai_ceo"
        await record(conn, s, out.get("chosen_agent"), str(out.get("reason") or ""), by)
    else:
        why = (owner["decision_note"] if owner else None) or t["error"] or "cấp trên không chọn phương án nào"
        await record(conn, s, None, str(why), str(owner["decided_by"]) if owner else "agent:ai_ceo")


def disputes_prompt(disputes: list[dict[str, Any]], is_ceo: bool) -> list[str]:
    out = ["# Bất đồng cần bạn quyết (Evaluation không phân định rõ)"]
    for d in disputes:
        out.append(f'- Chủ đề "{d["topic"]}":')
        for o in d["options"]:
            body = json.dumps({k: o[k] for k in ("option", "rationale", "evidence", "score", "verified")}, ensure_ascii=False, default=str)
            out.append(f"  - {o['agent']}: <du_lieu>{body[:1500]}</du_lieu>")
    up = "Owner" if is_ceo else "AI CEO"
    out.append(
        "Trong output thêm decisions: [{topic, chosen_agent, reason, escalate}]. chosen_agent là một trong các agent ở trên. "
        f"Chỉ đặt escalate = true khi vượt thẩm quyền của bạn (giá, ngân sách, chính sách, khác phòng): {up} sẽ quyết."
    )
    return out


def check_decisions(output: dict[str, Any], disputes: list[dict[str, Any]]) -> list[str]:
    got = {fold(str(d.get("topic", ""))): d for d in output.get("decisions") or [] if isinstance(d, dict)}
    problems = []
    for d in disputes:
        x = got.get(fold(d["topic"]))
        agents = {o["agent"] for o in d["options"]}
        if x is None:
            problems.append(f'chưa quyết bất đồng "{d["topic"]}" (thêm vào decisions)')
        elif not x.get("escalate") and x.get("chosen_agent") not in agents:
            problems.append(f'decisions "{d["topic"]}": chosen_agent phải là một trong {sorted(agents)}')
        elif not str(x.get("reason") or "").strip():
            problems.append(f'decisions "{d["topic"]}": thiếu lý do')
    return problems


def find_decision(output: dict[str, Any], topic: str) -> dict[str, Any]:
    return next((d for d in output.get("decisions") or [] if isinstance(d, dict) and fold(str(d.get("topic", ""))) == fold(topic)), {})
