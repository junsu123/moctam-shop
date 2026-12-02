"""Sprint 4c-1: chuỗi điều phối Owner → AI CEO → Giám đốc Marketing → SEO rồi Nội dung, trên dữ liệu thật của website.

- IT-ORCH-02 (bản 4c-1, TEST_PLAN §3): chạy hết chuỗi với model giả theo kịch bản, website giả HOẶC website THẬT (PHP + MariaDB,
  khi có AICO_TEST_WEBSITE_URL; CI luôn dựng). Kịch bản của model đọc dữ liệu từ chính prompt (catalog, câu hỏi khách, dàn ý của
  SEO), nên test chứng minh dữ liệu thật đi hết chuỗi: website → SEO → Nội dung → bài đăng → website.
- Giao việc nối tiếp (`after`), việc trước bị hủy, luật đăng bài trong chuỗi, chống trùng bài, câu hỏi khách được che SĐT.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from httpx import AsyncClient

from tests.conftest import OwnerSession, needs_db
from tests.officekit import FakeModel, composed, done, drain, make_task, rows, steps, task
from tests.sitekit import FakeSite

pytestmark = needs_db

ROOT = "Tháng 12: thêm khách tìm thấy sản phẩm qua Google"
MD_T = "Kế hoạch nội dung SEO tháng 12"
SEO_T = "Chọn chủ đề và lập dàn ý từ dữ liệu website"
CON_T = "Viết blog theo dàn ý SEO"
REAL = bool(os.environ.get("AICO_TEST_WEBSITE_URL"))


# ------------------------------------------------------------------ đọc dữ liệu agent "thấy" trong prompt
def _data(prompt: str, marker: str) -> Any:
    m = re.search(re.escape(marker) + r"[^\n]*?<du_lieu>(.*?)</du_lieu>", prompt, re.S)
    assert m, f"prompt thiếu dữ liệu sau: {marker}"
    return json.loads(m.group(1))


def _words(text: str) -> str:
    from app.memory.textnorm import fold

    return " " + " ".join(re.findall(r"[a-z0-9]+", fold(text))) + " "


def _pick(cat: dict[str, Any], faq: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Chủ đề = câu khách hỏi mà chưa có câu trả lời, khớp từ khóa của một sản phẩm CHƯA có blog (như SEO làm tay)."""
    has_blog = {b.get("product_id") for b in cat["published_blogs"]}
    for u in faq["unanswered"]:
        q = _words(u["question"])
        for p in cat["products"]:
            kws = [k.strip() for k in str(p.get("keywords") or "").split(",") if k.strip()]
            if p["id"] not in has_blog and any(_words(k) in q for k in kws):
                return u, p
    raise AssertionError("không có câu hỏi nào khớp sản phẩm")


def _blog(p: dict[str, Any], *, brand: bool) -> dict[str, Any]:
    name = p["name"]
    body = (
        f"<p>Nhiều khách nhắn hỏi trợ lý của xưởng cách dùng {name} sao cho đúng vị. Bài này gom lại những điều cần biết, "
        "dựa trên nhãn sản phẩm đã được xưởng duyệt, để anh chị pha ly đầu tiên đã ngon.</p>"
        f"<h2>Cách dùng theo nhãn</h2><p>{p.get('usage_guide') or ''}</p>"
        "<h2>Mẹo nhỏ cho ly ngon hơn</h2><p>Dùng nước vừa sôi rồi để lắng chừng nửa phút. Tráng cốc bằng nước nóng trước khi pha để "
        "nhiệt không bị hụt. Rót chậm, chia làm nhiều lần, chờ từng lần thấm đều rồi mới rót tiếp. Uống trong khoảng mười lăm phút "
        "đầu để giữ hương thơm trọn vẹn nhất.</p>"
        "<h2>Bảo quản sau khi mở hộp</h2><p>Đóng kín hộp ngay sau khi lấy, để nơi khô ráo, tránh nắng trực tiếp và tránh để gần bếp. "
        "Không để chung với đồ có mùi mạnh vì sản phẩm dễ hút mùi. Dùng thìa hoặc tay khô khi lấy để không bị ẩm.</p>"
        "<p>Nếu còn thắc mắc, anh chị cứ nhắn cho trợ lý trên website, xưởng luôn cập nhật thêm câu trả lời mỗi tuần.</p>"
    )
    if brand:
        body += "<p>Cảm ơn anh chị đã tin dùng sản phẩm của Xưởng Trà Mộc.</p>"
    return {
        "title": f"Cách dùng {name} cho đúng vị",
        "body": body,
        "meta_description": f"Hướng dẫn dùng {name} theo đúng nhãn của xưởng, kèm mẹo pha và bảo quản để giữ trọn hương vị.",
        "keywords": p.get("keywords"),
        "product_id": p["id"],
    }


