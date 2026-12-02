"""UT-EVAL-01…05 (Evaluation Service bản đầu, BRAIN_SPEC §8), giọng văn thương hiệu (Q-O3), lưới an toàn đánh thức việc chờ duyệt."""

from __future__ import annotations

import uuid
from typing import Any

from httpx import AsyncClient

from tests.conftest import OwnerSession, needs_db
from tests.officekit import FakeModel, done, drain, make_task, rows, task

pytestmark = needs_db

BLOG_OK = {
    "title": "Cách dùng trà gừng mật ong cho đúng vị",
    "meta_description": "Hướng dẫn dùng trà gừng mật ong theo đúng nhãn của xưởng, kèm mẹo pha và bảo quản.",
    "body": "<p>" + "Bạn hãm trà với nước vừa sôi rồi chờ vài phút cho thấm. " * 12 + "</p><h2>Bảo quản</h2><p>"
    + "Đóng kín hộp, để nơi khô ráo, tránh nắng trực tiếp. " * 6 + "</p>",
}  # fmt: skip


def _t(**kw: Any) -> dict[str, Any]:
    base = {"id": str(uuid.uuid4()), "task_type": "blog", "title": "Viết blog", "success_criteria": [], "input_data": {}, "output_data": {}}
    return {**base, **kw}


# ------------------------------------------------------------------ UT-EVAL-01: tầng tất định (cổng chặn + mục mềm + giọng văn)
async def test_ut_eval_01_deterministic_gate_and_soft_items(conn: Any) -> None:
    from app.evaluation import rubric

    ok = await rubric.deterministic(conn, _t(output_data=BLOG_OK), [])
    assert not ok.gate_failed and ok.score == 1.0
    crit = [{"type": "contains", "field": "body", "text": "Xưởng Trà Mộc"}]
    miss = await rubric.deterministic(conn, _t(output_data=BLOG_OK, success_criteria=crit), [])
    assert miss.gate_failed and miss.score == 0.0  # trượt tiêu chí thành công = trượt cổng
    risky = await rubric.deterministic(conn, _t(output_data={**BLOG_OK, "body": BLOG_OK["body"] + "<p>Uống để chữa bệnh cảm.</p>"}), [])
    assert risky.gate_failed and any(i["key"] == "content_gate" and not i["ok"] for i in risky.items)
    soft = await rubric.deterministic(
        conn, _t(output_data={**BLOG_OK, "title": "x" * 70, "body": BLOG_OK["body"] + " thần thánh"}), ["thần thánh"]
    )
    assert not soft.gate_failed and 0 < soft.score < 1
    assert {i["key"] for i in soft.items if not i["ok"]} == {"title_len", "brand_voice"}


# ------------------------------------------------------------------ UT-EVAL-02: phản hồi người 1 / 0,6 / 0, gỡ bài = 0, review của agent không tính
async def test_ut_eval_02_human_scale(office: FakeModel) -> None:
    from app.core import db
    from app.evaluation import service
    from app.tasks import runtime

    async def scored(reviews: list[tuple[str, str]], retract: bool = False) -> tuple[float | None, str | None]:
        t = await make_task(title="Viết FAQ", assigned_agent="content_agent")
        async with db.engine().begin() as c:
            for i, (by, verdict) in enumerate(reviews, 1):
                await runtime.record_review(c, str(t["id"]), i, by, verdict, "góp ý")
            if retract:
                await db.execute(
                    c,
                    "INSERT INTO publish_queue(id, task_id, agent_key, kind, title, body, status, invocation_key, retracted_by) "
                    "VALUES (gen_random_uuid(), :t, 'content_agent', 'faq', 'x', 'y', 'retracted', :k, 'telegram:777')",
                    {"t": t["id"], "k": f"k-{t['id']}"},
                )
            s, v, _ = await service.human(c, await task(str(t["id"])))
        return s, v

    assert await scored([("user:owner", "approve")]) == (1.0, "approved")
    assert await scored([("user:owner", "request_changes"), ("user:owner", "approve")]) == (0.6, "approved_after_changes")
    assert await scored([("user:owner", "reject")]) == (0.0, "rejected")
    assert await scored([("user:owner", "approve")], retract=True) == (0.0, "retracted")
    assert await scored([("agent:marketing_director", "approve")]) == (None, None)  # agent review không phải phản hồi người


