"""Tầng 1 của Evaluation Service: chấm TẤT ĐỊNH (đúng/sai bằng mã), không gọi model.

- Cổng chặn: tiêu chí thành công của việc + lỗi chặn của Content Gate (FAQ/blog). Trượt cổng → điểm cả việc = 0.
- Mục mềm theo loại việc (`rules.yaml`): độ dài, cấu trúc, giọng văn thương hiệu đã duyệt, bằng chứng kiểm chứng được,
  không bịa số liệu tìm kiếm khi chưa đọc Search Console.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import db
from app.memory.textnorm import fold
from app.tasks import checks

RULES_PATH = Path(__file__).with_name("rules.yaml")
SEARCH_NUM_RE = re.compile(r"\d[\d.,]*\s*(lượt tìm|luot tim|searches|search volume|lượt/tháng|luot/thang)", re.I)
MEM_RE = re.compile(r"(?:mem(?:ory)?[:_ ]?)?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.I)
TOOL_RE = re.compile(r"tool:([a-z_]+\.[a-z_]+)")


@cache
def rules() -> dict[str, Any]:
    data = yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def rubric_for(task_type: str) -> tuple[str, dict[str, Any]]:
    r = rules()["rubrics"]
    key = task_type if task_type in r else "default"
    return key, r[key]


@dataclass
class Det:
    score: float
    gate_failed: bool
    items: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"score": self.score, "gate_failed": self.gate_failed, "items": self.items}


async def verified_sources(conn: AsyncConnection, task_id: str, sources: list[Any]) -> tuple[int, int, list[str]]:
    """Đếm bằng chứng kiểm chứng được: `tool:<công cụ>.<hành động>` mà CHÍNH việc này đã chạy thành công, hoặc memory_id
    mà việc này đã truy hồi (memory_access_log). URL tính nửa điểm (có nguồn nhưng chưa đọc cách ly)."""
    tools = {
        f"{r['tool_id']}.{r['action']}"
        for r in await db.all_(
            conn, "SELECT tool_id, action FROM tool_invocations WHERE task_id = :t AND status = 'succeeded'", {"t": task_id}
        )
    }
    mems = {str(r["memory_id"]) for r in await db.all_(conn, "SELECT memory_id FROM memory_access_log WHERE task_id = :t", {"t": task_id})}
    ok, half, notes = 0, 0, []
    for s in sources:
        text = str(s)
        tm = TOOL_RE.search(text)
        mm = MEM_RE.search(text)
        if (tm and tm.group(1) in tools) or (mm and mm.group(1).lower() in mems):
            ok += 1
        elif text.startswith(("http://", "https://")):
            half += 1
        else:
            notes.append(text[:80])
    return ok, half, notes


async def deterministic(conn: AsyncConnection, t: dict[str, Any], brand_avoid: list[str]) -> Det:
    from app.content import gate as cg

    out = t["output_data"] or {}
    key, rb = rubric_for(t["task_type"])
    items: list[dict[str, Any]] = []
    problems, _manual = checks.check(out, list(t["success_criteria"] or []), t["input_data"])
    items.append({"key": "criteria", "gate": True, "ok": not problems, "desc": "Đạt tiêu chí thành công của việc", "detail": problems[:5]})
    if rb.get("content_gate") and out:
        cfg = await _gate_cfg(conn)
        cat = await _catalog(conn)
        r = cg.check(
            cfg, kind=t["task_type"], title=str(out.get("title", "")), body=str(out.get("body", "")),
            meta=str(out.get("meta_description") or ""), catalog=cat, product_ids=[out["product_id"]] if out.get("product_id") else None,
        )  # fmt: skip
        blocked = [b for b in r.blocked if not (cat is None and b.startswith("giá không khớp"))]  # chưa đọc được website: không phạt
        items.append(
            {"key": "content_gate", "gate": True, "ok": not blocked, "desc": "Qua lỗi chặn của Content Gate", "detail": blocked[:5]}
        )
    gate_failed = any(i["gate"] and not i["ok"] for i in items)
    soft: list[dict[str, Any]] = []
    for it in rb.get("items") or []:
        ok, detail = True, ""
        if "check" in it:
            p, _ = checks.check(out, [it["check"], *([it["also"]] if it.get("also") else [])], t["input_data"])
            ok, detail = not p, "; ".join(p)
        elif "brand" in it:
            text = fold(str(out.get(it["brand"]) or ""))
            hit = [w for w in brand_avoid if fold(w) and re.search(r"(?<![a-z0-9])" + re.escape(fold(w)) + r"(?![a-z0-9])", text)]
            ok, detail = not hit, ", ".join(hit)
        elif "evidence" in it:
            src = out.get(it["evidence"]) or []
            src = src if isinstance(src, list) else [src]
            good, half, bad = await verified_sources(conn, str(t["id"]), src)
            ratio = (good + 0.5 * half) / len(src) if src else 0.0
            ok, detail = ratio >= 0.5, f"{good} kiểm chứng được, {half} URL, {len(bad)} không kiểm được"
        elif it.get("no_search_numbers"):
            used_gsc = await db.scalar(
                conn,
                "SELECT EXISTS (SELECT 1 FROM tool_invocations WHERE task_id = :t AND tool_id = 'gsc' AND status = 'succeeded')",
                {"t": str(t["id"])},
            )
            m = SEARCH_NUM_RE.search(checks._text(out))
            ok, detail = bool(used_gsc) or m is None, m.group(0) if m else ""
        soft.append({"key": it["key"], "gate": False, "ok": ok, "desc": it["desc"], "detail": detail})
    items += soft
    score = 0.0 if gate_failed else (sum(1 for i in soft if i["ok"]) / len(soft) if soft else 1.0)
    return Det(round(score, 3), gate_failed, items)


async def _gate_cfg(conn: AsyncConnection) -> Any:
    from app.domain import store

    return await store.get_setting(conn, "content_gate")


async def _catalog(conn: AsyncConnection) -> dict[str, Any] | None:
    """Danh mục website để đối chiếu giá/nhãn. Bỏ danh sách bài đã đăng: bài đang chấm có thể đã lên website (không tính trùng)."""
    from app.core.errors import AppError
    from app.integrations import website

    try:
        cat = await website.catalog(conn)
    except AppError:
        return None
    return {**cat, "published_faqs": [], "published_blogs": []}
