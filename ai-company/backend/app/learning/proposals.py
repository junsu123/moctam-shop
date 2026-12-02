"""Đề xuất cải thiện bộ não + chạy bóng (BRAIN_SPEC §9 "Thăng hạng an toàn"; Sprint 5c).

Luồng:
1. **Đề xuất**: (a) AI đề xuất từ bài học L2 có thể làm theo (độ dài, tiêu đề dạng câu hỏi, gắn sản phẩm, loại bài);
   (b) Owner gõ một ghi chú làm việc; (c) Owner đưa bản nháp từ tệp YAML vào chạy bóng. (a)(b) tạo phiên bản bộ não mới
   = bản đang chạy + `identity.role.working_notes`, tăng brain/prompt version, trạng thái `shadow`. Không đụng quy tắc cốt lõi.
2. **Chạy bóng**: mỗi việc thật đã xong của agent (sau khi có đề xuất) được chạy lại BƯỚC VIẾT KẾT QUẢ với bộ não mới, trên
   đúng đầu vào + trí nhớ đã truy hồi + kết quả công cụ + góp ý của lần chạy thật (đọc từ checkpoint). Không gọi công cụ, không
   giao, không đổi task. Cả bản thật và bản bóng được chấm như nhau: rubric tất định + giám khảo khác họ (nếu bật).
3. **So sánh** theo cặp (cùng một việc): thắng/hòa/thua, chênh trung bình, kiểm định đổi dấu, số lần trượt cổng.
4. Đủ số việc → tạo phê duyệt thăng hạng (bản nháp YAML: gắn kết quả vào phê duyệt đã có). **Owner quyết**; không bao giờ tự
   thăng hạng. Duyệt → bản bóng thành bản chạy chính thức; từ chối → `rejected`. Quay lại bản trước vẫn là một thao tác.
"""

from __future__ import annotations

import copy
import itertools
import logging
import random
import statistics
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import audit, db
from app.core.errors import AppError
from app.core.ids import uuid7
from app.learning import evidence as ev

log = logging.getLogger(__name__)
DEFAULT_TARGET = 5
MAX_ATTEMPTS = 2
EXCLUDE_TYPES = ("review", "decision")  # việc phán xử của người/agent khác: không chạy bóng
ACTIONABLE = {"length", "title_question", "product", "kind"}
ACTOR = "learning_engine"


def _bump(v: str) -> str:
    x, y, z = (int(p) for p in v.split("."))
    return f"{x}.{y}.{z + 1}"


def note_for(lesson: dict[str, Any]) -> str | None:
    """Ghi chú làm việc từ một bài học L2 (chỉ đặc trưng agent tự chọn được). Không dùng từ nhân quả."""
    if lesson["feature"] not in ACTIONABLE:
        return None
    verb = "Ưu tiên" if float(lesson["diff"]) > 0 else "Hạn chế"
    n = int(lesson["n_a"]) + int(lesson["n_b"])
    a, b = (f"{float(lesson[k]):.2f}".replace(".", ",") for k in ("mean_a", "mean_b"))
    text = (
        f"Với việc «{lesson['task_type']}»: {verb.lower()} {lesson['label']} "
        f"(bài học L2, {n} mẫu: điểm {a} so với {b}; tương quan, đang kiểm chứng)."
    )
    text = text[0].upper() + text[1:]
    return None if ev.causal_phrases(text) else text[:400]


# ------------------------------------------------------------------ tạo đề xuất
async def _open(conn: AsyncConnection, agent: str) -> dict[str, Any] | None:
    r = await db.one(conn, "SELECT * FROM improvement_proposals WHERE agent_key = :a AND status IN ('shadow','ready')", {"a": agent})
    return dict(r) if r else None