def chain_script(agent: str, phase: str, title: str, prompt: str) -> dict[str, Any] | None:
    if phase == "gate":
        return {"risk": "low", "reason": "bài hướng dẫn cách dùng, không nói công dụng"}
    if title.startswith("Review: "):
        rnd = int(re.search(r'"round": (\d+)', prompt).group(1))  # type: ignore[union-attr]
        if title == f"Review: {CON_T}" and rnd == 1:
            return done(
                {
                    "verdict": "request_changes",
                    "notes": "Kết bài nhắc tên Xưởng Trà Mộc để khách nhớ thương hiệu.",
                    "checks": [{"type": "contains", "field": "body", "text": "Xưởng Trà Mộc"}],
                }
            )
        return done({"verdict": "approve", "notes": "Đạt tiêu chí, đúng dữ liệu website."})
    if agent == "ai_ceo":
        if phase == "plan":
            return steps(
                (
                    "task",
                    "delegate",
                    {
                        "agent": "marketing_director",
                        "title": MD_T,
                        "task_type": "content_plan",
                        "success_criteria": [{"type": "required_fields", "fields": ["summary"]}],
                        "budget_usd": 1.0,
                        "deadline_hours": 72,
                        "input": {"goal": ROOT},
                    },
                ),
                summary="Giao phòng Marketing làm nội dung SEO",
            )
        md = _data(prompt, f'Việc giao cho marketing_director "{MD_T}"')
        return composed({"summary": "Phòng Marketing báo: " + md["output"]["summary"]}, confidence=0.9)
    if agent == "marketing_director":
        if phase == "plan":
            return steps(
                (
                    "task",
                    "delegate",
                    {
                        "agent": "seo_agent",
                        "title": SEO_T,
                        "task_type": "seo_brief",
                        "success_criteria": [
                            {"type": "required_fields", "fields": ["topic", "product_id", "target_keyword", "outline", "evidence"]},
                            {"type": "max_len", "field": "topic", "n": 120},
                        ],
                        "budget_usd": 0.3,
                        "deadline_hours": 24,
                    },
                ),
                (
                    "task",
                    "delegate",
                    {
                        "agent": "content_agent",
                        "title": CON_T,
                        "task_type": "blog",
                        "after": [1],
                        "input": {"publish": True},
                        "success_criteria": [
                            {"type": "required_fields", "fields": ["title", "body", "meta_description", "product_id"]},
                            {"type": "max_len", "field": "title", "n": 60},
                            {"type": "max_len", "field": "meta_description", "n": 155},
                            {"type": "not_contains", "text": "chữa"},
                        ],
                        "budget_usd": 0.4,
                        "deadline_hours": 48,
                    },
                ),
                summary="SEO chọn chủ đề từ dữ liệu website, Nội dung viết sau khi có dàn ý",
            )
        seo = _data(prompt, f'Việc giao cho seo_agent "{SEO_T}"')
        con = _data(prompt, f'Việc giao cho content_agent "{CON_T}"')
        pub = con.get("bài") or {}
        return composed(
            {
                "summary": f'SEO chọn "{seo["output"]["topic"]}" từ câu khách hỏi; Nội dung viết "{con["output"]["title"]}", '
                f"bài {pub.get('status')} lúc {pub.get('slot_at')}."
            }
        )
    if agent == "seo_agent":
        if phase == "plan":
            return steps(("site", "catalog", {}), ("site", "faq", {}), summary="Đọc danh mục và câu hỏi khách")
        cat = _data(prompt, "site.catalog → succeeded")
        faq = _data(prompt, "site.faq → succeeded")
        u, p = _pick(cat, faq)
        return composed(
            {
                "topic": f"Cách dùng {p['name']}",
                "kind": "blog",
                "product_id": p["id"],
                "product_name": p["name"],
                "target_keyword": str(p.get("keywords") or p["name"]).split(",")[0].strip(),
                "search_intent": "hướng dẫn cách dùng",
                "outline": ["Cách dùng theo nhãn", "Mẹo nhỏ cho ly ngon hơn", "Bảo quản sau khi mở hộp"],
                "evidence": [f"Khách hỏi trợ lý website {u['asked']} lần: {u['question']}", "tool:site.catalog", "tool:site.faq"],
                "data_gaps": ["GSC chưa kết nối: chưa có số liệu lượt tìm kiếm, không nêu số"],
            }
        )
    if agent == "content_agent":
        brief = _data(prompt, f'seo_agent "{SEO_T}"')  # đầu vào từ việc làm trước
        if phase == "plan":
            return steps(("site", "catalog", {"product_id": brief["product_id"]}), summary="Đọc nhãn đầy đủ của sản phẩm")
        cat = _data(prompt, "site.catalog → succeeded")
        return composed(_blog(cat["products"][0], brand="Góp ý của marketing_director" in prompt))
    return None


