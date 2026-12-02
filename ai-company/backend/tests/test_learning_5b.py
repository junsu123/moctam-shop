"""Learning Engine 5b: LT-06 trên CSDL (bài học vào trí nhớ riêng, có phiên bản, nghỉ hưu khi hết bằng chứng), phản hồi
nhân viên website → điểm + ghi chú hướng dẫn, độ tin cậy Beta, mẫu sửa lặp lại → quy tắc phong cách, gom trí nhớ cũ,
Learning Scheduler + API."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient

from tests.conftest import OwnerSession, needs_db
from tests.officekit import FakeModel, rows
from tests.sitekit import FakeSite

pytestmark = needs_db
NOW = datetime.now(UTC)


async def _task(c: Any, *, agent: str = "content_agent", tt: str = "blog", title: str = "Viết bài blog") -> str:
    from app.core import db
    from app.core.ids import uuid7

    tid = str(uuid7())
    await db.execute(
        c,
        "INSERT INTO tasks (id, root_id, title, task_type, created_by, assigned_agent) VALUES (:i, :i, :t, :tt, 'user:owner', :a)",
        {"i": tid, "t": title, "tt": tt, "a": agent},
    )
    return tid


async def _publish(c: Any, tid: str, *, agent: str = "content_agent", product: int | None = None, title: str = "Bài", words: int = 400,
                   slot_h: int = 9, status: str = "published") -> str:  # fmt: skip
    from app.core import db
    from app.core.ids import uuid7

    pid = str(uuid7())
    await db.execute(
        c,
        "INSERT INTO publish_queue (id, task_id, agent_key, kind, title, body, product_id, status, slot_at, invocation_key) "
        "VALUES (:i, :t, :a, 'blog', :ti, :b, :p, :s, :sl, :k)",
        {"i": pid, "t": tid, "a": agent, "ti": title, "b": " ".join(["chữ"] * words), "p": product, "s": status,
         "sl": NOW.replace(hour=slot_h - 7 if slot_h >= 7 else slot_h) - timedelta(days=2), "k": f"k-{pid}"},
    )  # fmt: skip
    return pid


async def _exp(c: Any, tid: str, score: float | None, *, agent: str = "content_agent", tt: str = "blog", days_ago: int = 5,
               verdict: str | None = None, status: str = "scored", outcome: str = "completed") -> str:  # fmt: skip
    from app.core import db
    from app.core.ids import uuid7

    eid = str(uuid7())
    await db.execute(
        c,
        "INSERT INTO experience_records (id, agent_key, task_id, task_type, outcome, inputs_digest, score, human_verdict, status, created_at) "
        "VALUES (:i, :a, :t, :tt, :o, 'x', :s, :v, :st, :at)",
        {"i": eid, "a": agent, "t": tid, "tt": tt, "o": outcome, "s": score, "v": verdict, "st": status, "at": NOW - timedelta(days=days_ago)},
    )  # fmt: skip
    return eid


async def _lessons_dataset(effect: float, n: int = 30, seed: int = 3) -> None:
    from app.core import db

    r = random.Random(seed)
    async with db.engine().begin() as c:
        for i in range(n):
            tid = await _task(c, title=f"Bài blog {i}")
            prod = 1 if i % 2 == 0 else None
            await _publish(c, tid, product=prod, words=r.choice([200, 500, 900]), slot_h=r.choice([9, 14, 19]))
            score = r.betavariate(5, 3) + (effect if prod else 0)
            await _exp(c, tid, round(min(score, 1.0), 3), days_ago=r.randint(1, 60))


async def _evaluate(agent: str = "content_agent") -> dict[str, int]:
    from app.core import db
    from app.learning import experience

    async with db.engine().begin() as c:
        return await experience.evaluate_agent(c, agent)


# ------------------------------------------------------------------ LT-06 trên dữ liệu: L2 "tương quan" vào trí nhớ RIÊNG
async def test_lt06_lesson_written_to_private_memory_versioned_and_retired(office: FakeModel) -> None:
    from app.core import db
    from app.memory import store

    await _lessons_dataset(effect=0.35)
    out = await _evaluate()
    assert out["L2"] >= 1 and out["written"] >= 1 and out["blocked_causal"] == 0
    les = await rows("SELECT * FROM experience_lessons WHERE level = 'L2'")
    assert [(x["feature"], x["value"]) for x in les] == [("product", "co")]
    lesson = les[0]
    assert lesson["n_a"] + lesson["n_b"] == 30 and float(lesson["ci_low"]) > 0 and lesson["memory_id"] and lesson["review_at"]
    m = (await rows(
        "SELECT m.*, s.evidence_level, s.topic AS s_topic, s.evidence FROM agent_memories m JOIN semantic_memories s ON s.memory_id = m.id "
        "WHERE m.id = :i", {"i": lesson["memory_id"]},
    ))[0]  # fmt: skip
    assert m["owner_scope"] == "agent:content_agent" and m["evidence_level"] == "L2" and m["s_topic"] == "lesson:blog:product=co"
    assert m["content"].startswith("Tương quan (L2, 30 mẫu, xem lại trước") and "chưa phải nhân quả" in m["content"]
    assert m["metadata"]["category"] == "lesson" and m["valid_to"] is not None and m["created_by_principal"] == "learning_engine"
    assert sum(1 for e in m["evidence"] if str(e.get("source", "")).startswith("experience:")) == 30
    ch = await rows("SELECT scope, action, approved_by FROM knowledge_changes WHERE topic = 'lesson:blog:product=co'")
    assert ch == [{"scope": "agent:content_agent", "action": "add", "approved_by": "auto:experience@1.0.0"}]

    # chỉ agent đó (và cấp trên trực tiếp) đọc được; agent khác phòng thì không
    async with db.engine().begin() as c:
        async with store.acting_as(c, "aico_agent", "agent:data_analyst", await store.scopes_for(c, "agent:data_analyst")) as ac:
            assert await db.scalar(ac, "SELECT count(*) FROM agent_memories WHERE id = :i", {"i": lesson["memory_id"]}) == 0
        async with store.acting_as(c, "aico_agent", "agent:content_agent", await store.scopes_for(c, "agent:content_agent")) as ac:
            assert await db.scalar(ac, "SELECT count(*) FROM agent_memories WHERE id = :i", {"i": lesson["memory_id"]}) == 1

    # chạy lại không có dữ liệu mới: không ghi phiên bản mới
    n_changes = len(await rows("SELECT 1 FROM knowledge_changes"))
    assert (await _evaluate())["written"] == 0 and len(await rows("SELECT 1 FROM knowledge_changes")) == n_changes

    # hiệu ứng biến mất (điểm thành nhiễu) → bài học nghỉ hưu, không còn hiệu lực
    r = random.Random(9)
    async with db.engine().begin() as c:
        for e in await db.all_(c, "SELECT id FROM experience_records"):
            await db.execute(
                c, "UPDATE experience_records SET score = :s WHERE id = :i", {"s": round(r.betavariate(5, 3), 3), "i": e["id"]}
            )
    assert (await _evaluate())["retired"] >= 1
    st = await rows("SELECT verification_status FROM agent_memories WHERE id = :i", {"i": lesson["memory_id"]})
    assert st == [{"verification_status": "retired"}]
    assert (await rows("SELECT level, memory_id FROM experience_lessons WHERE feature = 'product'"))[0]["level"] != "L2"
    assert (await rows("SELECT action FROM knowledge_changes WHERE topic = 'lesson:blog:product=co' ORDER BY version DESC LIMIT 1")) == [
        {"action": "retire"}
    ]


async def test_lt06_two_samples_no_lesson(office: FakeModel) -> None:
    from app.core import db

    async with db.engine().begin() as c:
        for s, prod in ((1.0, 1), (0.0, None)):
            tid = await _task(c)
            await _publish(c, tid, product=prod)
            await _exp(c, tid, s)
    assert (await _evaluate())["tested"] == 0
    assert await rows("SELECT 1 FROM experience_lessons") == [] and await rows("SELECT 1 FROM knowledge_changes") == []


# ------------------------------------------------------------------ phản hồi nhân viên website → điểm + ghi chú + độ tin cậy
async def test_website_feedback_import_scores_guidance_and_reliability(site: FakeSite) -> None:
    from app.core import db
    from app.evaluation import service as evaluation
    from app.learning import feedback

    async with db.engine().begin() as c:
        t_rej = await _task(c, title="Blog trà gừng")
        p_rej = await _publish(c, t_rej, status="blocked")
        await _exp(c, t_rej, 0.8)
        t_edit = await _task(c, title="Blog trà sen")
        await _exp(c, t_edit, 0.8)
        await db.execute(
            c,
            "INSERT INTO tool_invocations (id, tool_id, action, agent_key, task_id, idempotency_key, input_digest, status) "
            "VALUES (gen_random_uuid(), 'site', 'draft', 'content_agent', :t, :k, 'x', 'succeeded')",
            {"t": t_edit, "k": "inv-" + "z" * 120},
        )
        t_auto = await _task(c, title="Blog tự đăng")
        p_auto = await _publish(c, t_auto)
        await _exp(c, t_auto, 0.9)
    site.feedback = [
        {"client_ref": f"co:draft:{p_rej}", "kind": "blog", "status": "rejected", "note": "Bỏ câu mở đầu quảng cáo", "reviewed_at": "2026-12-01 03:00:00"},
        {"client_ref": ("co:draft:inv-" + "z" * 120)[:80], "kind": "blog", "status": "edited", "note": "Rút gọn mở bài", "reviewed_at": "2026-12-01 04:00:00"},
        {"client_ref": f"co:{p_auto}", "kind": "blog", "status": "approved", "note": None, "reviewed_at": None},  # AI tự đăng: không phải duyệt
        {"client_ref": "faq:q:3f2a", "kind": "faq", "status": "rejected", "note": "của văn phòng AI cũ"},
        {"client_ref": "co:draft:khong-co-that", "kind": "faq", "status": "pending"},
    ]  # fmt: skip
    async with db.engine().begin() as c:
        out = await feedback.import_website(c)
    assert out == {"seen": 4, "new": 4, "changed": 0, "applied": 2, "unmatched": 1}
    wf = {r["client_ref"][:12]: r for r in await rows("SELECT * FROM website_feedback")}
    assert {r["status"] for r in wf.values()} == {"rejected", "edited", "other", "pending"}
    assert str(wf[f"co:draft:{p_rej}"[:12]]["task_id"]) == t_rej
    assert {str(r["task_id"]) for r in await rows("SELECT task_id FROM experience_records WHERE status = 'pending'")} == {t_rej, t_edit}
    notes = await rows("SELECT content FROM agent_memories WHERE owner_scope = 'agent:content_agent' AND metadata ? 'website_feedback'")
    assert sorted(n["content"].split("người duyệt: ")[1] for n in notes) == ["Bỏ câu mở đầu quảng cáo", "Rút gọn mở bài"]
    async with db.engine().begin() as c:  # chạy lại: không áp dụng lần hai
        assert (await feedback.import_website(c))["applied"] == 0
        h_rej = await evaluation.human(c, {"id": t_rej})
        h_edit = await evaluation.human(c, {"id": t_edit})
        h_auto = await evaluation.human(c, {"id": t_auto})
    assert h_rej[:2] == (0.0, "web_rejected") and h_edit[:2] == (0.6, "web_edited") and h_auto[:2] == (None, None)

    # nhân viên gỡ bài AI tự đăng → không đạt
    site.feedback[2]["status"] = "retracted"
    async with db.engine().begin() as c:
        assert (await feedback.import_website(c))["changed"] == 1
        assert (await evaluation.human(c, {"id": t_auto}))[:2] == (0.0, "web_retracted")

    # độ tin cậy Beta theo (agent, loại việc), chỉ từ phản hồi người
    async with db.engine().begin() as c:
        for v in ("approved", "approved", "approved", "web_edited", "web_rejected"):
            await _exp(c, await _task(c, tt="faq"), 0.5, tt="faq", verdict=v)
        rel = {x["task_type"]: x for x in await evaluation.reliability(c, "content_agent")}
    assert rel["faq"]["n"] == 5 and rel["faq"]["success"] == 3.6 and rel["faq"]["failure"] == 1.4
    assert rel["faq"]["mean"] == round(4.6 / 7, 3) and rel["faq"]["lo"] < rel["faq"]["mean"] < rel["faq"]["hi"]


async def test_feedback_not_configured(office: FakeModel) -> None:
    from app.core import db
    from app.learning import feedback

    async with db.engine().begin() as c:
        assert await feedback.import_website(c) == {"not_configured": 1}


# ------------------------------------------------------------------ mẫu sửa lặp lại → ứng viên quy tắc phong cách (chờ Owner)
async def test_repeated_corrections_become_style_rule_candidate(site: FakeSite) -> None:
    from app.core import db
    from app.learning import service, style

    async with db.engine().begin() as c:
        similar = [
            "Bỏ câu mở đầu quảng cáo",
            "Bỏ câu mở đầu kiểu quảng cáo đi",
            "Mở đầu đừng quảng cáo, bỏ câu đó",
            "Bỏ câu mở đầu quảng cáo nhé",
        ]
        for i, note in enumerate(similar[:3]):
            tid = await _task(c, title=f"Blog {i}")
            await db.execute(
                c,
                "INSERT INTO website_feedback (client_ref, kind, task_id, agent_key, status, note) VALUES (:r, 'blog', :t, 'content_agent', 'edited', :n)",
                {"r": f"co:draft:x{i}", "t": tid, "n": note},
            )
        tid = await _task(c, agent="seo_agent", tt="seo_outline", title="Dàn ý")  # cùng ý, qua review của Owner
        await db.execute(
            c,
            "INSERT INTO task_reviews (id, task_id, round, reviewer, verdict, notes) VALUES (gen_random_uuid(), :t, 1, 'user:owner', 'request_changes', :n)",
            {"t": tid, "n": similar[3]},
        )
        for i, note in enumerate(["Sai giá hộp 20 túi", "Sai giá hộp 20 túi rồi"]):  # chỉ 2 lần: chưa thành quy tắc
            t2 = await _task(c, title=f"FAQ {i}")
            await db.execute(
                c,
                "INSERT INTO website_feedback (client_ref, kind, task_id, agent_key, status, note) VALUES (:r, 'faq', :t, 'content_agent', 'rejected', :n)",
                {"r": f"co:draft:y{i}", "t": t2, "n": note},
            )
        out = await style.propose_rules(c)
    assert out == {"notes": 6, "groups": 1, "proposed": 1, "already": 0}
    assert await service.run_pending(10) == {"review": 1}  # quy trình: không bao giờ tự duyệt
    k = (await rows("SELECT * FROM knowledge_candidates"))[0]
    assert k["kind"] == "procedural" and k["target_scope"] == "dept:marketing" and k["topic"].startswith("style:")
    assert (
        k["title"] == "Quy tắc phong cách: Bỏ câu mở đầu quảng cáo"
        and "4 lần cho 4 việc" in k["claim"]
        and "3 lần trên website" in k["claim"]
    )
    assert k["gates"]["source"]["ok"] and k["gates"]["accuracy"]["ok"] and k["risk"] == "high"
    async with db.engine().begin() as c:
        assert (await style.propose_rules(c))["already"] == 1


# ------------------------------------------------------------------ gom trí nhớ cũ: giữ nguyên góp ý + kiểm tra tất định
async def test_consolidation_keeps_guidance_and_checks(office: FakeModel) -> None:
    from app.core import db
    from app.learning import consolidate
    from app.memory import retrieval, store

    check = {"kind": "contains", "value": "Trà gừng mật ong", "label": "meta có tên sản phẩm"}
    ids = []
    async with db.engine().begin() as c:
        for i in range(4):
            ids.append(await store.remember_episode(
                c, "content_agent", title=f"Trải nghiệm: blog {i}", content=f"Việc blog số {i}. Kết quả: xong.", task_type="blog",
                outcome="success", metadata={"guidance": False},
            ))  # fmt: skip
        ids.append(await store.remember_episode(
            c, "content_agent", title="Bài học: meta description", content="Góp ý: meta description phải có tên sản phẩm Trà gừng mật ong",
            task_type="blog", outcome="failure", metadata={"guidance": True, "checks": [check]},
        ))  # fmt: skip
        recent = await store.remember_episode(c, "content_agent", title="Trải nghiệm mới", content="Blog tuần này", task_type="blog")
        old = (NOW - timedelta(days=120)).replace(day=10)
        await db.execute(c, "UPDATE agent_memories SET created_at = :t WHERE id = ANY(CAST(:i AS uuid[]))", {"t": old, "i": ids})
        out = await consolidate.consolidate_agent(c, "content_agent")
    assert out == {"old": 5, "summaries": 1, "consolidated": 5}
    st = {str(r["id"]): r["verification_status"] for r in await rows("SELECT id, verification_status FROM agent_memories")}
    assert all(st[i] == "retired" for i in ids) and st[recent] == "active"
    s = (await rows("SELECT * FROM agent_memories WHERE metadata ? 'consolidated'"))[0]
    assert s["owner_scope"] == "agent:content_agent" and s["type"] == "episodic" and s["verification_status"] == "active"
    assert "Tóm tắt 5 trải nghiệm «blog»" in s["content"] and "4 xong, 1 không đạt" in s["content"]
    assert "meta description phải có tên sản phẩm Trà gừng mật ong" in s["content"]  # góp ý giữ nguyên văn
    assert s["metadata"]["checks"] == [check] and s["metadata"]["guidance"] is True
    async with db.engine().begin() as c:
        assert (await consolidate.consolidate_agent(c, "content_agent"))["summaries"] == 0  # bản tóm tắt không bị gom lại
        got = await retrieval.retrieve(c, "content_agent", "meta description tên sản phẩm trà gừng", purpose="task")
    got_ids = [i.memory_id for i in got.items]
    assert str(s["id"]) in got_ids and not set(ids) & set(got_ids)


# ------------------------------------------------------------------ Learning Scheduler + API
async def test_scheduler_due_triggers(office: FakeModel) -> None:
    from zoneinfo import ZoneInfo

    from app.core import db
    from app.learning import scheduler

    tz = ZoneInfo("Asia/Ho_Chi_Minh")
    before = datetime.now(tz).replace(hour=21, minute=0).astimezone(UTC)
    after = datetime.now(tz).replace(hour=21, minute=45).astimezone(UTC)
    async with db.engine().begin() as c:
        assert await scheduler.due(c, before) == []
        assert [d[:2] for d in await scheduler.due(c, after)] == [(None, "schedule")]
        await scheduler.start(c, agent_key=None, trigger="schedule", goal="đêm nay", actor="system:scheduler")
        await db.execute(c, "UPDATE learning_sessions SET started_at = :t, status = 'completed'", {"t": after})
        assert await scheduler.due(c, after + timedelta(minutes=5)) == []
        for _ in range(2):
            await _exp(
                c,
                await _task(c, agent="seo_agent", tt="seo_outline"),
                0.0,
                agent="seo_agent",
                tt="seo_outline",
                verdict="rejected",
                days_ago=0,
            )
        assert [d[:2] for d in await scheduler.due(c, after + timedelta(minutes=5))] == [("seo_agent", "failure")]
        await scheduler.start(c, agent_key="seo_agent", trigger="failure", goal="xem lại", actor="system:scheduler")
        assert await scheduler.due(c, after + timedelta(minutes=6)) == []  # đã có phiên trong 6 giờ


async def test_learning_session_api(api: AsyncClient, owner: OwnerSession, site: FakeSite) -> None:
    await _lessons_dataset(effect=0.35)
    r = await api.post("/api/v1/learning/sessions", headers=owner.h, json={})
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["status"] == "completed"
    sm = s["summary"]
    assert sm["feedback"]["seen"] == 0 and sm["style"]["proposed"] == 0 and "knowledge" in sm
    assert sm["agents"]["content_agent"]["lessons"]["L2"] >= 1 and sm["totals"]["L2"] >= 1 and len(sm["agents"]) == 15
    one = await api.post("/api/v1/learning/sessions", headers=owner.h, json={"agent_key": "content_agent", "goal": "Xem bài blog"})
    assert one.status_code == 201 and list(one.json()["summary"]["agents"]) == ["content_agent"]
    lst = (await api.get("/api/v1/learning/sessions")).json()
    assert [x["trigger"] for x in lst] == ["owner", "owner"] and lst[0]["goal"] == "Xem bài blog"
    les = (await api.get("/api/v1/learning/lessons", params={"level": "L2"})).json()
    assert les[0]["agent_name"] and les[0]["level"] == "L2" and les[0]["feature"] == "product"
    from app.core import db

    async with db.engine().begin() as c:  # đang có phiên chạy cho phạm vi này → 409
        await db.execute(
            c,
            "INSERT INTO learning_sessions (id, agent_key, goal, trigger, created_by) VALUES (gen_random_uuid(), 'content_agent', 'x', 'owner', 't')",
        )
    busy = await api.post("/api/v1/learning/sessions", headers=owner.h, json={"agent_key": "content_agent"})
    assert busy.status_code == 409 and busy.json()["error"]["code"] == "LEARNING_SESSION_RUNNING"
    assert (await api.post("/api/v1/learning/sessions", json={})).status_code in (401, 403)
    imp = await api.post("/api/v1/learning/feedback/import", headers=owner.h)
    assert imp.status_code == 200 and imp.json()["seen"] == 0
    ev = (await api.get("/api/v1/agents/content_agent/evaluation")).json()
    assert "reliability" in ev