async def create(
    conn: AsyncConnection, agent: str, notes: list[str], *, proposed_by: str, evidence: list[Any] | None = None,
    target: int = DEFAULT_TARGET,
) -> str:  # fmt: skip
    """Đề xuất thêm ghi chú làm việc → phiên bản bộ não `shadow`. Mỗi agent một đề xuất đang mở."""
    from app.brain import registry

    if await _open(conn, agent):
        raise AppError("PROPOSAL_OPEN", "Agent này đang có một đề xuất chạy bóng hoặc chờ duyệt.", 409)
    active = await db.one(conn, "SELECT bundle FROM agent_brains WHERE agent_key = :a AND state = 'active'", {"a": agent})
    if active is None:
        raise AppError("BRAIN_NOT_FOUND", "Agent chưa có bộ não đang chạy.", 404)
    data = copy.deepcopy(dict(active["bundle"]))
    role = data["identity"]["role"]
    cur = list(role.get("working_notes") or [])
    new = [n.strip() for n in notes if n.strip() and n.strip() not in cur]
    if not new:
        raise AppError("PROPOSAL_EMPTY", "Ghi chú này đã có trong bộ não đang chạy.", 409)
    if len(cur) + len(new) > 20:
        raise AppError("PROPOSAL_TOO_MANY", "Bộ não đã có 20 ghi chú làm việc; bỏ bớt trong tệp YAML trước.", 409)
    role["working_notes"] = cur + new
    v = data["versions"]
    v["brain_version"], v["prompt_version"] = _bump(v["brain_version"]), _bump(v["prompt_version"])
    actor = ACTOR if proposed_by == ACTOR else f"proposal:{proposed_by}"
    sh = await registry.create_shadow(conn, agent, data, actor, component="working_notes")
    pid = str(uuid7())
    try:
        async with conn.begin_nested():
            await db.execute(
                conn,
                "INSERT INTO improvement_proposals (id, agent_key, component, proposal, change, evidence, base_brain_id, brain_id, shadow_target, proposed_by) "
                "VALUES (:i, :a, 'working_notes', :p, CAST(:c AS jsonb), CAST(:e AS jsonb), :b, :s, :t, :by)",
                {"i": pid, "a": agent, "p": "\n".join(new), "c": _json({"add_notes": new, "from": sh["from"], "to": sh["to"], "diff": sh["diff"]}),
                 "e": _json(evidence or []), "b": sh["base_brain_id"], "s": sh["brain_id"], "t": target, "by": proposed_by},
            )  # fmt: skip
    except IntegrityError as e:
        raise AppError("PROPOSAL_OPEN", "Agent này đang có một đề xuất chạy bóng hoặc chờ duyệt.", 409) from e
    await audit.record(conn, proposed_by, "learning.proposal_created", f"proposal:{pid}", {"agent": agent, "notes": new, "to": sh["to"]})
    return pid


async def attach_draft(conn: AsyncConnection, brain_id: str, agent: str, actor: str, target: int = DEFAULT_TARGET) -> str:
    """Bản nháp từ tệp YAML được Owner đưa vào chạy bóng: tạo đề xuất loại `bundle`, gắn phê duyệt thăng hạng đang chờ."""
    if await _open(conn, agent):
        raise AppError("PROPOSAL_OPEN", "Agent này đang có một đề xuất chạy bóng hoặc chờ duyệt.", 409)
    b = await db.one(conn, "SELECT brain_version, created_by FROM agent_brains WHERE id = CAST(:i AS uuid)", {"i": brain_id})
    base = await db.scalar(conn, "SELECT id FROM agent_brains WHERE agent_key = :a AND state = 'active'", {"a": agent})
    appr = await db.scalar(
        conn,
        "SELECT id FROM approvals WHERE subject_type = 'brain' AND subject_id = :b AND status = 'pending' ORDER BY created_at DESC LIMIT 1",
        {"b": brain_id},
    )
    pid = str(uuid7())
    await db.execute(
        conn,
        "INSERT INTO improvement_proposals (id, agent_key, component, proposal, base_brain_id, brain_id, shadow_target, approval_id, proposed_by) "
        "VALUES (:i, :a, 'bundle', :p, :b, CAST(:s AS uuid), :t, :ap, :by)",
        {"i": pid, "a": agent, "p": f"Bản {b['brain_version'] if b else '?'} từ tệp bộ não (YAML)", "b": base, "s": brain_id,
         "t": target, "ap": appr, "by": actor},
    )  # fmt: skip
    return pid


