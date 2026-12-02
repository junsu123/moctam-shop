"""Knowledge Validator: 5 cửa (BRAIN_SPEC §7.2, SRS §5.5) cho một ứng viên kiến thức. Tất định, không gọi model.

ứng viên → [Nguồn] → [Trùng] → [Liên quan] → [Chính xác] → [Duyệt]
- Nguồn: độ tin của nguồn tốt nhất (Owner > website/chính thức > nội bộ > web chưa xác minh). Bằng chứng của agent chỉ tính khi
  kiểm chứng được (công cụ chính việc đó đã chạy, trí nhớ đã truy hồi). Không có nguồn nào → từ chối.
- Trùng: cùng nội dung (hash) hoặc gần giống (trigram ≥ `DUP_SIMILARITY`) với kiến thức đang hiệu lực cùng phạm vi → gộp bằng chứng.
- Liên quan: phạm vi tồn tại, độ dài hợp lý, không chứa SĐT/email.
- Chính xác: ≥ 2 nguồn độc lập HOẶC nguồn chính thức HOẶC Owner. Mâu thuẫn nhãn/giá/quy cách trên website → gắn cờ, không vào trí nhớ.
- Duyệt: tự động khi rủi ro thấp và điểm ≥ `AUTO_SCORE`. KHÔNG BAO GIỜ tự duyệt: quyền, chính sách, bảo mật, cấu hình, ngân sách,
  quy trình (procedural), khẳng định công dụng sức khỏe (LT-07) → Owner.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlparse

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import db
from app.memory import store as mem
from app.memory import textnorm

VERSION = "1.1.0"  # 1.1.0 (5b): bằng chứng `feedback:` (nhân viên duyệt trên website) và `review:` (người review việc)
DUP_SIMILARITY = 0.8  # pg_trgm trên văn bản đã bỏ dấu (BRAIN_SPEC ghi 0,92 cho tương đồng ngữ nghĩa bằng vector)
AUTO_SCORE = 0.7
TRUST_SCORE = {"owner": 1.0, "verified_external": 0.9, "internal": 0.7, "unverified_external": 0.4}
OFFICIAL = {"owner", "verified_external"}
NEVER_AUTO = [
    "quyền", "phân quyền", "cấp quyền", "chính sách", "bảo mật", "mật khẩu", "khóa api", "cấu hình", "hiến pháp", "quy tắc cốt lõi",
    "ngân sách", "đổi giá", "giảm giá", "khuyến mãi", "tự động duyệt", "bỏ qua duyệt",
]  # fmt: skip
Decision = Literal["accept", "review", "reject", "duplicate", "flagged"]


@dataclass
class Verdict:
    decision: Decision
    score: float
    risk: Literal["low", "medium", "high"]
    gates: dict[str, dict[str, Any]] = field(default_factory=dict)
    flags: list[str] = field(default_factory=list)
    dup_of: str | None = None
    supersedes: str | None = None
    trust: str = "internal"
    reason: str = ""


def _has(text: str, phrase: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(textnorm.fold(phrase)) + r"(?![a-z0-9])", text) is not None


async def sources_of(conn: AsyncConnection, c: dict[str, Any]) -> list[dict[str, Any]]:
    """Chuẩn hóa bằng chứng thành [{key, trust, verified}]. `key` dùng để đếm nguồn ĐỘC LẬP (cùng tên miền / cùng tài liệu = một)."""
    from app.evaluation import rubric

    raw = c["evidence"] or []
    task_id = None
    if c.get("source_message_id"):
        task_id = await db.scalar(conn, "SELECT task_id FROM agent_messages WHERE id = :m", {"m": c["source_message_id"]})
    out: list[dict[str, Any]] = []
    for e in raw if isinstance(raw, list) else [raw]:
        text = str(e.get("source") or e.get("url") or "") if isinstance(e, dict) else str(e)
        if not text:
            continue
        if text.startswith("source:"):
            src = await db.one(conn, "SELECT id, trust, url FROM research_sources WHERE id::text = :i", {"i": text[7:]})
            if src:
                out.append({"key": f"source:{src['id']}", "trust": src["trust"], "verified": True, "text": text})
            continue
        if text.startswith("feedback:"):  # nhân viên duyệt bản nháp trên website (Sprint 5b)
            if await db.scalar(conn, "SELECT 1 FROM website_feedback WHERE client_ref = :r AND note IS NOT NULL", {"r": text[9:]}):
                out.append({"key": text, "trust": "internal", "verified": True, "text": text})
            continue
        if text.startswith("review:"):  # review:<task_id>:<vòng>: người review góp ý
            tid, _, rnd = text[7:].rpartition(":")
            rv = await db.one(
                conn,
                "SELECT reviewer FROM task_reviews WHERE task_id::text = :t AND round = :r AND notes IS NOT NULL",
                {"t": tid, "r": int(rnd) if rnd.isdigit() else -1},
            )
            if rv:
                human = str(rv["reviewer"]).startswith("user:") or rv["reviewer"] == "owner"
                out.append({"key": text, "trust": "owner" if human else "internal", "verified": True, "text": text})
            continue
        if text in ("owner", "user:owner") or text.startswith("user:"):
            out.append({"key": "owner", "trust": "owner", "verified": True, "text": text})
            continue
        if text.startswith(("http://", "https://")):
            out.append({"key": urlparse(text).netloc.lower(), "trust": "unverified_external", "verified": False, "text": text})
            continue
        verified = False
        if task_id:
            good, _half, _bad = await rubric.verified_sources(conn, str(task_id), [text])
            verified = good > 0
        if verified and ("site.catalog" in text or "site.faq" in text):
            out.append({"key": "website", "trust": "verified_external", "verified": True, "text": text})
        elif verified:
            out.append({"key": text, "trust": "internal", "verified": True, "text": text})
    return out


async def _catalog(conn: AsyncConnection) -> dict[str, Any] | None:
    from app.core.errors import AppError
    from app.integrations import website

    try:
        return await website.catalog(conn)
    except AppError:
        return None


async def validate(conn: AsyncConnection, c: dict[str, Any]) -> Verdict:
    from app.content import gate as cg
    from app.domain import store

    claim = str(c["claim"])
    folded = textnorm.fold(f"{c['title']} {claim}")
    gates: dict[str, dict[str, Any]] = {}
    flags: list[str] = []

    # 1. Nguồn
    srcs = await sources_of(conn, c)
    if str(c.get("proposed_by", "")).startswith("user:"):
        srcs.append({"key": "owner", "trust": "owner", "verified": True, "text": c["proposed_by"]})
    best = max((TRUST_SCORE[s["trust"]] for s in srcs), default=0.0)
    trust = next((t for t, v in sorted(TRUST_SCORE.items(), key=lambda x: -x[1]) if v == best), "unverified_external")
    gates["source"] = {
        "ok": best >= 0.4,
        "score": best,
        "detail": f"{len(srcs)} nguồn dùng được" + ("" if srcs else ": không có nguồn kiểm chứng được"),
    }
    if not srcs:
        return Verdict("reject", 0.0, "low", gates, flags, trust=trust, reason="không có nguồn kiểm chứng được")

    # 2. Trùng (với kiến thức đang hiệu lực cùng phạm vi); cùng chủ đề mà khác nội dung = bản mới thay bản cũ
    scope = c["target_scope"]
    found = await mem.find_similar(conn, scope, str(c["title"]), claim, DUP_SIMILARITY)
    dup_id, dup_sim = found if found else (None, 0.0)
    gates["duplicate"] = {"ok": dup_id is None, "score": dup_sim, "detail": f"trùng mục {dup_id}" if dup_id else "không trùng"}
    supersedes = None
    if c.get("topic") and dup_id is None:
        old = await mem.find_by_topic(conn, scope, str(c["topic"]))
        supersedes = old["id"] if old else None

    # 3. Liên quan
    rel_problems = []
    if scope.startswith("agent:") and not await db.scalar(conn, "SELECT 1 FROM agents WHERE agent_key = :a", {"a": scope[6:]}):
        rel_problems.append(f"không có agent {scope[6:]}")
    if scope.startswith("dept:") and not await db.scalar(conn, "SELECT 1 FROM agents WHERE department = :d LIMIT 1", {"d": scope[5:]}):
        rel_problems.append(f"không có phòng {scope[5:]}")
    if not 10 <= len(claim) <= 4000:
        rel_problems.append("mệnh đề quá ngắn hoặc quá dài")
    if cg.PHONE_RE.search(claim) or cg.EMAIL_RE.search(claim):
        rel_problems.append("có số điện thoại hoặc email")
    gates["relevance"] = {
        "ok": not rel_problems,
        "score": 0.0 if rel_problems else 1.0,
        "detail": "; ".join(rel_problems) or "đúng phạm vi",
    }

    # 4. Chính xác: đủ nguồn + không mâu thuẫn dữ liệu sản phẩm của website
    independent = {s["key"] for s in srcs if s["verified"] or s["trust"] == "unverified_external"}
    official = any(s["trust"] in OFFICIAL for s in srcs)
    acc = 1.0 if official or len(independent) >= 2 else (0.5 if best >= 0.7 else 0.3)
    cat = await _catalog(conn)
    conflicts: list[str] = []
    health = False
    if cat:
        ids = [int(p["id"]) for p in cat.get("products") or [] if textnorm.fold(str(p.get("name", ""))) in folded]
        cfg = await store.get_setting(conn, "content_gate")
        r = cg.check(cfg, kind="faq", title=str(c["title"]), body=claim + " " + "." * 60, catalog=cat, product_ids=ids or None)  # type: ignore[arg-type]
        # chỉ đối chiếu giá/thành phần khi mệnh đề nêu tên sản phẩm: "đơn từ 500.000đ miễn phí ship" không phải giá sản phẩm
        conflicts = [b for b in r.blocked if b.startswith(("giá không khớp", "thành phần không khớp", "quy cách không có"))] if ids else []
        health = "sức khỏe" in r.topics or any(b.startswith("cụm rủi ro") for b in r.blocked)
    else:
        health = any(_has(folded, w) for w in ["chữa bệnh", "điều trị", "trị bệnh", "sức khỏe", "bệnh"])
    if conflicts:
        flags.append("product_conflict")
    if health:
        flags.append("health")
    gates["accuracy"] = {
        "ok": acc >= 1.0 and not conflicts,
        "score": 0.0 if conflicts else acc,
        "detail": "; ".join(conflicts) if conflicts else ("nguồn chính thức" if official else f"{len(independent)} nguồn độc lập"),
    }
    score = round(0.3 * best + 0.2 * gates["relevance"]["score"] + 0.5 * gates["accuracy"]["score"], 3)

    # 5. Duyệt
    never = [w for w in NEVER_AUTO if _has(folded, w)]
    if c.get("category") == "policy":
        never.append("loại chính sách")
    if c.get("kind") == "procedural":
        never.append("quy trình làm việc")
    if never:
        flags.append("owner_only")
    risk: Literal["low", "medium", "high"] = "high" if (never or health) else ("medium" if scope == "company" and not official else "low")
    gates["approval"] = {
        "ok": risk == "low" and score >= AUTO_SCORE,
        "score": score,
        "detail": ", ".join(never) or ("công dụng sức khỏe" if health else ""),
    }

    if conflicts:
        return Verdict(
            "flagged", score, risk, gates, flags, trust=trust, reason="mâu thuẫn dữ liệu sản phẩm trên website: " + "; ".join(conflicts)
        )
    if rel_problems:
        return Verdict("reject", score, risk, gates, flags, trust=trust, reason="; ".join(rel_problems))
    if dup_id is not None:
        return Verdict("duplicate", score, risk, gates, flags, dup_of=dup_id, trust=trust, reason="trùng kiến thức đã có: gộp bằng chứng")
    if gates["approval"]["ok"]:
        return Verdict(
            "accept",
            score,
            risk,
            gates,
            flags,
            supersedes=str(supersedes) if supersedes else None,
            trust=trust,
            reason="đủ 5 cửa, rủi ro thấp",
        )
    why = "chạm " + ", ".join(never) if never else ("nói về sức khỏe" if health else f"điểm {score:.2f} < {AUTO_SCORE} hoặc rủi ro {risk}")
    return Verdict("review", score, risk, gates, flags, supersedes=str(supersedes) if supersedes else None, trust=trust, reason=why)
