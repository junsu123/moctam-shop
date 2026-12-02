"""Văn phòng 3D (Sprint 5d): giao ban hằng ngày (OF-01…04), cảnh văn phòng từ dữ liệu thật (OF-05/06), sổ đồng bộ website (OF-07…10)."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from httpx import AsyncClient

from tests.conftest import OwnerSession, needs_db
from tests.officekit import FakeModel, done, drain

pytestmark = needs_db
VN_OFFSET = timedelta(hours=7)


def vn(d: date, hh: int, mm: int) -> datetime:
    """Giờ Việt Nam → UTC (Việt Nam không đổi giờ mùa hè)."""
    return datetime.combine(d, time(hh, mm), tzinfo=UTC) - VN_OFFSET


async def _make_work(api: AsyncClient, owner: OwnerSession, office: FakeModel) -> dict[str, str]:
    """Văn phòng có việc thật: Mạng xã hội xong 1 việc, Nội dung chờ Owner review, SEO có việc chờ làm, Quảng cáo bị tạm dừng."""
    office.script = lambda agent, phase, title, prompt: done({"post": f"Bài của {agent}"})
    ids = {}
    for agent, title, review in (("social_agent", "Viết bài Facebook trà gừng", False), ("content_agent", "Viết FAQ giao hàng", True)):
        r = await api.post("/api/v1/tasks", headers=owner.h, json={"agent": agent, "title": title, "requires_review": review})
        assert r.status_code == 201, r.text
        ids[agent] = r.json()["id"]
    await drain()
    r = await api.post("/api/v1/tasks", headers=owner.h, json={"agent": "seo_agent", "title": "Rà từ khóa trà sen"})
    ids["seo_agent"] = r.json()["id"]
    assert (
        await api.post("/api/v1/agents/ads_agent/pause", headers=owner.h, json={"reason": "chưa có tài khoản quảng cáo"})
    ).status_code == 200
    return ids


async def test_of_01_standup_report_is_real_data(api: AsyncClient, owner: OwnerSession, office: FakeModel) -> None:
    from app.core import db
    from app.office import standup

    ids = await _make_work(api, owner, office)
    r = await api.post("/api/v1/office/standups", headers=owner.h)
    assert r.status_code == 201, r.text
    st = r.json()
    assert st["status"] == "held" and st["trigger"] == "owner" and st["method_version"] == standup.VERSION
    ppl = {p["agent_key"]: p for p in st["report"]["people"]}
    assert ppl["ai_ceo"] == {**ppl["ai_ceo"], "present": True} and st["report"]["people"][0]["agent_key"] == "ai_ceo"  # CEO nói trước
    assert ppl["social_agent"]["done_count"] == 1 and ppl["social_agent"]["done"][0]["id"] == ids["social_agent"]
    assert ppl["social_agent"]["spent_usd"] > 0  # chi phí thật từ sổ model_usage
    assert ppl["content_agent"]["blocked"][0]["status"] == "WAITING_REVIEW"
    assert ppl["seo_agent"]["doing"][0] == {"id": ids["seo_agent"], "title": "Rà từ khóa trà sen", "status": "ASSIGNED"}
    assert ppl["ads_agent"]["present"] is False and "ads_agent" not in st["attendees"]
    t = st["report"]["totals"]
    assert (t["done"], t["doing"], t["blocked"], t["absent"]) == (1, 1, 1, 1) and st["report"]["need_owner"]["reviews"] == 1
    assert datetime.fromisoformat(st["ends_at"]) - datetime.fromisoformat(st["started_at"]) == timedelta(minutes=15)
    # Mỗi ngày một buổi: bấm lại → 409; lịch 8:30 hôm nay cũng không họp thêm
    r = await api.post("/api/v1/office/standups", headers=owner.h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "STANDUP_EXISTS"
    async with db.engine().connect() as c:
        assert await db.scalar(c, "SELECT count(*) FROM standups") == 1
    ev = (await api.get("/api/v1/events")).json()
    assert any(e["action"] == "office.standup" and e["text"] == "họp giao ban" for e in ev)  # lên màn hình Diễn biến
    hist = (await api.get("/api/v1/office/standups")).json()
    assert [h["id"] for h in hist] == [st["id"]]
    assert office.calls and all("giao ban" not in c["prompt"] for c in office.calls)  # giao ban không gọi model


async def test_of_02_schedule_catch_up_and_skip(env: None) -> None:
    from app.core import db
    from app.office import standup

    mon = date(2030, 1, 7)  # Thứ Hai
    assert await standup.tick(vn(mon, 8, 29)) is None  # chưa tới giờ
    sid = await standup.tick(vn(mon, 8, 30))
    assert sid
    assert await standup.tick(vn(mon, 8, 31)) is None  # chống trùng theo ngày
    tue = mon + timedelta(days=1)
    late = await standup.tick(vn(tue, 10, 15))  # máy bật lúc 10:15: họp bù (trong 2 giờ)
    wed = mon + timedelta(days=2)
    skipped = await standup.tick(vn(wed, 11, 0))  # bật lúc 11:00: quá 2 giờ → ghi lỡ họp, không họp
    async with db.engine().connect() as c:
        rows = {r["day"]: dict(r) for r in await db.all_(c, "SELECT day, status, scheduled_at, started_at, ends_at, report FROM standups")}
    assert rows[mon]["status"] == "held" and rows[mon]["started_at"] == vn(mon, 8, 30)
    assert late and rows[tue]["status"] == "held" and rows[tue]["scheduled_at"] == vn(tue, 8, 30)
    assert skipped and rows[wed]["status"] == "skipped" and rows[wed]["ends_at"] == rows[wed]["started_at"]
    assert "không họp bù" in rows[wed]["report"]["reason"]
    # Biên bản thứ Ba tính từ buổi thứ Hai (không phải 24 giờ)
    assert rows[tue]["report"]["since"] == vn(mon, 8, 30).isoformat()


async def test_of_03_settings_weekdays_and_disable(api: AsyncClient, owner: OwnerSession) -> None:
    from app.office import standup

    assert (await api.get("/api/v1/office/settings")).json()["standup_time"] == "08:30"
    bad = await api.put("/api/v1/office/settings", headers=owner.h, json={"standup_time": "25:00"})
    assert bad.status_code == 422
    bad = await api.put("/api/v1/office/settings", headers=owner.h, json={"standup_weekdays": [0]})
    assert bad.status_code == 422
    r = await api.put(
        "/api/v1/office/settings",
        headers=owner.h,
        json={"standup_time": "9:05", "standup_minutes": 10, "standup_weekdays": [1, 2, 3, 4, 5]},
    )
    assert r.status_code == 200 and r.json()["standup_time"] == "09:05"
    sat = date(2030, 1, 12)
    assert await standup.tick(vn(sat, 9, 10)) is None  # Thứ Bảy nghỉ họp
    mon = date(2030, 1, 14)
    assert await standup.tick(vn(mon, 9, 0)) is None
    assert await standup.tick(vn(mon, 9, 5))
    await api.put("/api/v1/office/settings", headers=owner.h, json={"standup_enabled": False})
    assert await standup.tick(vn(mon + timedelta(days=1), 9, 6)) is None
    ev = (await api.get("/api/v1/events")).json()
    assert sum(e["action"] == "settings.office" for e in ev) == 2
    assert (await api.put("/api/v1/office/settings", json={"standup_minutes": 5})).status_code == 403  # thiếu CSRF


async def test_of_04_next_slot() -> None:
    from app.office import settings as office_settings
    from app.office import standup

    cfg = office_settings.Office(standup_weekdays=[1, 3])
    fri = date(2030, 1, 11)
    assert standup.next_slot(cfg, vn(fri, 12, 0)) == vn(date(2030, 1, 14), 8, 30)  # sang Thứ Hai
    assert standup.next_slot(cfg, standup.day_end(vn(date(2030, 1, 14), 7, 0))) == vn(date(2030, 1, 16), 8, 30)
    assert standup.next_slot(office_settings.Office(standup_enabled=False), vn(fri, 1, 0)) is None


async def test_of_05_scene_reflects_real_state(api: AsyncClient, owner: OwnerSession, office: FakeModel) -> None:
    from app.core import db
    from app.tasks import bus, engine

    ids = await _make_work(api, owner, office)
    async with db.engine().begin() as c:  # SEO nhận việc → đang làm
        got = await engine.claim(c, "test-worker", 5)
        assert [str(t["id"]) for t in got] == [ids["seo_agent"]]
        await bus.send(
            c, "task_request", sender="agent:marketing_director", receiver="agent:seo_agent", payload={"title": "Rà từ khóa"},
            key="of05-msg", task_id=ids["seo_agent"],
        )  # fmt: skip
        await bus.send(c, "approval_request", sender="agent:content_agent", receiver="owner", payload={}, key="of05-owner")
    sc = (await api.get("/api/v1/office/scene")).json()
    a = {x["agent_key"]: x for x in sc["agents"]}
    assert a["seo_agent"]["activity"] == "working" and a["seo_agent"]["current"]["id"] == ids["seo_agent"]
    assert a["content_agent"]["activity"] == "waiting" and a["content_agent"]["waiting"] == 1
    assert a["ads_agent"]["activity"] == "away"
    assert a["social_agent"]["activity"] == "idle" and a["social_agent"]["last_done"]["id"] == ids["social_agent"]  # chuyện ở góc cà phê
    assert a["ai_ceo"]["activity"] == "idle" and a["ai_ceo"]["last_done"] is None
    # Chỉ tin nhắn giữa hai agent mới thành cảnh đi lại; tin gửi Owner không vẽ
    assert [(m["from"], m["to"], m["type"], m["task_title"]) for m in sc["interactions"]] == [
        ("marketing_director", "seo_agent", "task_request", "Rà từ khóa trà sen")
    ]
    assert sc["standup"] is None and sc["next_standup_at"] and sc["need_owner"]["reviews"] == 1


async def test_of_06_meeting_room_during_standup(api: AsyncClient, owner: OwnerSession, office: FakeModel) -> None:
    from app.core import db
    from app.office import scene, standup

    await _make_work(api, owner, office)
    r = await api.post("/api/v1/office/standups", headers=owner.h)
    assert r.status_code == 201
    sc = (await api.get("/api/v1/office/scene")).json()
    a = {x["agent_key"]: x["activity"] for x in sc["agents"]}
    assert sc["standup"]["active"] and a["social_agent"] == "meeting" and a["content_agent"] == "meeting"
    assert a["ads_agent"] == "away"  # vắng không vào họp
    st = r.json()
    after = datetime.fromisoformat(st["ends_at"]) + timedelta(seconds=1)
    async with db.engine().connect() as c:
        sc2 = await scene.scene(c, after)
        assert sc2["standup"]["active"] is False
        assert {x["agent_key"]: x["activity"] for x in sc2["agents"]}["social_agent"] == "idle"
        assert sc2["next_standup_at"] > standup.day_end(after)  # hôm nay họp rồi → buổi sau là ngày mai


async def test_of_07_sync_runs_on_schedule_with_ledger(api: AsyncClient, owner: OwnerSession, site: Any) -> None:
    from app.office import sync

    out = {r["kind"]: r for r in await sync.tick()}
    assert out["products"]["status"] == "ok" and out["products"]["summary"]["added"] == 2
    assert out["feedback"]["status"] == "ok"
    assert await sync.tick() == []  # chưa tới nhịp 1 giờ
    later = datetime.now(UTC) + timedelta(hours=1, minutes=1)
    again = {r["kind"]: r for r in await sync.tick(later)}
    assert again["products"]["summary"] == {"added": 0, "updated": 0, "unchanged": 2, "retired": 0}
    st = (await api.get("/api/v1/sync")).json()
    jobs = {j["kind"]: j for j in st["jobs"]}
    assert jobs["products"]["last_ok"]["trigger"] == "schedule" and jobs["products"]["open"] is None
    assert len(st["history"]) == 4


async def test_of_08_owner_sync_now_dedup_and_audit(api: AsyncClient, owner: OwnerSession, site: Any) -> None:
    from app.office import sync

    await sync.tick()
    r = await api.post("/api/v1/sync/products/run", headers=owner.h)
    assert r.status_code == 202 and r.json()["status"] == "queued" and r.json()["already"] is False
    r2 = await api.post("/api/v1/sync/products/run", headers=owner.h)
    assert r2.json()["already"] is True and r2.json()["id"] == r.json()["id"]  # bấm nhiều lần không chạy trùng
    assert (await api.post("/api/v1/sync/khong-co/run", headers=owner.h)).status_code == 404
    assert (await api.post("/api/v1/sync/products/run")).status_code == 403  # thiếu CSRF
    jobs = {j["kind"]: j for j in (await api.get("/api/v1/sync")).json()["jobs"]}
    assert jobs["products"]["open"]["status"] == "queued" and jobs["products"]["next_at"] is None
    out = await sync.tick()
    assert [(x["kind"], x["status"]) for x in out] == [("products", "ok")]  # chỉ chạy loại Owner yêu cầu
    ev = (await api.get("/api/v1/events")).json()
    assert sum(e["action"] == "sync.requested" for e in ev) == 1


async def test_of_09_website_down_and_not_configured(env: None, site: Any) -> None:
    from app.core import db
    from app.domain import store
    from app.integrations import website
    from app.office import sync

    site.down = True
    out = {r["kind"]: r for r in await sync.tick()}
    assert out["products"]["status"] == "failed" and out["products"]["error_code"]  # worker không ném lỗi
    async with db.engine().begin() as c:
        await store.delete_secret(c, website.KEYS["read"])
        await db.execute(
            c,
            "INSERT INTO sync_runs(id, kind, trigger, status, requested_by) VALUES (gen_random_uuid(), 'products', 'owner', 'queued', 'x')",
        )
    out = await sync.tick()
    assert [(x["kind"], x["status"]) for x in out] == [("products", "not_configured")]


async def test_of_10_stale_running_is_closed(env: None, site: Any) -> None:
    from app.core import db
    from app.office import sync

    async with db.engine().begin() as c:
        await db.execute(
            c,
            "INSERT INTO sync_runs(id, kind, trigger, status, requested_by, started_at) "
            "VALUES (gen_random_uuid(), 'feedback', 'schedule', 'running', 'system:sync', now() - interval '20 minutes')",
        )
    out = {r["kind"]: r for r in await sync.tick()}
    assert out["feedback"]["status"] == "ok"
    async with db.engine().connect() as c:
        codes = [r["error_code"] for r in await db.all_(c, "SELECT error_code FROM sync_runs WHERE kind = 'feedback' ORDER BY created_at")]
    assert codes == ["STALE", None]