async def from_lessons(conn: AsyncConnection) -> dict[str, int]:
    """AI đề xuất: mỗi agent tối đa một đề xuất mở; lấy bài học L2 mạnh nhất có thể làm theo, chưa có trong bộ não."""
    out = {"lessons": 0, "proposed": 0, "skipped_open": 0}
    rows = await db.all_(
        conn,
        "SELECT * FROM experience_lessons WHERE level = 'L2' AND feature = ANY(:f) ORDER BY p_perm, abs(diff) DESC",
        {"f": sorted(ACTIONABLE)},
    )
    done: set[str] = set()
    for les in rows:
        out["lessons"] += 1
        agent = les["agent_key"]
        if agent in done:
            continue
        note = note_for(dict(les))
        if note is None:
            continue
        tried = await db.scalar(
            conn, "SELECT 1 FROM improvement_proposals WHERE agent_key = :a AND proposal = :p LIMIT 1", {"a": agent, "p": note}
        )
        if tried:  # đã thử (kể cả bị từ chối): không đề xuất lại cùng nội dung
            continue
        if await _open(conn, agent):
            out["skipped_open"] += 1
            done.add(agent)
            continue
        try:
            await create(conn, agent, [note], proposed_by=ACTOR, evidence=[{"lesson_id": str(les["id"]), "n": les["n_a"] + les["n_b"],
                         "diff": float(les["diff"]), "p_perm": float(les["p_perm"])}])  # fmt: skip
            out["proposed"] += 1
        except AppError as e:
            log.info("Bỏ qua đề xuất cho %s: %s", agent, e.code)
        done.add(agent)
    return out


async def cancel(conn: AsyncConnection, pid: str, actor: str, reason: str) -> None:
    p = await db.one(conn, "SELECT * FROM improvement_proposals WHERE id = CAST(:i AS uuid) FOR UPDATE", {"i": pid})
    if p is None:
        raise AppError("PROPOSAL_NOT_FOUND", "Không có đề xuất này.", 404)
    if p["status"] not in ("shadow", "ready"):
        raise AppError("PROPOSAL_CLOSED", "Đề xuất đã kết thúc.", 409)
    await db.execute(
        conn,
        "UPDATE improvement_proposals SET status = 'cancelled', status_reason = :r, decided_by = :a, decided_at = now(), updated_at = now() "
        "WHERE id = :i",
        {"r": reason[:300], "a": actor, "i": p["id"]},
    )
    if p["component"] == "working_notes":  # bản bóng do đề xuất tạo ra: bỏ luôn; bản nháp YAML thì để phê duyệt của nó quyết
        await db.execute(conn, "UPDATE agent_brains SET state = 'rejected' WHERE id = :b AND state = 'shadow'", {"b": p["brain_id"]})
        if p["approval_id"]:
            await db.execute(
                conn, "UPDATE approvals SET status = 'cancelled', decided_by = :a, decided_at = now() WHERE id = :i AND status = 'pending'",
                {"a": actor, "i": p["approval_id"]},
            )  # fmt: skip
    await audit.record(conn, actor, "learning.proposal_cancelled", f"proposal:{pid}", {"reason": reason[:300]})


# ------------------------------------------------------------------ chạy bóng
async def enqueue(conn: AsyncConnection) -> dict[str, int]:
    """Xếp việc thật mới xong vào hàng chạy bóng; hủy đề xuất có bản gốc đã đổi (so sánh không còn công bằng)."""
    out = {"queued": 0, "cancelled": 0}
    for p in await db.all_(conn, "SELECT * FROM improvement_proposals WHERE status = 'shadow'"):
        active = await db.scalar(conn, "SELECT id FROM agent_brains WHERE agent_key = :a AND state = 'active'", {"a": p["agent_key"]})
        if p["component"] == "working_notes" and str(active) != str(p["base_brain_id"]):
            await cancel(conn, str(p["id"]), "system:learning", "bộ não đang chạy đã đổi trong lúc chạy bóng")
            out["cancelled"] += 1
            continue
        have = int(
            await db.scalar(conn, "SELECT count(*) FROM brain_shadow_runs WHERE proposal_id = :p AND status <> 'failed'", {"p": p["id"]})
            or 0
        )
        need = int(p["shadow_target"]) - have
        if need <= 0:
            continue
        rows = await db.all_(
            conn,
            "SELECT t.id FROM tasks t WHERE t.assigned_agent = :a AND t.status = 'COMPLETED' AND t.output_data IS NOT NULL "
            "AND t.task_type <> ALL(:x) AND coalesce(t.finished_at, t.updated_at) >= :since "
            "AND NOT EXISTS (SELECT 1 FROM brain_shadow_runs r WHERE r.brain_id = :b AND r.task_id = t.id) "
            "ORDER BY coalesce(t.finished_at, t.updated_at) LIMIT :n",
            {"a": p["agent_key"], "x": list(EXCLUDE_TYPES), "since": p["created_at"], "b": p["brain_id"], "n": need},
        )
        for r in rows:
            await db.execute(
                conn,
                "INSERT INTO brain_shadow_runs (id, proposal_id, brain_id, task_id) VALUES (:i, :p, :b, :t) ON CONFLICT DO NOTHING",
                {"i": str(uuid7()), "p": p["id"], "b": p["brain_id"], "t": r["id"]},
            )
            out["queued"] += 1
    return out


