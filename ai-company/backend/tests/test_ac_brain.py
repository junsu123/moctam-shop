"""AC-BRAIN-01 (BRAIN_SPEC §11, TEST_PLAN §5) bản model giả, cho SEO và Nội dung: agent HỌC từ góp ý của Owner qua khởi động lại.

1. Phiên 1: Owner TỪ CHỐI kèm góp ý cụ thể + kiểm tra tất định → episodic "Bài học" có kiểm tra + experience_record.
2. Khởi động lại toàn hệ thống (đồ thị, pool kết nối, bộ nhớ đệm).
3. Phiên 2, việc tương tự: (a) truy hồi trả đúng memory_id của phiên 1; (b) ngữ cảnh gửi model có ghi chú đó;
   (c) đầu ra qua kiểm tra tất định của góp ý (tự kiểm tra bắt lỗi trước khi nộp).
4. Evaluation Service (độc lập, không phải agent tự chấm) cho phiên 2 điểm cao hơn phiên 1.
5. Agent khác KHÔNG truy hồi được kinh nghiệm này (trí nhớ riêng).
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient

from tests.conftest import OwnerSession, needs_db
from tests.officekit import FakeModel, done, drain, rows, task

pytestmark = needs_db

CASES = {
    "content_agent": {
        "task_type": "faq",
        "titles": ("Viết FAQ: trà gừng mật ong pha với sữa được không", "Viết FAQ: trà gừng mật ong pha với chanh được không"),
        "note": "Meta description phải có tên sản phẩm Trà gừng mật ong",
        "check": {"type": "contains", "field": "meta_description", "text": "Trà gừng mật ong"},
        "bad": {
            "title": "Trà gừng pha với sữa được không?",
            "body": "Được. Bạn hãm trà như bình thường rồi thêm sữa ấm, khuấy đều. Vị gừng ấm hòa với vị sữa béo nhẹ, hợp buổi tối se lạnh.",
            "meta_description": "Cách pha trà gừng với sữa tại nhà, đơn giản và nhanh.",
        },
        "fix": {"meta_description": "Trà gừng mật ong pha với sữa được không? Cách pha đơn giản tại nhà, đúng vị."},
    },
    "seo_agent": {
        "task_type": "seo_brief",
        "titles": ("Lập dàn ý SEO bài cách pha trà gừng mật ong", "Lập dàn ý SEO bài cách bảo quản trà gừng mật ong"),
        "note": "Dàn ý phải có mục Bảo quản sau khi mở hộp",
        "check": {"type": "contains", "field": "outline", "text": "Bảo quản"},
        "bad": {
            "topic": "Trà gừng mật ong",
            "target_keyword": "trà gừng mật ong",
            "outline": ["Cách pha", "Mẹo uống", "Câu hỏi thường gặp"],
            "evidence": ["tool:site.catalog"],
        },
        "fix": {"outline": ["Cách pha", "Mẹo uống", "Bảo quản sau khi mở hộp", "Câu hỏi thường gặp"]},
    },
}


@pytest.mark.parametrize("agent", list(CASES))
async def test_ac_brain_01(api: AsyncClient, owner: OwnerSession, office: FakeModel, agent: str) -> None:
    from app.core import db
    from app.evaluation import service as evaluation
    from app.memory import retrieval
    from app.tasks import checks, engine, graph

    c = CASES[agent]
    note: str = c["note"]  # type: ignore[assignment]

    def script(a: str, phase: str, title: str, prompt: str) -> dict[str, Any] | None:
        if phase != "plan" or a != agent:
            return None
        out = dict(c["bad"])  # type: ignore[call-overload]
        if "Tự kiểm tra:" in prompt:
            out.update(c["fix"])  # type: ignore[call-overload]  # sửa đúng theo kiểm tra của góp ý cũ
        return done(out, confidence=0.9)

    office.script = script

    async def give(title: str) -> str:
        r = await api.post(
            "/api/v1/tasks", headers=owner.h, json={"agent": agent, "title": title, "requires_review": True, "budget_usd": 0.3}
        )
        assert r.status_code == 201, r.text
        tid = r.json()["id"]
        async with db.engine().begin() as conn:  # loại việc của bài kiểm tra (API chỉ có generic/faq/blog/goal)
            await db.execute(conn, "UPDATE tasks SET task_type = :tt WHERE id = CAST(:i AS uuid)", {"tt": c["task_type"], "i": tid})
        return str(tid)

    # 1. Phiên 1: Owner từ chối kèm góp ý + kiểm tra tất định
    t1 = await give(c["titles"][0])  # type: ignore[index]
    await drain()
    assert (await task(t1))["status"] == "WAITING_REVIEW"
    r = await api.post(f"/api/v1/tasks/{t1}/review", headers=owner.h, json={"verdict": "reject", "notes": note, "checks": [c["check"]]})
    assert r.status_code == 200, r.text
    await drain()
    assert (await task(t1))["status"] == "CANCELLED"
    lesson = await rows(
        "SELECT m.id, m.title, m.content, m.metadata FROM agent_memories m JOIN episodic_memories e ON e.memory_id = m.id "
        "WHERE e.task_id = :t",
        {"t": t1},
    )
    assert len(lesson) == 1 and lesson[0]["title"].startswith("Bài học:") and note in lesson[0]["content"]
    assert lesson[0]["metadata"]["checks"][0]["text"] == c["check"]["text"]  # type: ignore[index]
    mem_id = str(lesson[0]["id"])
    assert await rows("SELECT 1 FROM experience_records WHERE task_id = :t", {"t": t1})

    # 2. Khởi động lại toàn hệ thống: không còn gì trong bộ nhớ của tiến trình
    await graph.close()
    engine.reset_kick()
    await db.dispose()

    # 3. Phiên 2: việc tương tự
    office.calls.clear()
    t2 = await give(c["titles"][1])  # type: ignore[index]
    await drain()
    t = await task(t2)
    assert t["status"] == "WAITING_REVIEW", t["error"]
    recalled = await rows("SELECT memory_id FROM memory_access_log WHERE task_id = :t", {"t": t2})
    assert mem_id in {str(x["memory_id"]) for x in recalled}  # (a)
    plans = [x for x in office.calls if x["agent"] == agent and x["phase"] == "plan"]
    assert f"[mem:{mem_id}]" in plans[0]["prompt"] and note in plans[0]["prompt"]  # (b)
    events = [x["event"] for x in await rows("SELECT event FROM task_logs WHERE task_id = :t ORDER BY id", {"t": t2})]
    assert "verify_failed" in events and "verify_ok" in events  # kiểm tra của góp ý cũ bắt lỗi, agent sửa trước khi nộp
    assert checks.check(t["output_data"], [c["check"]]) == ([], [])  # (c)
    r = await api.post(f"/api/v1/tasks/{t2}/review", headers=owner.h, json={"verdict": "approve"})
    assert r.status_code == 200
    await drain()
    assert (await task(t2))["status"] == "COMPLETED"

    # 4. Evaluation độc lập: phiên 2 cao hơn phiên 1
    assert await evaluation.run_pending() == 2
    sc = {str(x["task_id"]): x for x in await rows("SELECT task_id, score, human_verdict FROM experience_records")}
    assert sc[t1]["human_verdict"] == "rejected" and sc[t2]["human_verdict"] == "approved"
    assert float(sc[t2]["score"]) > float(sc[t1]["score"])
    ev = await rows(
        "SELECT evaluator FROM evaluation_results e JOIN experience_records x ON x.id = e.experience_id WHERE x.task_id = :t", {"t": t2}
    )
    assert {x["evaluator"] for x in ev} >= {"deterministic", "human"}
    judges = [x for x in office.calls if x["phase"] == "judge"]
    assert judges and all(x["agent"] == "?" for x in judges)  # giám khảo không phải agent làm việc

    # 5. Agent khác không truy hồi được
    async with db.engine().begin() as conn:
        other = await retrieval.retrieve(conn, "social_agent", f"{c['titles'][0]} {note}", purpose="test")  # type: ignore[index]
    assert mem_id not in {i.memory_id for i in other.items}
