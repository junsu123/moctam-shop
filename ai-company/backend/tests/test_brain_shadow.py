"""Sprint 5c: đề xuất cải thiện bộ não + chạy bóng (BRAIN_SPEC §9 "Thăng hạng an toàn").

Chạy bóng = chạy lại BƯỚC VIẾT KẾT QUẢ của việc thật với bộ não mới, trên đúng đầu vào và bằng chứng của lần chạy thật,
chỉ đem chấm: không gọi công cụ, không giao, không đổi task. Owner quyết thăng hạng.
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient

from tests.conftest import BRAINS, OwnerSession, needs_db, sync_brains
from tests.officekit import FakeModel, composed, done, drain, make_task, rows

pytestmark = needs_db
NOTE = "Câu trả lời FAQ luôn từ 2 câu trở lên, nêu cách dùng cụ thể"
SHORT = {"title": "Trà gừng uống lúc nào?", "body": "Trà gừng hợp uống vào buổi sáng, khi trời lạnh hoặc sau bữa ăn nhẹ trong ngày."}
LONG = {
    "title": "Trà gừng uống lúc nào?",
    "body": "Nên uống trà gừng vào buổi sáng hoặc đầu giờ chiều. Hãm 1 túi với 200 ml nước sôi trong 5 phút.",
}


def test_compare_and_sign_flip() -> None:
    from app.learning import proposals as pr

    def run(real: float, shadow: float, gate: bool = False) -> dict[str, Any]:
        return {"status": "done", "real_score": {"auto": real, "gate_failed": False}, "shadow_score": {"auto": shadow, "gate_failed": gate},
                "cost_usd": 0.001}  # fmt: skip

    better = pr.compare([run(0.6, 0.8) for _ in range(5)])
    assert (better["wins"], better["losses"], better["p_sign_flip"], better["verdict"]) == (5, 0, 0.0625, "better")
    assert pr.compare([run(0.6, 0.8) for _ in range(4)])["verdict"] == "unclear"  # 4 cặp: p = 0,125, chưa chắc
    assert pr.compare([run(0.8, 0.8), run(0.7, 0.9, gate=True)])["verdict"] == "worse"  # trượt cổng nhiều hơn: nên từ chối
    assert pr.compare([])["verdict"] == "no_data"
    assert pr.sign_flip_p([0.1, -0.1]) == 1.0 and pr.sign_flip_p([0, 0]) is None


def test_note_from_lesson_is_correlational() -> None:
    from app.learning import evidence
    from app.learning import proposals as pr

    les = {"feature": "product", "value": "co", "label": "việc có gắn sản phẩm", "task_type": "blog", "diff": 0.21, "n_a": 15, "n_b": 15,
           "mean_a": 0.82, "mean_b": 0.61}  # fmt: skip
    note = pr.note_for(les)
    assert note == "Với việc «blog»: ưu tiên việc có gắn sản phẩm (bài học L2, 30 mẫu: điểm 0,82 so với 0,61; tương quan, đang kiểm chứng)."
    assert evidence.causal_phrases(note) == []
    assert pr.note_for({**les, "diff": -0.2}).startswith("Với việc «blog»: hạn chế")
    assert pr.note_for({**les, "feature": "daypart"}) is None  # giờ đăng do lịch xuất bản quyết, không phải agent


async def test_stored_brain_hashes_unchanged_by_new_field(synced: object) -> None:
    """Thêm trường `working_notes` (mặc định rỗng) không làm đổi hash bộ não đã lưu → không báo "bị sửa lén"."""
    from app.brain.loader import from_stored

    for b in await rows("SELECT agent_key, bundle, bundle_hash FROM agent_brains"):
        assert "working_notes" not in b["bundle"]["identity"]["role"]
        assert from_stored(b["agent_key"], b["bundle"]).bundle_hash == b["bundle_hash"]


async def _shadow_flow(office: FakeModel, n_tasks: int) -> dict[str, Any]:
    """Owner đề xuất ghi chú → 5 việc FAQ thật (bản đang chạy viết chung chung) → chạy bóng (bản mới nêu cách dùng cụ thể).
    Cả hai đều qua cổng tất định; giám khảo khác họ chấm bản có cách dùng cụ thể cao hơn."""
    from app.core import db
    from app.learning import proposals as pr

    def script(agent: str, phase: str, title: str, prompt: str) -> dict[str, Any] | None:
        system = office.calls[-1]["system"]
        if phase == "judge":
            return {"score": 0.8 if "Hãm 1 túi" in prompt else 0.5, "reasons": ["giám khảo giả"]}
        if phase == "compose" and NOTE in system:  # bộ não bóng: có ghi chú làm việc trong system prompt
            return composed(LONG)
        return done(SHORT) if phase == "plan" else composed(SHORT)

    office.script = script
    async with db.engine().begin() as c:
        pid = await pr.create(c, "content_agent", [NOTE], proposed_by="user:owner", target=n_tasks)
    for i in range(n_tasks):
        await make_task(title=f"FAQ trà gừng {i}", assigned_agent="content_agent", task_type="faq",
                        success_criteria=[{"type": "required_fields", "fields": ["title", "body"]}])  # fmt: skip
    await drain()
    assert len(await rows("SELECT 1 FROM tasks WHERE status = 'COMPLETED'")) == n_tasks
    return {"pid": pid}


async def test_proposal_shadow_runs_without_side_effects_then_owner_promotes(office: FakeModel) -> None:
    from app.brain import registry
    from app.core import db
    from app.domain import approvals
    from app.learning import proposals as pr

    flow = await _shadow_flow(office, 5)
    p = (await rows("SELECT * FROM improvement_proposals"))[0]
    b = (await rows("SELECT * FROM agent_brains WHERE id = :i", {"i": p["brain_id"]}))[0]
    base = (await rows("SELECT * FROM agent_brains WHERE id = :i", {"i": p["base_brain_id"]}))[0]
    assert b["state"] == "shadow" and b["bundle"]["identity"]["role"]["working_notes"] == [NOTE]
    assert (b["brain_version"], b["prompt_version"]) == ("1.0.1", "1.0.1") and b["core_rules_hash"] == base["core_rules_hash"]
    ver = await rows("SELECT event, component, to_version FROM agent_versions WHERE brain_id = :i", {"i": p["brain_id"]})
    assert ver == [{"event": "proposed", "component": "working_notes", "to_version": "1.0.1"}]
    # bản bóng chưa bao giờ chạy việc thật: các việc thật vẫn ghim bộ não đang chạy
    assert {str(r["brain_id"]) for r in await rows("SELECT brain_id FROM tasks")} == {str(base["id"])}
    with pytest.raises(Exception, match="PROPOSAL_OPEN|đang có một đề xuất"):
        async with db.engine().begin() as c:
            await pr.create(c, "content_agent", ["Một ghi chú khác cho cùng agent"], proposed_by="user:owner")

    snap = {
        "tools": await rows("SELECT count(*) n FROM tool_invocations"), "pub": await rows("SELECT count(*) n FROM publish_queue"),
        "msg": await rows("SELECT count(*) n FROM agent_messages"),
        "tasks": await rows("SELECT id, status, output_data, spent_usd, updated_at FROM tasks ORDER BY id"),
        "mem": await rows("SELECT count(*) n FROM agent_memories"),
    }  # fmt: skip
    async with db.engine().begin() as c:
        assert (await pr.enqueue(c))["queued"] == 5
    out = await pr.run_pending(10)
    assert out == {"done": 5, "failed": 0, "ready": 1}
    assert snap == {
        "tools": await rows("SELECT count(*) n FROM tool_invocations"),
        "pub": await rows("SELECT count(*) n FROM publish_queue"),
        "msg": await rows("SELECT count(*) n FROM agent_messages"),
        "tasks": await rows("SELECT id, status, output_data, spent_usd, updated_at FROM tasks ORDER BY id"),
        "mem": await rows("SELECT count(*) n FROM agent_memories"),
    }  # fmt: skip — không công cụ, không bài, không tin nhắn, task và trí nhớ không đổi
    usage = await rows("SELECT purpose, agent_key FROM model_usage WHERE purpose = 'shadow:compose'")
    assert len(usage) == 5 and {u["agent_key"] for u in usage} == {"content_agent"}  # chi phí chạy bóng vẫn vào sổ chi phí
    shadow_calls = [c for c in office.calls if NOTE in c["system"]]
    assert len(shadow_calls) == 5 and all("Cách làm đã kiểm chứng" in c["system"] for c in shadow_calls)
    assert all("Tiêu đề: FAQ trà gừng" in c["prompt"] for c in shadow_calls)  # đúng đầu vào của việc thật

    p = (await rows("SELECT * FROM improvement_proposals WHERE id = :i", {"i": flow["pid"]}))[0]
    res = p["shadow_results"]
    assert p["status"] == "ready" and res["n"] == 5 and res["wins"] == 5 and res["verdict"] == "better" and res["judge_used"]
    assert res["mean_shadow"] > res["mean_real"] and res["gate_failed_shadow"] == 0
    runs = await rows("SELECT real_score, shadow_score, shadow_output FROM brain_shadow_runs")
    assert all(r["shadow_output"] == LONG and r["real_score"]["judge"] == 0.5 and r["shadow_score"]["judge"] == 0.8 for r in runs)
    assert all(r["real_score"]["deterministic"] == r["shadow_score"]["deterministic"] == 1.0 for r in runs)
    appr = (await rows("SELECT * FROM approvals WHERE id = :i", {"i": p["approval_id"]}))[0]
    assert appr["status"] == "pending" and appr["action"] == "promote_brain" and appr["payload"]["shadow"]["verdict"] == "better"
    assert "đã chạy bóng 5 việc" in appr["title"]

    async with db.engine().begin() as c:  # Owner thăng hạng
        await approvals.decide(c, str(appr["id"]), True, "user:owner")
        active = await registry.resolve(c, "content_agent")
    assert active.brain_id == str(p["brain_id"]) and active.loaded.bundle.identity.role.working_notes == [NOTE]
    assert (await rows("SELECT status, decided_by FROM improvement_proposals"))[0] == {"status": "approved", "decided_by": "user:owner"}
    await make_task(title="FAQ sau thăng hạng", assigned_agent="content_agent", task_type="faq")
    await drain()
    assert NOTE in office.calls[-1]["system"] or any(NOTE in c["system"] and "FAQ sau thăng hạng" in c["prompt"] for c in office.calls)

    # đồng bộ lại tệp YAML (cũ hơn bản AI đề xuất đã duyệt): báo "behind", không phải lỗi; các agent khác không đổi
    items = {i.agent_key: i for i in await sync_brains(BRAINS)}
    assert items["content_agent"].status == "behind" and "1.0.1" in items["content_agent"].detail
    assert {i.status for k, i in items.items() if k != "content_agent"} == {"unchanged"}
    async with db.engine().begin() as c:  # quay lại bản trước vẫn là một thao tác
        await registry.rollback(c, "content_agent", str(base["id"]), "user:owner")
        assert (await registry.resolve(c, "content_agent")).brain_id == str(base["id"])


async def test_yaml_sync_keeps_promoted_working_notes(office: FakeModel, tmp_path: Any) -> None:
    """Sau khi đề xuất được thăng hạng, lập trình viên tăng brain_version trong tệp YAML (không có working_notes):
    bản nháp mới vẫn giữ ghi chú đã duyệt (không lặng lẽ mất bài học)."""
    import shutil

    import yaml

    from app.core import db
    from app.domain import approvals
    from app.learning import proposals as pr

    async with db.engine().begin() as c:
        await pr.create(c, "seo_agent", [NOTE], proposed_by="user:owner", target=1)
        p = (await db.all_(c, "SELECT * FROM improvement_proposals"))[0]
        await db.execute(c, "UPDATE improvement_proposals SET status = 'ready' WHERE id = :i", {"i": p["id"]})
        appr = await approvals.create(c, subject_type="brain", subject_id=str(p["brain_id"]), action="promote_brain", risk="high",
                                      requested_by="user:owner", title="t", payload={})  # fmt: skip
        await approvals.decide(c, str(appr["id"]), True, "user:owner")
    root = tmp_path / "brains"
    shutil.copytree(BRAINS, root)
    f = root / "seo_agent" / "brain.yaml"
    d = yaml.safe_load(f.read_text(encoding="utf-8"))
    d["versions"]["brain_version"] = "1.1.0"
    f.write_text(yaml.safe_dump(d, allow_unicode=True), encoding="utf-8")
    items = {i.agent_key: i for i in await sync_brains(root)}
    assert items["seo_agent"].status == "proposed"
    draft = (await rows("SELECT bundle FROM agent_brains WHERE agent_key = 'seo_agent' AND state = 'draft'"))[0]
    assert draft["bundle"]["identity"]["role"]["working_notes"] == [NOTE]


async def test_ai_proposal_from_l2_lesson_and_cancel_when_base_changes(office: FakeModel) -> None:
    from app.core import db
    from app.learning import proposals as pr

    async with db.engine().begin() as c:
        for feature, value, label in (("daypart", "toi", "bài đăng sau 17:00"), ("product", "co", "việc có gắn sản phẩm")):
            await db.execute(
                c,
                "INSERT INTO experience_lessons (id, agent_key, task_type, feature, value, label, level, n_a, n_b, mean_a, mean_b, diff, "
                "p_perm, k_tests, method_version) VALUES (gen_random_uuid(), 'content_agent', 'blog', :f, :v, :l, 'L2', 15, 15, 0.82, 0.61, "
                "0.21, 0.001, 8, '1.0.0')",
                {"f": feature, "v": value, "l": label},
            )
        assert await pr.from_lessons(c) == {"lessons": 1, "proposed": 1, "skipped_open": 0}  # giờ đăng: không phải việc agent chọn
        assert (await pr.from_lessons(c))["proposed"] == 0  # đã có đề xuất mở / đã thử
    p = (await rows("SELECT * FROM improvement_proposals"))[0]
    assert p["proposed_by"] == "learning_engine" and p["proposal"].startswith("Với việc «blog»: ưu tiên việc có gắn sản phẩm")
    assert p["evidence"][0]["n"] == 30
    # bộ não đang chạy đổi trong lúc chạy bóng → so sánh không còn công bằng → hủy, bản bóng bị loại
    async with db.engine().begin() as c:
        await db.execute(c, "UPDATE improvement_proposals SET base_brain_id = brain_id WHERE id = :i", {"i": p["id"]})
        assert (await pr.enqueue(c))["cancelled"] == 1
    st = await rows("SELECT p.status, p.status_reason, b.state FROM improvement_proposals p JOIN agent_brains b ON b.id = p.brain_id")
    assert st == [{"status": "cancelled", "status_reason": "bộ não đang chạy đã đổi trong lúc chạy bóng", "state": "rejected"}]


async def test_yaml_draft_into_shadow_attaches_results_to_existing_approval(office: FakeModel) -> None:
    from app.brain import registry
    from app.core import db

    async with db.engine().begin() as c:
        active = await db.one(c, "SELECT bundle FROM agent_brains WHERE agent_key = 'content_agent' AND state = 'active'")
        data = dict(active["bundle"])
        data["versions"] = {**data["versions"], "brain_version": "1.0.5"}
        data["identity"] = {**data["identity"], "personality": {**data["identity"]["personality"], "verbosity": 0.31}}
        from app.brain.loader import from_stored

        item = await registry.sync_agent(c, from_stored("content_agent", data), "user:dev")
        assert item.status == "proposed"
        await registry.set_shadow(c, str(item.brain_id), "user:owner")
    p = (await rows("SELECT * FROM improvement_proposals"))[0]
    appr = await rows("SELECT id FROM approvals WHERE subject_id = :b AND status = 'pending'", {"b": str(item.brain_id)})
    assert p["component"] == "bundle" and str(p["approval_id"]) == str(appr[0]["id"]) and p["status"] == "shadow"


async def test_proposal_api(api: AsyncClient, owner: OwnerSession, office: FakeModel) -> None:
    r = await api.post("/api/v1/learning/proposals", headers=owner.h, json={"agent_key": "seo_agent", "note": NOTE, "shadow_target": 3})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    again = await api.post("/api/v1/learning/proposals", headers=owner.h, json={"agent_key": "seo_agent", "note": "Ghi chú khác hẳn"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "PROPOSAL_OPEN"
    lst = (await api.get("/api/v1/learning/proposals")).json()
    assert lst[0]["id"] == pid and lst[0]["status"] == "shadow" and lst[0]["to_version"] == "1.0.1" and lst[0]["runs_done"] == 0
    assert lst[0]["agent_name"] and lst[0]["shadow_target"] == 3
    assert (await api.get(f"/api/v1/learning/proposals/{pid}/runs")).json() == []
    assert (await api.post("/api/v1/learning/proposals", json={"agent_key": "seo_agent", "note": NOTE})).status_code in (401, 403)
    c = await api.post(f"/api/v1/learning/proposals/{pid}/cancel", headers=owner.h, json={"reason": "đổi ý"})
    assert c.status_code == 200
    assert (await api.get("/api/v1/learning/proposals")).json()[0]["status"] == "cancelled"
    assert (await api.post(f"/api/v1/learning/proposals/{pid}/cancel", headers=owner.h, json={})).status_code == 409
    same = await api.post("/api/v1/learning/proposals", headers=owner.h, json={"agent_key": "seo_agent", "note": NOTE})
    assert same.status_code == 409 and same.json()["error"]["code"] == "BRAIN_EXISTS"  # bản giống hệt đã bị loại: không tạo lại