async def _score(conn: AsyncConnection, t: dict[str, Any], judge_score: float | None | str) -> dict[str, Any]:
    """Cùng thước đo cho bản thật và bản bóng: rubric tất định (cổng + mục mềm) + giám khảo khác họ (nếu bật)."""
    from app.domain import store
    from app.evaluation import rubric
    from app.evaluation import service as evaluation

    det = await rubric.deterministic(conn, t, await evaluation._brand_avoid(conn))
    j: float | None = None
    if judge_score == "call":
        es = await store.get_setting(conn, "evaluation")
        if getattr(es, "llm_judge", False) and t["task_type"] in getattr(es, "judge_task_types", []):
            _k, rb = rubric.rubric_for(t["task_type"])
            j, _m, _d = await evaluation.judge(conn, t, list(rb.get("items") or []))
    elif isinstance(judge_score, float):
        j = judge_score
    auto = 0.0 if det.gate_failed else round(det.score if j is None else (det.score + j) / 2, 3)
    return {"auto": auto, "deterministic": det.score, "gate_failed": det.gate_failed, "judge": j,
            "failed": [i["key"] for i in det.items if not i["ok"]]}  # fmt: skip


async def _run_one(run: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    from app.brain import registry
    from app.gateway import models as gw
    from app.tasks import graph, runtime
    from app.tasks.tools import allowed_receivers

    tid = str(run["task_id"])
    st = await graph.state(tid)
    if not st or not st.get("values"):
        raise AppError("SHADOW_NO_STATE", "Không còn trạng thái của lần chạy thật để chạy lại.", 409)
    vals = st["values"]
    s = {k: vals.get(k) for k in ("upstream", "recalled", "feedback", "results", "children_results", "decided", "disputes")}
    async with db.engine().connect() as c:
        t = dict(await db.one(c, "SELECT * FROM tasks WHERE id = :t", {"t": tid}) or {})
        brain = await registry.resolve(c, t["assigned_agent"], str(run["brain_id"]))
        b = brain.loaded.bundle
        recv = await allowed_receivers(c, t["assigned_agent"])
        r = await gw.complete(
            c, b.model.primary, runtime.system_prompt(b, recv, int(t["autonomy_max"]), await runtime._brand_lines(c, b, t)),
            runtime.task_prompt(t, s, phase="compose"),  # type: ignore[arg-type]
            agent_key=t["assigned_agent"], task_id=tid, purpose="shadow:compose", max_tokens=b.model.parameters.max_output_tokens,
            schema=runtime.Composed,
        )  # fmt: skip
        out = r.data.output
        old_j = await db.scalar(
            c,
            "SELECT er.score FROM evaluation_results er JOIN experience_records e ON e.id = er.experience_id "
            "WHERE e.task_id = :t AND er.evaluator = 'llm_judge'",
            {"t": tid},
        )
        real = await _score(c, t, float(old_j) if old_j is not None else "call")
        shadow = await _score(c, {**t, "output_data": out}, "call" if real["judge"] is not None else None)
    return tid, {"real": real, "shadow": shadow, "output": out, "cost": r.cost_usd}


async def run_pending(limit: int = 3) -> dict[str, int]:
    """Worker gọi: chạy bóng vài việc (gọi model NGOÀI giao dịch), ghi kết quả, chốt đề xuất đủ số việc."""
    out = {"done": 0, "failed": 0, "ready": 0}
    async with db.engine().connect() as c:
        runs = [dict(r) for r in await db.all_(
            c, "SELECT r.* FROM brain_shadow_runs r JOIN improvement_proposals p ON p.id = r.proposal_id "
            "WHERE r.status = 'pending' AND p.status = 'shadow' ORDER BY r.created_at LIMIT :n", {"n": limit},
        )]  # fmt: skip
    for run in runs:
        try:
            _tid, res = await _run_one(run)
            async with db.engine().begin() as c:
                await db.execute(
                    c,
                    "UPDATE brain_shadow_runs SET status = 'done', real_score = CAST(:r AS jsonb), shadow_score = CAST(:s AS jsonb), "
                    "shadow_output = CAST(:o AS jsonb), cost_usd = :cost, attempts = attempts + 1, finished_at = now() WHERE id = :i",
                    {"r": _json(res["real"]), "s": _json(res["shadow"]), "o": _json(res["output"]), "cost": res["cost"], "i": run["id"]},
                )
            out["done"] += 1
        except Exception as e:  # noqa: BLE001 — một lần chạy bóng lỗi không được làm dừng worker
            code = e.code if isinstance(e, AppError) else type(e).__name__
            log.warning("Chạy bóng %s lỗi %s", run["id"], code)
            async with db.engine().begin() as c:
                await db.execute(
                    c,
                    "UPDATE brain_shadow_runs SET attempts = attempts + 1, error = :e, "
                    "status = CASE WHEN attempts + 1 >= :m THEN 'failed' ELSE 'pending' END, "
                    "finished_at = CASE WHEN attempts + 1 >= :m THEN now() END WHERE id = :i",
                    {"e": code, "m": MAX_ATTEMPTS, "i": run["id"]},
                )
            out["failed"] += 1
    async with db.engine().begin() as c:
        for p in await db.all_(c, "SELECT * FROM improvement_proposals WHERE status = 'shadow' FOR UPDATE SKIP LOCKED"):
            if await _refresh(c, dict(p)):
                out["ready"] += 1
    return out


# ------------------------------------------------------------------ so sánh + chốt
def sign_flip_p(diffs: list[float], seed: int = 0) -> float | None:
    """p hai phía của chênh trung bình theo cặp khi đổi dấu ngẫu nhiên (chính xác khi ≤ 12 cặp)."""
    d = [x for x in diffs if x != 0]
    if not d:
        return None
    obs = abs(statistics.fmean(d)) - 1e-12
    if len(d) <= 12:
        sims = [
            abs(statistics.fmean([x * s for x, s in zip(d, signs, strict=True)])) for signs in itertools.product((1, -1), repeat=len(d))
        ]
        return round(sum(1 for v in sims if v >= obs) / len(sims), 4)
    rng = random.Random(seed)  # noqa: S311 — thống kê tất định
    hits = sum(1 for _ in range(4000) if abs(statistics.fmean([x * rng.choice((1, -1)) for x in d])) >= obs)
    return round((hits + 1) / 4001, 4)


def compare(runs: list[dict[str, Any]]) -> dict[str, Any]:
    done = [r for r in runs if r["status"] == "done" and r["real_score"] and r["shadow_score"]]
    diffs = [float(r["shadow_score"]["auto"]) - float(r["real_score"]["auto"]) for r in done]
    n = len(done)
    res: dict[str, Any] = {
        "n": n, "failed_runs": sum(1 for r in runs if r["status"] == "failed"),
        "wins": sum(1 for d in diffs if d > 0.005), "ties": sum(1 for d in diffs if abs(d) <= 0.005), "losses": sum(1 for d in diffs if d < -0.005),
        "mean_real": round(statistics.fmean(float(r["real_score"]["auto"]) for r in done), 3) if n else None,
        "mean_shadow": round(statistics.fmean(float(r["shadow_score"]["auto"]) for r in done), 3) if n else None,
        "mean_diff": round(statistics.fmean(diffs), 3) if n else None,
        "p_sign_flip": sign_flip_p(diffs),
        "gate_failed_real": sum(1 for r in done if r["real_score"]["gate_failed"]),
        "gate_failed_shadow": sum(1 for r in done if r["shadow_score"]["gate_failed"]),
        "judge_used": any(r["shadow_score"].get("judge") is not None for r in done),
        "cost_usd": round(sum(float(r["cost_usd"] or 0) for r in runs), 6),
    }  # fmt: skip
    if n == 0:
        res["verdict"], res["advice"] = "no_data", "Chưa có việc nào chạy bóng xong."
    elif res["gate_failed_shadow"] > res["gate_failed_real"]:
        res["verdict"], res["advice"] = "worse", "Bản mới trượt cổng bắt buộc nhiều hơn bản đang chạy: nên từ chối."
    elif res["mean_diff"] > 0 and (res["p_sign_flip"] or 1) <= 0.1:
        res["verdict"], res["advice"] = "better", "Bản mới tốt hơn rõ ràng trên cùng các việc."
    elif res["mean_diff"] < 0 and (res["p_sign_flip"] or 1) <= 0.1:
        res["verdict"], res["advice"] = "worse", "Bản mới kém hơn rõ ràng trên cùng các việc: nên từ chối."
    else:
        res["verdict"], res["advice"] = "unclear", f"Chưa thấy khác biệt chắc chắn sau {n} việc (có thể cho chạy bóng thêm)."
    return res


async def _refresh(conn: AsyncConnection, p: dict[str, Any]) -> bool:
    """Cập nhật kết quả so sánh; đủ số việc → `ready` + phê duyệt thăng hạng. Trả True khi vừa chuyển sang `ready`."""
    from app.domain import approvals

    runs = [dict(r) for r in await db.all_(conn, "SELECT * FROM brain_shadow_runs WHERE proposal_id = :p", {"p": p["id"]})]
    res = compare(runs)
    await db.execute(
        conn, "UPDATE improvement_proposals SET shadow_results = CAST(:r AS jsonb), updated_at = now() WHERE id = :i",
        {"r": _json(res), "i": p["id"]},
    )  # fmt: skip
    if res["n"] < int(p["shadow_target"]):
        return False
    b = await db.one(conn, "SELECT brain_version FROM agent_brains WHERE id = :b", {"b": p["brain_id"]})
    name = await db.scalar(conn, "SELECT display_name FROM agents WHERE agent_key = :a", {"a": p["agent_key"]})
    shadow_note = {"shadow": res, "proposal_id": str(p["id"])}
    if p["approval_id"]:  # bản nháp YAML: phê duyệt đã có, gắn thêm kết quả chạy bóng
        await db.execute(
            conn,
            "UPDATE approvals SET payload = payload || CAST(:x AS jsonb) WHERE id = :i",
            {"x": _json(shadow_note), "i": p["approval_id"]},
        )
        aid = str(p["approval_id"])
    else:
        base = await db.scalar(conn, "SELECT brain_version FROM agent_brains WHERE id = :b", {"b": p["base_brain_id"]})
        appr = await approvals.create(
            conn, subject_type="brain", subject_id=str(p["brain_id"]), action="promote_brain", risk="high", requested_by=p["proposed_by"],
            ttl_hours=24 * 14,
            title=f"Thăng hạng bộ não {name}: {base} → {b['brain_version'] if b else '?'} (đề xuất cải thiện, đã chạy bóng {res['n']} việc)",
            summary=f"{res['advice']} Thắng {res['wins']}, hòa {res['ties']}, thua {res['losses']}. Thêm ghi chú: {p['proposal'][:300]}",
            payload={"agent": p["agent_key"], "brain_id": str(p["brain_id"]), "from": base, "to": b["brain_version"] if b else None,
                     "diff": (p["change"] or {}).get("diff", [])[:50], **shadow_note},
        )  # fmt: skip
        aid = str(appr["id"])
    await db.execute(
        conn,
        "UPDATE improvement_proposals SET status = 'ready', approval_id = :a, updated_at = now() WHERE id = :i",
        {"a": aid, "i": p["id"]},
    )
    await audit.record(
        conn, "learning_engine", "learning.proposal_ready", f"proposal:{p['id']}", {"verdict": res["verdict"], "n": res["n"]}
    )
    return True


def _json(o: Any) -> str:
    from app.domain.approvals import _json as j

    return j(o)