# ------------------------------------------------------------------ website: thật (PHP + MariaDB) hoặc giả
@pytest.fixture(params=["fake", "real"])
async def chain_site(request: pytest.FixtureRequest, site: FakeSite) -> AsyncIterator[FakeSite | None]:
    from app.core import db
    from app.domain import store
    from app.integrations import website

    if request.param == "fake":
        fake = site
        fake.unanswered = [{"question": "Trà gừng mật ong pha với sữa tươi được không?", "n": 3}]
        fake.blogs = [{"title": "Bí quyết pha trà sen", "product_id": 2}]
        yield fake
        return
    if not REAL:
        pytest.skip("chưa có website thật (AICO_TEST_WEBSITE_URL + AICO_TEST_WEBSITE_*_KEY)")
    base = os.environ["AICO_TEST_WEBSITE_URL"]
    async with db.engine().begin() as c:
        await store.put_setting(c, "website", store.Website(base_url=base), "test")
        await store.put_secret(c, website.KEYS["read"], os.environ["AICO_TEST_WEBSITE_READ_KEY"], "test")
        await store.put_secret(c, website.KEYS["publish"], os.environ["AICO_TEST_WEBSITE_PUBLISH_KEY"], "test")
    website.transport = None  # gọi website THẬT qua mạng (fixture `site` dọn lại sau test)
    async with httpx.AsyncClient() as h:  # một khách thật hỏi trợ lý website câu nó chưa trả lời được → nhu cầu thật cho SEO
        r = await h.post(base + "/api/chat", json={"message": "Pha drip bag bằng máy pha có được không"})
        assert r.json()["source"] == "fallback", r.text
    website.clear_cache()
    yield None
    website.clear_cache()