# ------------------------------------------------------------------ UT-EVAL-03: LLM-judge khác họ, trọng số theo độ khớp với người
async def test_ut_eval_03_judge_weight_follows_agreement(office: FakeModel) -> None:
    from app.core import db
    from app.evaluation import service

    async def seed(n: int, agree: bool) -> None:
        async with db.engine().begin() as c:
            await db.execute(c, "DELETE FROM evaluation_results")
            await db.execute(c, "DELETE FROM experience_records")
            for i in range(n):
                t = await make_task(title=f"Việc {i}", assigned_agent="content_agent")
                eid = uuid.uuid4()
                await db.execute(
                    c,
                    "INSERT INTO experience_records(id, agent_key, task_id, task_type, outcome, inputs_digest, status) "
                    "VALUES (:e, 'content_agent', :t, 'faq', 'completed', 'x', 'scored')",
                    {"e": eid, "t": t["id"]},
                )
                h = 1.0 if i % 2 else 0.0
                j = h if agree else 1.0 - h
                for ev, s in (("human", h), ("llm_judge", j)):
                    await db.execute(
                        c,
                        "INSERT INTO evaluation_results(id, experience_id, evaluator, rubric_key, rubric_version, score) "
                        "VALUES (gen_random_uuid(), :e, :ev, 'faq', '1', :s)",
                        {"e": eid, "ev": ev, "s": s},
                    )

    async with db.engine().connect() as c:
        assert (await service.judge_agreement(c))["weight"] == 0.0  # chưa có mẫu
    await seed(10, True)
    async with db.engine().connect() as c:
        a = await service.judge_agreement(c)
    assert a["samples"] == 10 and a["kappa"] == 1.0 and a["weight"] == 0.0  # khớp nhưng chưa đủ 50 mẫu
    await seed(50, False)
    async with db.engine().connect() as c:
        assert (await service.judge_agreement(c))["weight"] == 0.0  # đủ mẫu nhưng lệch người
    await seed(50, True)
    async with db.engine().connect() as c:
        assert (await service.judge_agreement(c))["weight"] == 0.15


async def test_judge_is_other_model_family(office: FakeModel) -> None:
    """Bài do Claude viết (hồ sơ writer_vi) thì giám khảo là model OpenAI (hồ sơ judge); đầu ra của agent không tự khai điểm."""
    from app.evaluation import service

    office.script = lambda a, phase, title, prompt: (
        done(
            {
                "title": "Trà gừng pha sữa được không?",
                "body": "Được. Bạn hãm trà như thường rồi thêm sữa ấm, khuấy đều là dùng được.",
                "score": 1.0,
            }
        )
        if phase == "plan"
        else None
    )
    t = await make_task(title="Viết FAQ pha sữa", assigned_agent="content_agent", task_type="faq", requires_review=True, reviewer="owner")
    await drain()
    from app.core import db
    from app.tasks import runtime

    async with db.engine().begin() as c:
        await runtime.record_review(c, str(t["id"]), 1, "user:owner", "approve", "")
    await drain()
    await service.run_pending()
    res = await rows("SELECT evaluator, score, weight, evaluator_model_id FROM evaluation_results ORDER BY evaluator")
    judge = next(r for r in res if r["evaluator"] == "llm_judge")
    writer = await rows(
        "SELECT DISTINCT m.provider_id FROM model_usage u JOIN model_registry m ON m.id = u.model_id WHERE u.purpose LIKE 'task:%'"
    )
    judged = await rows("SELECT provider_id FROM model_registry WHERE id = :m", {"m": judge["evaluator_model_id"]})
    assert writer == [{"provider_id": "anthropic"}] and judged == [{"provider_id": "openai"}]
    assert float(judge["weight"]) == 0.0  # chưa đo độ khớp với người: không tính
    exp = (await rows("SELECT score, score_breakdown FROM experience_records"))[0]
    assert set(exp["score_breakdown"]["layers"]) == {"deterministic", "human"}  # "score": 1.0 agent tự ghi không có tác dụng


# ------------------------------------------------------------------ UT-EVAL-04: bằng chứng phải kiểm chứng được
async def test_ut_eval_04_evidence_must_be_verifiable(conn: Any) -> None:
    from app.core import db
    from app.evaluation import rubric

    tid = str(uuid.uuid4())
    await db.execute(
        conn,
        "INSERT INTO tool_invocations(id, tool_id, action, agent_key, task_id, idempotency_key, input_digest, status) "
        "VALUES (gen_random_uuid(), 'site', 'faq', 'seo_agent', :t, :k, 'x', 'succeeded')",
        {"t": tid, "k": f"ev-{tid}"},
    )
    good, half, bad = await rubric.verified_sources(
        conn, tid, ["tool:site.faq", "tool:gsc.read", "https://ví-dụ.vn/bai", "theo kinh nghiệm"]
    )
    assert (good, half, len(bad)) == (1, 1, 2)  # gsc.read chưa chạy thật: không tính
    brief = {"topic": "x", "outline": ["a", "b", "c"], "evidence": ["tool:site.faq", "Search volume 2.400 lượt tìm/tháng"]}
    d = await rubric.deterministic(conn, _t(id=tid, task_type="seo_brief", output_data=brief), [])
    by = {i["key"]: i["ok"] for i in d.items}
    assert by["evidence"] and not by["no_search_numbers"]  # bịa số lượt tìm khi chưa đọc GSC bị trừ điểm


