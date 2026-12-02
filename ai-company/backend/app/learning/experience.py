"""Experience Evaluator (BRAIN_SPEC §7.1, §7.3): kinh nghiệm đã chấm điểm → bài học có bằng chứng, trong trí nhớ RIÊNG của agent.

Mỗi việc đã chấm (`experience_records`) thành một mẫu: điểm do Evaluation chấm (người làm không tự chấm) + các đặc trưng đọc
từ dữ liệu thật của việc đó (loại bài, độ dài, có gắn sản phẩm, tiêu đề dạng câu hỏi, khung giờ đăng, phiên bản bộ não, có
nhận kết quả việc trước). `evidence.analyze` xếp từng (đặc trưng = giá trị) vào L0/L1/L2.

- L1 (gợi ý) và L2 (tương quan) được ghi vào trí nhớ riêng `agent:<key>` (semantic, `evidence_level`, chủ đề
  `lesson:<loại việc>:<đặc trưng>=<giá trị>`), qua `learning.manager` nên có phiên bản trong `knowledge_changes`.
  L2 có hạn xem lại (`valid_to`): quá hạn mà không còn đủ bằng chứng thì không còn được truy hồi.
- Hết bằng chứng (về L0) → bài học nghỉ hưu.
- Chỉ ghi lại khi bài học thực sự đổi (đổi mức, cỡ mẫu tăng ≥ 20 %, hoặc tới hạn xem lại), tránh mỗi đêm một phiên bản.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import db
from app.learning import evidence as ev
from app.learning import manager

log = logging.getLogger(__name__)
TZ = ZoneInfo("Asia/Ho_Chi_Minh")
WINDOW_DAYS = 180
MIN_SAMPLES = 6
ACTOR = f"auto:experience@{ev.VERSION}"

FEATURES: dict[str, dict[str, str]] = {
    "kind": {"faq": "bài FAQ", "blog": "bài blog"},
    "length": {"ngan": "đầu ra ngắn (dưới 300 từ)", "vua": "đầu ra vừa (300–800 từ)", "dai": "đầu ra dài (trên 800 từ)"},
    "product": {"co": "việc có gắn sản phẩm", "khong": "việc không gắn sản phẩm"},
    "title_question": {"co": "tiêu đề dạng câu hỏi", "khong": "tiêu đề không phải câu hỏi"},
    "daypart": {"sang": "bài đăng buổi sáng (trước 11:00)", "chieu": "bài đăng 11:00–17:00", "toi": "bài đăng sau 17:00"},
    "upstream": {"co": "việc có nhận kết quả của việc trước", "khong": "việc làm độc lập"},
}


def label(feature: str, value: str) -> str:
    if feature == "brain":
        return f"việc chạy bộ não bản {value}"
    return FEATURES.get(feature, {}).get(value, f"{feature} = {value}")


def _words(text: str) -> int:
    return len(text.split())


def features(r: dict[str, Any]) -> dict[str, str | None]:
    """Đặc trưng của một việc, chỉ từ dữ liệu có thật; không có thì None (không đoán)."""
    inp = r["input_data"] or {}
    out = r["output_data"]
    body = r["p_body"]
    if body is None and out is not None:
        body = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
    n = _words(body) if body else None
    f: dict[str, str | None] = {
        "brain": r["brain_version"],
        "kind": r["p_kind"],
        "length": None if n is None else "ngan" if n < 300 else "vua" if n <= 800 else "dai",
        "product": "co" if (r["p_product"] or (isinstance(inp, dict) and inp.get("product_id"))) else "khong",
        "title_question": None,
        "daypart": None,
        "upstream": "co" if r["upstream"] else "khong",
    }
    if r["p_kind"] == "blog" and r["p_title"]:
        f["title_question"] = "co" if str(r["p_title"]).rstrip().endswith("?") else "khong"
    if r["p_slot"]:
        h = r["p_slot"].astimezone(TZ).hour
        f["daypart"] = "sang" if h < 11 else "chieu" if h < 17 else "toi"
    return f


async def samples(conn: AsyncConnection, agent: str, task_type: str, days: int = WINDOW_DAYS) -> list[ev.Sample]:
    rows = await db.all_(
        conn,
        "SELECT e.id, e.score, e.created_at, t.input_data, t.output_data, b.brain_version, p.kind AS p_kind, p.body AS p_body, "
        "p.title AS p_title, p.product_id AS p_product, p.slot_at AS p_slot, "
        "EXISTS (SELECT 1 FROM task_dependencies d WHERE d.task_id = t.id) AS upstream "
        "FROM experience_records e JOIN tasks t ON t.id = e.task_id LEFT JOIN agent_brains b ON b.id = t.brain_id "
        "LEFT JOIN LATERAL (SELECT * FROM publish_queue q WHERE q.task_id = t.id ORDER BY q.created_at DESC LIMIT 1) p ON true "
        "WHERE e.agent_key = :a AND e.task_type = :tt AND e.status = 'scored' AND e.score IS NOT NULL "
        "AND e.created_at >= now() - make_interval(days => :d) ORDER BY e.created_at",
        {"a": agent, "tt": task_type, "d": days},
    )
    return [ev.Sample(str(r["id"]), float(r["score"]), r["created_at"], features(dict(r))) for r in rows]


async def _retire_untested(conn: AsyncConnection, agent: str, tt: str, tested: set[tuple[str, str]]) -> int:
    """Bài học mà phép so sánh không còn chạy được (mẫu cũ ra khỏi cửa sổ 180 ngày, nhóm còn < 3 mẫu) → nghỉ hưu."""
    from app.memory import store as mem

    n = 0
    scope = f"agent:{agent}"
    for r in await db.all_(
        conn,
        "SELECT feature, value FROM experience_lessons WHERE agent_key = :a AND task_type = :tt AND level IN ('L1','L2')",
        {"a": agent, "tt": tt},
    ):
        if (r["feature"], r["value"]) in tested:
            continue
        topic = f"lesson:{tt}:{r['feature']}={r['value']}"
        cur = await mem.find_by_topic(conn, scope, topic)
        if cur:
            await manager.retire(conn, scope, str(cur["id"]), topic, ACTOR, "không còn đủ mẫu để so sánh")
            n += 1
        await db.execute(
            conn,
            "UPDATE experience_lessons SET level = 'L0', memory_id = NULL, review_at = NULL, updated_at = now() "
            "WHERE agent_key = :a AND task_type = :tt AND feature = :f AND value = :v",
            {"a": agent, "tt": tt, "f": r["feature"], "v": r["value"]},
        )
    return n


def _changed(old: dict[str, Any] | None, f: ev.Finding, now: datetime) -> bool:
    if old is None or old["memory_id"] is None or old["level"] != f.level:
        return True
    if old["review_at"] and old["review_at"] <= now + timedelta(days=7):
        return True
    return bool(f.n >= (old["n_a"] + old["n_b"]) * 1.2)


async def evaluate_agent(conn: AsyncConnection, agent: str, *, now: datetime | None = None) -> dict[str, int]:
    """Chạy thang bằng chứng cho mọi loại việc của agent. Trả số bài học thêm/cập nhật/nghỉ hưu theo mức."""
    from app.memory import store as mem

    now = now or datetime.now(UTC)
    scope = f"agent:{agent}"
    out = {"tested": 0, "L1": 0, "L2": 0, "written": 0, "retired": 0, "blocked_causal": 0}
    types = [
        r["task_type"]
        for r in await db.all_(
            conn,
            "SELECT task_type FROM experience_records WHERE agent_key = :a AND status = 'scored' AND score IS NOT NULL "
            "AND created_at >= now() - make_interval(days => :d) GROUP BY task_type HAVING count(*) >= :m",
            {"a": agent, "d": WINDOW_DAYS, "m": MIN_SAMPLES},
        )
    ]
    for tt in types:
        found = ev.analyze(await samples(conn, agent, tt), f"{scope}|{tt}")
        out["tested"] += len(found)
        out["retired"] += await _retire_untested(conn, agent, tt, {(f.feature, f.value) for f in found})
        for f in found:
            row = await db.one(
                conn,
                "SELECT * FROM experience_lessons WHERE agent_key = :a AND task_type = :tt AND feature = :f AND value = :v",
                {"a": agent, "tt": tt, "f": f.feature, "v": f.value},
            )
            old = dict(row) if row else None
            topic = f"lesson:{tt}:{f.feature}={f.value}"
            memory_id = old["memory_id"] if old else None
            review_at = old["review_at"] if old and old["level"] == f.level else None
            if f.level in ("L1", "L2") and (review_at is None or review_at <= now + timedelta(days=7)):
                review_at = now + timedelta(days=ev.REVIEW_DAYS)
            if f.level in ("L1", "L2"):
                out[f.level] += 1
                if _changed(old, f, now):
                    assert review_at is not None
                    title, body = ev.lesson_text(f, tt, label(f.feature, f.value), review_at.astimezone(TZ).date())
                    bad = ev.causal_phrases(f"{title} {body}")
                    if bad:  # không bao giờ xảy ra với mẫu câu cố định; chặn phòng khi sau này dùng LLM viết bài học
                        log.error("Bài học có từ nhân quả %s: %s", bad, title)
                        out["blocked_causal"] += 1
                        continue
                    cur = await mem.find_by_topic(conn, scope, topic)
                    memory_id, _ver = await manager.write(
                        conn, scope=scope, kind="semantic", title=title, content=body, trust="internal",
                        confidence=0.7 if f.level == "L2" else 0.5, category="lesson", topic=topic,
                        evidence=[{"source": f"experience:{i}"} for i in f.ids[:60]]
                        + [{"stats": {"n": f.n, "diff": f.diff, "ci": f.ci, "p_better": f.p_better, "p_perm": f.p_perm, "k": f.k}}],
                        approved_by=ACTOR, proposed_by="learning_engine", supersedes=str(cur["id"]) if cur else None,
                        extra_meta={"level": f.level, "task_type": tt, "feature": f.feature, "value": f.value},
                        checks={"method": ev.VERSION, "causal_words": []}, evidence_level=f.level,
                        valid_to=review_at,
                    )  # fmt: skip
                    out["written"] += 1
            elif old and old["level"] in ("L1", "L2") and old["memory_id"]:
                cur = await mem.find_by_topic(conn, scope, topic)
                if cur:
                    await manager.retire(conn, scope, str(cur["id"]), topic, ACTOR, "không còn đủ bằng chứng (về L0)")
                    out["retired"] += 1
                memory_id = None
            await db.execute(
                conn,
                "INSERT INTO experience_lessons (id, agent_key, task_type, feature, value, label, level, n_a, n_b, mean_a, mean_b, diff, "
                "ci_low, ci_high, p_better, p_perm, k_tests, confounders, sample_ids, method_version, memory_id, review_at) "
                "VALUES (gen_random_uuid(), :a, :tt, :f, :v, :lb, :lv, :na, :nb, :ma, :mb, :d, :cl, :ch, :pb, :pp, :k, CAST(:cf AS jsonb), "
                "CAST(:ids AS jsonb), :mv, CAST(:m AS uuid), :ra) "
                "ON CONFLICT (agent_key, task_type, feature, value) DO UPDATE SET label = EXCLUDED.label, level = EXCLUDED.level, "
                "n_a = EXCLUDED.n_a, n_b = EXCLUDED.n_b, mean_a = EXCLUDED.mean_a, mean_b = EXCLUDED.mean_b, diff = EXCLUDED.diff, "
                "ci_low = EXCLUDED.ci_low, ci_high = EXCLUDED.ci_high, p_better = EXCLUDED.p_better, p_perm = EXCLUDED.p_perm, "
                "k_tests = EXCLUDED.k_tests, confounders = EXCLUDED.confounders, sample_ids = EXCLUDED.sample_ids, "
                "method_version = EXCLUDED.method_version, memory_id = EXCLUDED.memory_id, review_at = EXCLUDED.review_at, updated_at = now()",
                {
                    "a": agent, "tt": tt, "f": f.feature, "v": f.value, "lb": label(f.feature, f.value), "lv": f.level,
                    "na": f.n_a, "nb": f.n_b, "ma": f.mean_a, "mb": f.mean_b, "d": f.diff,
                    "cl": f.ci[0] if f.ci else None, "ch": f.ci[1] if f.ci else None, "pb": f.p_better, "pp": f.p_perm, "k": f.k,
                    "cf": json.dumps(f.confounders, ensure_ascii=False), "ids": json.dumps(f.ids), "mv": ev.VERSION,
                    "m": str(memory_id) if memory_id else None, "ra": review_at,
                },
            )  # fmt: skip
    return out
