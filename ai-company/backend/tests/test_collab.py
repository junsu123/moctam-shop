"""IT-A2A-03: giải quyết bất đồng (SRS §6.3, AGENT_DESIGN §6). Giám đốc Marketing hỏi ý kiến SEO và Nội dung cùng một câu hỏi.

- Bằng chứng chênh rõ → Evaluation chọn (không ai phải quyết).
- Không rõ → Giám đốc quyết trong kết quả của mình (thiếu quyết định thì tự kiểm tra bắt, soạn lại).
- Giám đốc thấy vượt tầm → AI CEO quyết; CEO thấy vượt thẩm quyền → Owner duyệt.
- Mọi bên có quyết định + lý do trong trí nhớ trải nghiệm riêng.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.conftest import needs_db
from tests.officekit import FakeModel, composed, done, drain, make_task, rows, steps, task
from tests.sitekit import FakeSite

pytestmark = needs_db

Q = "Câu khách hỏi về trà gừng pha sữa: nên viết FAQ hay blog"


def _md_plan() -> dict[str, Any]:
    return steps(
        *[
            (
                "task",
                "delegate",
                {"agent": a, "title": f"Ý kiến của {a}: FAQ hay blog", "consult": Q, "budget_usd": 0.1, "deadline_hours": 24},
            )
            for a in ("seo_agent", "content_agent")
        ],
        summary="Hỏi ý kiến SEO và Nội dung",
    )


def _proposal(option: str, evidence: list[str]) -> dict[str, Any]:
    return composed(
        {"option": option, "rationale": f"Chọn {option} vì phù hợp ý định tìm kiếm và độ dài câu trả lời khách cần.", "evidence": evidence}
    )


async def _md() -> dict[str, Any]:
    return await make_task(
        title="Chọn dạng bài cho câu hỏi trà gừng pha sữa", assigned_agent="marketing_director", budget_usd=1.0, autonomy_max=3
    )


async def _session() -> dict[str, Any]:
    return (await rows("SELECT * FROM collaboration_sessions"))[0]


async def _memories(title_like: str) -> set[str]:
    return {r["owner_scope"] for r in await rows("SELECT owner_scope FROM agent_memories WHERE title LIKE :t", {"t": title_like})}


async def test_it_a2a_03_evaluation_picks_option_with_verifiable_evidence(office: FakeModel, site: FakeSite) -> None:
    site.unanswered = [{"question": "Trà gừng mật ong pha với sữa tươi được không?", "n": 4}]

    def script(agent: str, phase: str, title: str, prompt: str) -> dict[str, Any] | None:
        if agent == "marketing_director":
            return _md_plan() if phase == "plan" else composed({"summary": "Viết blog theo phương án đã chọn."})
        if agent == "seo_agent":  # đọc dữ liệu thật trước khi đưa ý kiến: bằng chứng kiểm chứng được
            return steps(("site", "faq", {"q": "sữa"})) if phase == "plan" else _proposal("blog", ["tool:site.faq"])
        if agent == "content_agent":
            return done(_proposal("faq", ["theo cảm nhận"])["output"])
        return None

    office.script = script
    md = await _md()
    await drain(120)
    assert (await task(str(md["id"])))["status"] == "COMPLETED"
    s = await _session()
    assert s["status"] == "decided" and s["decided_by"] == "evaluation"
    assert s["decision"]["chosen_agent"] == "seo_agent" and s["decision"]["option"] == "blog"
    scores = {o["agent"]: o["score"] for o in s["evidence"]["options"]}
    assert scores["seo_agent"] - scores["content_agent"] >= 0.2
    kids = await rows("SELECT task_type, requires_review FROM tasks WHERE parent_id = :p", {"p": md["id"]})
    assert kids == [{"task_type": "proposal", "requires_review": False}] * 2  # ý kiến không qua review
    compose = next(c for c in office.calls if c["agent"] == "marketing_director" and c["phase"] == "compose")
    assert "Bất đồng đã có quyết định" in compose["prompt"] and "chọn seo_agent (evaluation)" in compose["prompt"]
    assert await _memories("Quyết định bất đồng:%") == {"agent:seo_agent", "agent:content_agent", "agent:marketing_director"}


async def test_it_a2a_03_director_decides_when_unclear(office: FakeModel) -> None:
    state = {"compose": 0}

    def script(agent: str, phase: str, title: str, prompt: str) -> dict[str, Any] | None:
        if agent == "marketing_director":
            if phase == "plan":
                return _md_plan()
            state["compose"] += 1
            if state["compose"] == 1:  # lần đầu quên quyết: tự kiểm tra bắt
                return composed({"summary": "Chưa quyết."})
            assert "Bất đồng cần bạn quyết" in prompt and "chưa quyết bất đồng" in prompt
            return composed(
                {
                    "summary": "Viết FAQ.",
                    "decisions": [{"topic": Q, "chosen_agent": "content_agent", "reason": "Câu trả lời ngắn, hợp FAQ."}],
                }
            )
        if agent in ("seo_agent", "content_agent"):
            return done(_proposal("blog" if agent == "seo_agent" else "faq", ["theo kinh nghiệm"])["output"])
        return None

    office.script = script
    md = await _md()
    await drain(120)
    t = await task(str(md["id"]))
    assert t["status"] == "COMPLETED", t["error"]
    s = await _session()
    assert s["decided_by"] == "agent:marketing_director" and s["decision"]["chosen_agent"] == "content_agent"
    events = [x["event"] for x in await rows("SELECT event FROM task_logs WHERE task_id = :t ORDER BY id", {"t": md["id"]})]
    assert "verify_failed" in events and "decided" in events
    assert [c["phase"] for c in office.calls if c["agent"] == "marketing_director"] == ["plan", "compose", "compose"]  # không giao lại
    mem = await rows("SELECT content FROM agent_memories WHERE owner_scope = 'agent:seo_agent' AND title LIKE 'Quyết định bất đồng:%'")
    assert "chọn phương án của content_agent" in mem[0]["content"] and "Câu trả lời ngắn" in mem[0]["content"]


@pytest.mark.parametrize("to_owner", [False, True])
async def test_it_a2a_03_escalates_to_ceo_then_owner(office: FakeModel, to_owner: bool) -> None:
    from app.core import db
    from app.domain import approvals

    def script(agent: str, phase: str, title: str, prompt: str) -> dict[str, Any] | None:
        if agent == "marketing_director":
            if phase == "plan":
                return _md_plan()
            if "Bất đồng cần bạn quyết" in prompt:
                return composed(
                    {
                        "summary": "Xin CEO quyết.",
                        "decisions": [{"topic": Q, "reason": "Ảnh hưởng lịch nội dung cả quý.", "escalate": True}],
                    }
                )
            return composed({"summary": "Làm theo quyết định của cấp trên."})
        if agent in ("seo_agent", "content_agent"):
            return done(_proposal("blog" if agent == "seo_agent" else "faq", ["theo kinh nghiệm"])["output"])
        if agent == "ai_ceo":
            assert "Cách quyết" in prompt and "seo_agent" in prompt
            return done({"chosen_agent": "seo_agent", "reason": "Blog kéo khách tìm kiếm lâu dài.", "escalate": to_owner})
        return None

    office.script = script
    md = await _md()
    await drain(150)
    ceo = (await rows("SELECT * FROM tasks WHERE task_type = 'decision'"))[0]
    assert ceo["assigned_agent"] == "ai_ceo" and ceo["parent_id"] == md["id"]
    if to_owner:
        assert ceo["status"] == "WAITING_APPROVAL"
        ap = (await rows("SELECT id, title, summary FROM approvals WHERE status = 'pending'"))[0]
        async with db.engine().begin() as c:
            await approvals.decide(c, str(ap["id"]), True, "user:owner")
        await drain(80)
    assert (await task(str(md["id"])))["status"] == "COMPLETED"
    s = await _session()
    assert s["decision"]["chosen_agent"] == "seo_agent"
    assert s["decided_by"] == ("user:owner" if to_owner else "agent:ai_ceo")
    assert "agent:ai_ceo" in await _memories("Quyết định bất đồng:%") or to_owner
    mds = [c for c in office.calls if c["agent"] == "marketing_director" and c["phase"] == "compose"]
    assert "Bất đồng đã có quyết định" in mds[-1]["prompt"]  # soạn lại với quyết định của cấp trên