# ------------------------------------------------------------------ UT-EVAL-05: KPI có số mẫu + khoảng tin cậy; API
async def test_ut_eval_05_kpi_has_samples_and_ci(api: AsyncClient, owner: OwnerSession, office: FakeModel) -> None:
    from app.core import db
    from app.evaluation import service

    assert service.wilson(0, 0) is None
    lo, hi = service.wilson(8, 10)  # type: ignore[misc]
    assert lo < 0.8 < hi
    async with db.engine().begin() as c:
        for i, s in enumerate([0.9, 0.7, 0.8]):
            t = await make_task(title=f"FAQ {i}", assigned_agent="content_agent")
            await db.execute(
                c,
                "INSERT INTO experience_records(id, agent_key, task_id, task_type, outcome, inputs_digest, status, score, human_verdict) "
                "VALUES (gen_random_uuid(), 'content_agent', :t, 'faq', 'completed', 'x', 'scored', :s, :h)",
                {"t": t["id"], "s": s, "h": "approved" if i else "rejected"},
            )
    r = await api.get("/api/v1/agents/content_agent/evaluation")
    assert r.status_code == 200
    k = r.json()
    assert k["samples"] == 3 and k["mean"] == 0.8 and k["ci95"][0] < 0.8 < k["ci95"][1] and not k["enough"]
    assert k["human"] == {"samples": 3, "verbatim": 2, "rate": 0.667, "ci95": service.wilson(2, 3)} | {"ci95": k["human"]["ci95"]}
    assert len(k["recent"]) == 3
    assert (await api.get("/api/v1/agents/khong_co/evaluation")).status_code == 404


# ------------------------------------------------------------------ giọng văn thương hiệu: Claude soạn, Owner duyệt một lần, rồi mới áp dụng
async def test_brand_voice_proposed_approved_then_applied(api: AsyncClient, owner: OwnerSession, office: FakeModel) -> None:
    from app.core import db
    from app.knowledge import brand

    async with db.engine().begin() as c:
        p = await brand.propose(c, "system:startup")
    assert p["status"] == "pending"
    ap = (await api.get("/api/v1/approvals", params={"status": "pending"})).json()
    item = next(a for a in (ap["items"] if isinstance(ap, dict) else ap) if a["subject_type"] == "brand_voice")
    assert "Giọng văn Xưởng Trà Mộc" in item["payload"]["document"] and "thần thánh" in item["payload"]["document"]

    office.script = lambda a, phase, title, prompt: done({"post": "Trà gừng mật ong ấm bụng."}) if phase == "plan" else None
    await make_task(title="Viết bài Facebook trà gừng", assigned_agent="social_agent")
    await drain()
    assert "Giọng văn thương hiệu" not in office.calls[-1]["system"]  # chưa duyệt: chưa áp dụng

    r = await api.post(f"/api/v1/approvals/{item['id']}/decide", headers=owner.h, json={"approve": True})
    if r.status_code == 401 or (r.status_code == 403 and "xác thực" in r.text):
        await owner.reauth()
        r = await api.post(f"/api/v1/approvals/{item['id']}/decide", headers=owner.h, json={"approve": True})
    assert r.status_code == 200, r.text
    mem = await rows("SELECT owner_scope, type, title, metadata FROM agent_memories WHERE metadata->>'category' = 'brand'")
    assert mem and mem[0]["owner_scope"] == "company" and "Owner đã duyệt" in mem[0]["title"]
    async with db.engine().begin() as c:
        assert (await brand.propose(c, "system:startup"))["status"] == "approved"  # không hỏi lại bản đã duyệt
    office.calls.clear()
    await make_task(title="Viết bài Facebook trà gừng lần 2", assigned_agent="social_agent")
    await make_task(title="Báo cáo chi phí", assigned_agent="data_analyst")
    await drain()
    sys_by = {x["agent"]: x["system"] for x in office.calls}
    assert "Giọng văn thương hiệu (Owner đã duyệt, bản 1.0.0)" in sys_by["social_agent"] and "thần thánh" in sys_by["social_agent"]
    assert "Giọng văn thương hiệu" not in sys_by["data_analyst"]  # phòng không viết ra ngoài


# ------------------------------------------------------------------ lưới an toàn: duyệt ở tiến trình không gắn hook vẫn đánh thức việc
async def test_reconcile_wakes_task_whose_approval_was_decided(office: FakeModel) -> None:
    from app.core import db
    from app.tasks import reconcile

    office.script = lambda *a: done({"answer": "Được."})
    t = await make_task(title="Soạn câu trả lời", assigned_agent="content_agent", requires_approval=True)
    await drain()
    assert (await task(str(t["id"])))["status"] == "WAITING_APPROVAL"
    async with db.engine().begin() as c:  # như nút Telegram ở tiến trình chưa nạp hook: chỉ đổi trạng thái yêu cầu duyệt
        await db.execute(c, "UPDATE approvals SET status = 'approved', decided_by = 'telegram:777', decided_at = now()")
    rep = await reconcile.run()
    assert str(t["id"]) in rep.woken
    await drain()
    assert (await task(str(t["id"])))["status"] == "COMPLETED"
