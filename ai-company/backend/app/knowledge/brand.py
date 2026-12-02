"""Giọng văn thương hiệu (DECISIONS Q-O3): Claude soạn bản nháp `brains/_shared/brand_voice.yaml`, Owner duyệt MỘT lần.

- `propose`: đọc tệp; chưa có bản đã duyệt cùng nội dung thì tạo yêu cầu duyệt (hàng chờ Phê duyệt, nút trên Telegram).
  Gọi khi đồng bộ bộ não (lệnh `sync-brains` lúc khởi động, nút "Đọc lại thư mục bộ não") hoặc API.
- Owner duyệt → cài đặt `brand_voice` (bản đang áp dụng) + kiến thức chung (company, `category: brand`, thay bản cũ).
- Dùng ở: prompt của người viết (`prompt_lines`), rubric của Evaluation (`avoid_phrases`). Chưa duyệt thì không áp dụng.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import audit
from app.core.errors import AppError
from app.domain import approvals, store


class Example(BaseModel):
    before: str
    after: str
    why: str = ""


class Prefer(BaseModel):
    instead_of: str
    use: str


class BrandVoice(BaseModel):
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    title: str
    summary: str
    personality: list[str] = Field(min_length=1)
    address: dict[str, str]
    rhythm: list[str] = Field(default_factory=list)
    do: list[str] = Field(default_factory=list)
    dont: list[str] = Field(default_factory=list)
    avoid_phrases: list[str] = Field(default_factory=list, max_length=300)
    prefer: list[Prefer] = Field(default_factory=list)
    channels: dict[str, str] = Field(default_factory=dict)
    examples: list[Example] = Field(default_factory=list)


class BrandState(BaseModel):
    """Cài đặt `brand_voice`: bản Owner đã duyệt (None = chưa duyệt bản nào)."""

    approved: BrandVoice | None = None
    digest: str | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    memory_id: str | None = None


store.register("brand_voice", BrandState)
ADDRESS = {"self": "Xưởng tự xưng", "customer": "Gọi khách", "note": "Lưu ý"}
CHANNEL = {"faq": "FAQ trên website", "blog": "Blog trên website", "facebook": "Facebook", "zalo": "Zalo"}
SUBJECT = "brand_voice"


def path() -> Path:
    from app.core.config import get_settings

    return Path(get_settings().brains_dir) / "_shared" / "brand_voice.yaml"


def load(p: Path | None = None) -> BrandVoice:
    p = p or path()
    if not p.exists():
        raise AppError("BRAND_VOICE_MISSING", f"Chưa có tệp giọng văn thương hiệu ({p.name}).", 404)
    try:
        return BrandVoice.model_validate(yaml.safe_load(p.read_text(encoding="utf-8")))
    except (yaml.YAMLError, ValidationError) as e:
        raise AppError("BRAND_VOICE_INVALID", f"Tệp giọng văn thương hiệu sai định dạng: {str(e)[:300]}", 422) from e


def render(v: BrandVoice) -> str:
    """Bản đọc được cho Owner (trang Phê duyệt) và cho trí nhớ chung."""
    out = [f"# {v.title} (phiên bản {v.version})", "", v.summary, "", "## Tính cách", *[f"- {x}" for x in v.personality]]
    out += ["", "## Xưng hô", *[f"- {ADDRESS.get(k, k)}: {x}" for k, x in v.address.items()]]
    for title, items in (("## Nhịp câu", v.rhythm), ("## Nên", v.do), ("## Không", v.dont)):
        if items:
            out += ["", title, *[f"- {x}" for x in items]]
    if v.avoid_phrases:
        out += ["", "## Từ ngữ không dùng", ", ".join(v.avoid_phrases)]
    if v.prefer:
        out += ["", "## Thay bằng", *[f'- Thay "{p.instead_of}" bằng: {p.use}' for p in v.prefer]]
    if v.channels:
        out += ["", "## Theo kênh", *[f"- {CHANNEL.get(k, k)}: {x}" for k, x in v.channels.items()]]
    for i, e in enumerate(v.examples, 1):
        out += ["", f"## Ví dụ {i}", f"Trước: {e.before}", f"Sau: {e.after}", *([f"Vì sao: {e.why}"] if e.why else [])]
    return "\n".join(out)


def prompt_lines(v: BrandVoice) -> list[str]:
    """Phần ngắn đưa vào prompt hệ thống của người viết (không đưa cả tài liệu để tiết kiệm token)."""
    return [
        f"Giọng văn thương hiệu (Owner đã duyệt, bản {v.version}): {v.summary}",
        "Xưng hô: " + "; ".join(f"{ADDRESS.get(k, k)}: {x}" for k, x in v.address.items()),
        *[f"- {x}" for x in (v.rhythm + v.do + v.dont)[:16]],
        "Không dùng các từ: " + ", ".join(v.avoid_phrases[:40]) if v.avoid_phrases else "",
    ]


async def state(conn: AsyncConnection) -> BrandState:
    s = await store.get_setting(conn, "brand_voice")
    assert isinstance(s, BrandState)
    return s


async def approved(conn: AsyncConnection) -> BrandVoice | None:
    return (await state(conn)).approved


async def propose(conn: AsyncConnection, actor: str, p: Path | None = None) -> dict[str, Any]:
    """Đưa bản trong tệp vào hàng chờ duyệt (nếu khác bản đã duyệt). Trả trạng thái để hiển thị."""
    v = load(p)
    voice = v.model_dump()
    dg = approvals.digest(voice)
    st = await state(conn)
    if st.digest == dg:
        return {"status": "approved", "version": v.version}
    a = await approvals.create(
        conn,
        subject_type=SUBJECT,
        subject_id=f"{SUBJECT}:{v.version}",
        action="knowledge.brand_voice",
        title=f"Giọng văn thương hiệu {v.version} do Claude soạn",
        summary="Đọc toàn bộ bên dưới. Duyệt thì mọi bài AI viết từ nay theo giọng văn này và bị chấm điểm theo nó. "
        "Muốn sửa: từ chối kèm góp ý, Claude soạn bản mới.",
        payload={"version": v.version, "voice": voice, "document": render(v)},
        risk="medium",
        requested_by=actor,
        ttl_hours=24 * 14,
    )
    return {"status": "pending", "version": v.version, "approval_id": str(a["id"])}


async def _on_approve(conn: AsyncConnection, appr: dict[str, Any], actor: str) -> None:
    from app.memory import store as mem

    v = BrandVoice.model_validate(appr["payload"]["voice"])
    old = await state(conn)
    mid, _new = await mem.add_knowledge(
        conn,
        principal=actor,
        scope="company",
        type_="semantic",
        title=f"{v.title} (Owner đã duyệt, bản {v.version})",
        content=render(v),
        trust="owner",
        confidence=1.0,
        metadata={"category": "brand", "version": v.version},
        source_ref=f"approval:{appr['id']}",
        topic="brand_voice",
        supersedes=old.memory_id,
    )
    new = BrandState(approved=v, digest=approvals.digest(v.model_dump()), approved_by=actor, approved_at=datetime.now(UTC), memory_id=mid)
    await store.put_setting(conn, "brand_voice", new, actor)
    await audit.record(conn, actor, "brand_voice.approved", f"brand_voice:{v.version}", {"memory_id": mid})


approvals.ON_APPROVE.setdefault(SUBJECT, _on_approve)
# Từ chối: góp ý nằm ở decision_note của yêu cầu duyệt; bản đang áp dụng (nếu có) giữ nguyên, không cần xử lý thêm.