# ------------------------------------------------------------------ IT-ORCH-02 (4c-1)
async def test_it_orch_02_owner_goal_to_published_post(
    api: AsyncClient, owner: OwnerSession, office: FakeModel, chain_site: FakeSite | None
) -> None:
    from app.content import gate as cg
    from app.content import publishing
    from app.core import db
    from app.integrations import website

    office.script = chain_script
    bad = await api.post("/api/v1/tasks", headers=owner.h, json={"agent": "seo_agent", "title": ROOT, "task_type": "goal"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "TASK_GOAL_AGENT"  # mục tiêu chỉ cho CEO/giám đốc
    r = await api.post(
        "/api/v1/tasks",
        headers=owner.h,
        json={"agent": "ai_ceo", "title": ROOT, "task_type": "goal", "budget_usd": 2.0, "success_criteria": ["báo cáo trung thực"]},
    )
    assert r.status_code == 201, r.text
    root_id = r.json()["id"]
    await drain(250)

    tree = {
        x["assigned_agent"]: x
        for x in await rows(
            "SELECT * FROM tasks WHERE root_id = CAST(:r AS uuid) AND task_type <> 'review' ORDER BY created_at", {"r": root_id}
        )
    }
    assert set(tree) == {"ai_ceo", "marketing_director", "seo_agent", "content_agent"}
    for a, t in tree.items():
        assert t["status"] == "COMPLETED", (a, t["error_code"], t["error"])
    ceo, md, seo, con = (tree[k] for k in ("ai_ceo", "marketing_director", "seo_agent", "content_agent"))
    assert ceo["input_data"] == {"goal": True, "allow_publish": True} and ceo["autonomy_max"] == 3
    assert md["parent_id"] == ceo["id"] and seo["parent_id"] == md["id"] and con["parent_id"] == md["id"]
    assert (md["depth"], seo["depth"], con["depth"]) == (1, 2, 2)
    # Nối tiếp: Nội dung chỉ bắt đầu sau khi SEO xong, review bài là Giám đốc Marketing (Q-A1)
    deps = await rows("SELECT depends_on FROM task_dependencies WHERE task_id = :t", {"t": con["id"]})
    assert [d["depends_on"] for d in deps] == [seo["id"]]
    assert con["started_at"] >= seo["finished_at"]
    assert con["reviewer"] == "agent:marketing_director" and seo["reviewer"] == "agent:marketing_director"
    assert md["reviewer"] == "agent:ai_ceo"

    # SEO dùng dữ liệu THẬT của website: danh mục + câu khách hỏi mà chưa có câu trả lời
    inv = await rows("SELECT tool_id, action, status FROM tool_invocations WHERE task_id = :t ORDER BY at", {"t": str(seo["id"])})
    assert [(i["tool_id"], i["action"], i["status"]) for i in inv] == [("site", "catalog", "succeeded"), ("site", "faq", "succeeded")]
    async with db.engine().connect() as c:
        cat = await website.catalog(c, fresh=True)
    prod = next(p for p in cat["products"] if p["id"] == seo["output_data"]["product_id"])
    assert seo["output_data"]["product_name"] == prod["name"]
    asked = "drip bag" if chain_site is None else "sữa tươi"
    assert asked in " ".join(seo["output_data"]["evidence"])
    seo_compose = next(x for x in office.calls if x["agent"] == "seo_agent" and x["phase"] == "compose")
    assert asked in seo_compose["prompt"] and prod["name"] in seo_compose["prompt"]

    # Nội dung nhận dàn ý của SEO làm đầu vào, đọc nhãn đầy đủ, sửa theo góp ý của Giám đốc rồi mới được duyệt
    con_plan = next(x for x in office.calls if x["agent"] == "content_agent" and x["phase"] == "plan")
    assert "Kết quả của việc làm trước" in con_plan["prompt"] and "có dữ liệu bên ngoài chưa xác minh" in con_plan["prompt"]
    out = con["output_data"]
    assert prod["usage_guide"] in out["body"] and "Xưởng Trà Mộc" in out["body"] and out["product_id"] == prod["id"]
    rv = await rows("SELECT round, reviewer, verdict FROM task_reviews WHERE task_id = :t ORDER BY round", {"t": con["id"]})
    assert [(x["reviewer"], x["verdict"]) for x in rv] == [
        ("agent:marketing_director", "request_changes"),
        ("agent:marketing_director", "approve"),
    ]
    lesson = await rows("SELECT title, metadata FROM agent_memories WHERE owner_scope = 'agent:content_agent' AND title LIKE 'Bài học:%'")
    assert lesson and lesson[0]["metadata"]["checks"] == [{"type": "contains", "field": "body", "text": "Xưởng Trà Mộc"}]

    # Bài vào lịch đăng; Giám đốc và CEO báo cáo đúng tình trạng thật của bài
    q = await rows("SELECT * FROM publish_queue")
    assert len(q) == 1 and q[0]["status"] == "scheduled" and q[0]["kind"] == "blog" and q[0]["task_id"] == con["id"]
    assert q[0]["source_refs"] == [{"product_id": prod["id"], "info_version": prod["info_version"]}]
    assert "bài đã xếp lịch đăng lúc" in md["output_data"]["summary"] and out["title"] in md["output_data"]["summary"]
    assert ceo["output_data"]["summary"].startswith("Phòng Marketing báo:")
    report = await rows("SELECT text FROM notifications WHERE kind = 'report' AND text LIKE '%báo cáo mục tiêu%'")
    assert len(report) == 1 and out["title"] in report[0]["text"]
    for a in tree:  # mỗi agent có trải nghiệm trong trí nhớ RIÊNG
        assert await rows("SELECT 1 FROM agent_memories WHERE owner_scope = :s AND type = 'episodic'", {"s": f"agent:{a}"})

    # Đến giờ: đăng lên website (lớp 5 ở website), rồi Owner gỡ → bài học cho agent viết
    res = await publishing.release_due(q[0]["slot_at"] + timedelta(minutes=1))
    assert res["published"] == 1, res
    q = await rows("SELECT * FROM publish_queue")
    assert q[0]["status"] == "published" and q[0]["url"]
    if chain_site is None:
        async with httpx.AsyncClient() as h:  # trang bài viết THẬT trên website
            page = await h.get(q[0]["url"])
        assert page.status_code == 200 and prod["usage_guide"] in page.text
    else:
        assert [p["title"] for p in chain_site.published.values()] == [out["title"]]
    async with db.engine().connect() as c:
        cat2 = await website.catalog(c, fresh=True)
    assert out["title"] in [b["title"] for b in cat2["published_blogs"]]
    # Content Gate đối chiếu giá với dữ liệu website: đúng giá → cần Owner duyệt; sai giá → chặn
    price = int(prod["skus"][0]["list_price"])
    body = f"<p>{prod['name']} hộp {prod['skus'][0]['variant_label']} chỉ {price:,}đ. ".replace(",", ".") + "x" * 900 + "</p>"
    async with db.engine().connect() as c:
        ok = await cg.evaluate(c, kind="blog", title="Mua gì cho ngày lạnh", body=body, product_ids=[prod["id"]], use_classifier=False)
        wrong = await cg.evaluate(
            c, kind="blog", title="Mua gì cho ngày lạnh", body=body.replace(f"{price:,}".replace(",", "."), f"{price + 1000:,}".replace(",", ".")),
            product_ids=[prod["id"]], use_classifier=False,
        )  # fmt: skip
        again = await cg.evaluate(c, kind="blog", title=out["title"].upper(), body=out["body"], use_classifier=False)
    assert ok.ok and "giá" in ok.topics
    assert not wrong.ok and any("giá không khớp" in b for b in wrong.blocked)
    assert not again.ok and any("trùng bài đã có" in b for b in again.blocked)  # viết lại đúng bài đã đăng → chặn
    async with db.engine().begin() as c:
        await publishing.unpublish(c, str(q[0]["id"]), actor="user:owner", reason="Muốn thêm ảnh minh họa trước khi đăng lại")
    assert (await rows("SELECT status FROM publish_queue"))[0]["status"] == "retracted"
    gone = await rows("SELECT content FROM agent_memories WHERE owner_scope = 'agent:content_agent' AND title LIKE 'Bài học: bài bị gỡ%'")
    assert gone and "thêm ảnh minh họa" in gone[0]["content"]


# ------------------------------------------------------------------ việc trước bị hủy → việc sau không làm "mù"
async def test_upstream_rejected_cancels_dependent(office: FakeModel, site: FakeSite) -> None:
    def script(agent: str, phase: str, title: str, prompt: str) -> dict[str, Any] | None:
        if title == f"Review: {SEO_T}":
            return done({"verdict": "reject", "notes": "Chủ đề không liên quan sản phẩm của xưởng."})
        if agent == "marketing_director" and phase == "plan":
            return chain_script(agent, phase, title, prompt)
        if agent == "marketing_director":
            return composed({"summary": "SEO bị từ chối nên Nội dung không viết."})
        if agent == "seo_agent":
            return done({"topic": "x", "product_id": 1, "target_keyword": "x", "outline": ["x"], "evidence": ["x"]})
        return None

    office.script = script
    md = await make_task(title=MD_T, assigned_agent="marketing_director", budget_usd=1.0, autonomy_max=3)
    await drain(120)
    kids = {x["assigned_agent"]: x for x in await rows("SELECT * FROM tasks WHERE parent_id = :p", {"p": md["id"]})}
    assert kids["seo_agent"]["status"] == "CANCELLED"
    assert kids["content_agent"]["status"] == "CANCELLED"
    logs = await rows("SELECT event, text FROM task_logs WHERE task_id = :t", {"t": kids["content_agent"]["id"]})
    assert any(x["event"] == "upstream_missing" and "seo_agent" in x["text"] for x in logs)
    assert not [c for c in office.calls if c["agent"] == "content_agent"]  # không gọi model cho việc không làm
    assert not await rows("SELECT 1 FROM agent_memories WHERE owner_scope = 'agent:content_agent'")
    assert (await task(str(md["id"])))["status"] == "COMPLETED"  # cấp trên không chờ mãi


# ------------------------------------------------------------------ `after` trỏ sai bước → công cụ báo lỗi, không tạo việc
async def test_after_must_point_to_earlier_delegate(office: FakeModel) -> None:
    office.script = lambda agent, phase, title, prompt: (
        steps(
            (
                "task",
                "delegate",
                {
                    "agent": "content_agent",
                    "title": "Viết trước",
                    "after": [2],
                    "budget_usd": 0.1,
                    "deadline_hours": 5,
                    "success_criteria": [{"type": "required_fields", "fields": ["body"]}],
                },
            ),
        )  # fmt: skip
        if phase == "plan" and agent == "marketing_director"
        else composed({"summary": "không giao được"})
    )
    md = await make_task(title="Giao sai thứ tự", assigned_agent="marketing_director", budget_usd=0.5)
    await drain()
    inv = await rows("SELECT status, error_code FROM tool_invocations WHERE task_id = :t", {"t": str(md["id"])})
    assert inv == [{"status": "failed", "error_code": "DELEGATE_AFTER_INVALID"}]
    assert await rows("SELECT 1 FROM tasks WHERE parent_id = :p", {"p": md["id"]}) == []


# ------------------------------------------------------------------ luật đăng bài trong chuỗi giao việc
async def test_publish_rules_in_delegation(office: FakeModel) -> None:
    from app.core import db
    from app.policy.engine import PolicyCtx
    from app.tasks import bus
    from app.tools import gateway

    async def give(root_input: dict[str, Any], agent: str, key: str) -> Any:
        t = await make_task(title=f"Mục tiêu {key}", assigned_agent="ai_ceo", task_type="goal", input_data=root_input, autonomy_max=3)
        async with db.engine().begin() as c:
            return await gateway.invoke(
                c, agent_key="ai_ceo", tool_id="task", action="delegate", idempotency_key=key, task_id=str(t["id"]),
                ctx=PolicyCtx(task_id=str(t["id"]), max_level=3),
                input={"agent": agent, "title": "Viết FAQ giao hàng", "task_type": "faq", "input": {"publish": True}, "budget_usd": 0.1,
                       "deadline_hours": 5, "success_criteria": [{"type": "required_fields", "fields": ["title"]}]},
            )  # fmt: skip

    ok = await give({"goal": True, "allow_publish": True}, "content_agent", "d-ok")
    off = await give({"goal": True, "allow_publish": False}, "content_agent", "d-off")
    me = await give({"goal": True}, "marketing_director", "d-self")
    assert ok.status == "succeeded" and off.status == "succeeded"
    assert me.status == "failed" and me.error_code == "DELEGATE_REVIEWER_SELF"
    await bus.dispatch()
    a = await task(ok.output["task_id"])
    b = await task(off.output["task_id"])
    assert a["reviewer"] == "agent:marketing_director" and a["input_data"]["publish"] is True  # CEO giao thẳng: Giám đốc vẫn review
    assert b["reviewer"] == "agent:ai_ceo" and b["input_data"]["publish"] is False  # Owner không cho đăng: chỉ viết


async def test_publish_needs_marketing_director_review(office: FakeModel, site: FakeSite) -> None:
    office.script = lambda agent, phase, title, prompt: (
        {"risk": "low", "reason": "thông tin giao hàng"}
        if phase == "gate"
        else done({"verdict": "approve", "notes": "ok"})
        if title.startswith("Review:")
        else done(
            {"title": "Đơn trước mấy giờ thì gửi trong ngày?", "body": "Đơn xác nhận trước 15 giờ được gửi đi ngay trong chiều cùng ngày."}
        )
    )
    t = await make_task(
        title="FAQ do SEO review", assigned_agent="content_agent", task_type="faq", requires_review=True, reviewer="agent:seo_agent",
        input_data={"publish": True}, autonomy_max=3,
    )  # fmt: skip
    await drain(80)
    t = await task(str(t["id"]))
    assert t["status"] == "FAILED" and t["error_code"] == "REVIEW_REQUIRED" and "Giám đốc Marketing" in t["error"]
    assert await rows("SELECT 1 FROM publish_queue") == []


# ------------------------------------------------------------------ việc trước không tạo được → việc sau không treo
@pytest.mark.parametrize("dependent_first", [False, True])
async def test_failed_task_request_does_not_leave_dependents_waiting(office: FakeModel, dependent_first: bool) -> None:
    from app.core import db
    from app.tasks import bus, engine

    parent = await make_task(title="Cha", assigned_agent="marketing_director", budget_usd=1.0)
    first, second = "0190a000-0000-7000-8000-000000000001", "0190a000-0000-7000-8000-000000000002"
    msgs = [(first, "khong_co_agent", []), (second, "content_agent", [first])]
    for tid, agent, after in reversed(msgs) if dependent_first else msgs:  # mỗi message một giao dịch: thứ tự phát = thứ tự gửi
        async with db.engine().begin() as c:
            await engine.add_dependency(c, str(parent["id"]), tid)
            await bus.send(
                c, "task_request", sender="agent:marketing_director", receiver=f"agent:{agent}", task_id=str(parent["id"]), key=f"m-{tid}",
                payload={"task_id": tid, "title": "Việc", "success_criteria": [{"type": "manual"}], "budget_usd": 0.1,
                         "deadline": "2099-01-01T00:00:00+00:00", "after_tasks": after},
            )  # fmt: skip
    await bus.dispatch()
    st = {str(m["payload"]["task_id"]): m for m in await rows("SELECT status, last_error, payload FROM agent_messages")}
    assert st[first]["status"] == "failed"
    if dependent_first:  # việc sau đã được tạo và đang chờ: bị hủy khi việc trước chắc chắn không có
        assert st[second]["status"] == "delivered" and (await task(second))["status"] == "CANCELLED"
    else:  # việc trước đã hỏng hẳn: việc sau không được tạo
        assert st[second]["status"] == "failed" and "Việc làm trước không tạo được" in st[second]["last_error"]
    left = await rows(
        "SELECT d.depends_on FROM task_dependencies d LEFT JOIN tasks t ON t.id = d.depends_on WHERE d.task_id = :p "
        "AND (t.id IS NULL OR t.status NOT IN ('COMPLETED','CANCELLED'))",
        {"p": parent["id"]},
    )
    assert left == []  # cấp trên không còn chờ việc nào treo


# ------------------------------------------------------------------ dữ liệu website cho SEO: gọn, đủ nhãn khi cần, câu hỏi khách đã che
async def test_site_tools_compact_catalog_and_masked_questions(office: FakeModel, site: FakeSite) -> None:
    from app.core import db
    from app.tools import gateway

    site.unanswered = [{"question": "Gọi 0912 345 678 hoặc mail a.b@gmail.com tư vấn trà gừng", "n": 2}]
    async with db.engine().begin() as c:
        full = await gateway.invoke(c, agent_key="seo_agent", tool_id="site", action="catalog", input={}, idempotency_key="c-1")
        one = await gateway.invoke(
            c, agent_key="seo_agent", tool_id="site", action="catalog", input={"product_id": 1}, idempotency_key="c-2"
        )
        faq = await gateway.invoke(c, agent_key="seo_agent", tool_id="site", action="faq", input={}, idempotency_key="c-3")
    assert full.status == "succeeded" and "ingredients" not in full.output["products"][0] and full.output["note"]
    assert one.output["products"][0]["ingredients"].startswith("Gừng sẻ") and one.output["products"][0]["info_version"] == 3
    q = faq.output["unanswered"][0]
    assert q == {"question": "Gọi [đã che] hoặc mail [đã che] tư vấn trà gừng", "asked": 2}
    from app.tools.spec import REGISTRY

    assert REGISTRY["site"].actions["faq"].untrusted_output  # câu khách viết là dữ liệu bên ngoài (SECURITY_PLAN §4)


def test_similar_title() -> None:
    from app.content.gate import GateConfig, check, similar_title

    assert similar_title("Cách pha trà gừng mật ong", "CÁCH PHA TRÀ GỪNG MẬT ONG")
    assert similar_title("5 cách pha trà gừng mật ong ngon", "5 cách pha trà gừng mật ong thật ngon")
    assert not similar_title("5 cách pha trà gừng mật ong ngon cho ngày lạnh", "Cách dùng Trà gừng mật ong cho đúng vị")
    assert not similar_title("Trà sen", "Trà gừng")
    cat = {
        "published_blogs": [{"title": "Robusta hay Arabica: chọn cà phê nào cho phin?"}],
        "published_faqs": [{"question": "Phí giao hàng?"}],
    }
    body = "x" * 900
    assert not check(GateConfig(), kind="blog", title="Robusta hay Arabica: chọn cà phê nào cho phin", body=body, catalog=cat).ok
    assert check(GateConfig(), kind="faq", title="Robusta hay Arabica: chọn cà phê nào cho phin", body=body, catalog=cat).ok


async def test_faq_blog_self_check_measures_text_like_gate(office: FakeModel) -> None:
    from app.tasks.checks import check

    t = await make_task(title="Viết blog", assigned_agent="content_agent", task_type="blog")
    crit = [c for c in t["success_criteria"] if c["type"] == "min_len"]
    assert crit == [
        {"type": "min_len", "field": "body", "n": 800, "plain": True, "description": "nội dung ≥ 800 ký tự chữ (như Content Gate)"}
    ]
    tags_only = {"title": "x", "body": "<p class='rat-dai-de-tinh-ca-the'>" * 40 + "Ngắn."}
    problems, _ = check(tags_only, crit)
    assert problems and "không tính thẻ HTML" in problems[0]  # thẻ HTML không được tính là nội dung
    assert check({"title": "x", "body": "<p>" + "chữ " * 250 + "</p>"}, crit) == ([], [])


def test_gate_checks_label_percent_and_pack_size() -> None:
    """Đối chiếu nhãn website (4c-2): % thành phần và quy cách nêu trong bài phải đúng nhãn/quy cách đang bán."""
    from app.content.gate import GateConfig, check

    cat = {
        "products": [
            {"id": 1, "ingredients": "Gừng sẻ sấy lạnh 70%, mật ong sấy khô 20%, cam thảo 10%.",
             "skus": [{"variant_label": "Hộp 20 túi x 2g", "list_price": 65000}, {"variant_label": "Túi 50 túi x 2g", "list_price": 145000}]},
        ]
    }  # fmt: skip
    body = "Trà có gừng sẻ 70% và mật ong 20%. Bạn chọn hộp 20 túi hoặc túi 50 túi, pha 1 túi với 200ml nước. " * 12
    ok = check(GateConfig(), kind="blog", title="Trà gừng", body=body, catalog=cat, product_ids=[1])
    assert not any("nhãn" in b or "quy cách" in b for b in ok.blocked), ok.blocked
    bad = check(
        GateConfig(), kind="blog", title="Trà gừng", body=body + " Gừng sẻ chiếm 80%, có cả hộp 30 túi.", catalog=cat, product_ids=[1]
    )
    assert "thành phần không khớp nhãn: Gừng sẻ 80% (nhãn ghi 70%)" in bad.blocked
    assert "quy cách không có trên website: hộp 30 túi" in bad.blocked


# ------------------------------------------------------------------ IT-ORCH-01: "Tìm khách sỉ" (SRS §12.7)
async def test_it_orch_01_wholesale_leads_need_owner_approval_to_contact(
    api: AsyncClient, owner: OwnerSession, office: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Owner → AI CEO → Data Analyst (tiêu chí) rồi Giám đốc Kinh doanh (`after`) → Sales Intelligence (tìm web) → review từng cấp →
    báo cáo Owner + chờ Owner duyệt trước khi liên hệ. Tìm kiếm web chưa có tích hợp: test thay bằng kết quả cố định (chỉ trong tests/)."""
    from dataclasses import replace

    from pydantic import BaseModel

    from app.core import db
    from app.domain import approvals
    from app.tools.spec import REGISTRY

    class Hits(BaseModel):
        results: list[dict[str, str]]

    async def fake_search(ctx: Any, inp: Any) -> Hits:
        return Hits(results=[{"title": f"Quán trà {i} Hà Nội", "url": f"https://vi-du.test/quan-{i}"} for i in range(1, 5)])

    monkeypatch.setitem(REGISTRY["web"].actions, "search", replace(REGISTRY["web"].actions["search"], handler=fake_search))
    goal = "Tìm 100 khách sỉ cho trà túi lọc"

    def script(agent: str, phase: str, title: str, prompt: str) -> dict[str, Any] | None:
        if title.startswith("Review: "):
            return done({"verdict": "approve", "notes": "Đạt tiêu chí."})
        if agent == "ai_ceo":
            if phase == "plan":
                crit = [{"type": "required_fields", "fields": ["summary"]}]
                return steps(
                    ("task", "delegate", {"agent": "data_analyst", "title": "Tiêu chí khách sỉ tiềm năng", "task_type": "analysis",
                                          "success_criteria": [{"type": "required_fields", "fields": ["criteria"]}], "budget_usd": 0.2, "deadline_hours": 24}),
                    ("task", "delegate", {"agent": "sales_director", "title": "Danh sách khách sỉ theo tiêu chí", "task_type": "leads",
                                          "after": [1], "success_criteria": crit, "budget_usd": 0.6, "deadline_hours": 48}),
                )  # fmt: skip
            sd = _data(prompt, 'Việc giao cho sales_director "')
            return composed(
                {"summary": "Đã có danh sách khách sỉ, chờ anh/chị duyệt trước khi liên hệ.", "leads": sd["output"]["leads"]},
                confidence=0.9,
            )
        if agent == "data_analyst":
            if phase == "plan":
                return steps(("site", "aggregates", {}))
            return composed(
                {"criteria": ["quán trà, quán cà phê, văn phòng", "Hà Nội trước"], "data_gaps": ["site.aggregates chưa kết nối"]}
            )
        if agent == "sales_director":
            if phase == "plan":
                assert "Kết quả của việc làm trước" in prompt and "quán trà" in prompt  # nhận tiêu chí của Data Analyst
                return steps(
                    ("task", "delegate", {"agent": "sales_intelligence", "title": "Tìm khách sỉ trên web", "task_type": "leads",
                                          "success_criteria": [{"type": "min_items", "field": "leads", "n": 3},
                                                               {"type": "items_have", "field": "leads", "fields": ["name", "source_url"]}],
                                          "budget_usd": 0.3, "deadline_hours": 24}),
                )  # fmt: skip
            si = _data(prompt, 'Việc giao cho sales_intelligence "')
            return composed({"summary": f"{len(si['output']['leads'])} khách sỉ có nguồn", "leads": si["output"]["leads"]})
        if agent == "sales_intelligence":
            if phase == "plan":
                return steps(("web", "search", {"q": "quán trà Hà Nội"}))
            hits = _data(prompt, "web.search → succeeded")["results"]
            leads = [{"name": h["title"], "source_url": h["url"]} for h in hits]
            if "Tự kiểm tra" not in prompt:
                leads[-1]["source_url"] = ""  # lần đầu có một dòng thiếu nguồn: tự kiểm tra bắt
            return composed({"leads": leads})
        return None

    office.script = script
    r = await api.post(
        "/api/v1/tasks", headers=owner.h,
        json={"agent": "ai_ceo", "title": goal, "task_type": "goal", "requires_approval": True, "budget_usd": 2.0, "allow_publish": False},
    )  # fmt: skip
    assert r.status_code == 201, r.text
    root = r.json()["id"]
    await drain(250)
    tree = {
        x["assigned_agent"]: x
        for x in await rows("SELECT * FROM tasks WHERE root_id = CAST(:r AS uuid) AND task_type <> 'review'", {"r": root})
    }
    assert set(tree) == {"ai_ceo", "data_analyst", "sales_director", "sales_intelligence"}
    assert tree["sales_intelligence"]["parent_id"] == tree["sales_director"]["id"]
    assert tree["sales_director"]["started_at"] >= tree["data_analyst"]["finished_at"]
    inv = await rows(
        "SELECT tool_id, action, status, error_code FROM tool_invocations WHERE task_id = :t", {"t": str(tree["data_analyst"]["id"])}
    )
    assert inv == [{"tool_id": "site", "action": "aggregates", "status": "failed", "error_code": "NOT_CONFIGURED"}]  # không giả số liệu
    si_ev = [
        x["event"]
        for x in await rows("SELECT event FROM task_logs WHERE task_id = :t ORDER BY id", {"t": tree["sales_intelligence"]["id"]})
    ]
    assert "verify_failed" in si_ev  # dòng thiếu nguồn bị bắt trước khi nộp
    assert all(x["source_url"] for x in tree["sales_intelligence"]["output_data"]["leads"])
    assert tree["ai_ceo"]["status"] == "WAITING_APPROVAL"  # báo cáo Owner, chưa liên hệ ai khi Owner chưa duyệt
    ap = (await rows("SELECT id, payload FROM approvals WHERE status = 'pending' AND subject_type = 'task_output'"))[0]
    assert len(ap["payload"]["output"]["leads"]) == 4
    async with db.engine().begin() as c:
        await approvals.decide(c, str(ap["id"]), True, "user:owner", "Liên hệ 4 quán này")
    await drain(40)
    assert (await task(root))["status"] == "COMPLETED"
    assert await rows("SELECT 1 FROM notifications WHERE kind = 'report' AND text LIKE '%báo cáo mục tiêu%'")
