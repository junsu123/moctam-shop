"""Memory Manager: gom trải nghiệm cũ (BRAIN_SPEC §6 bảng trí nhớ: episodic giữ 12 tháng, sau 90 ngày gom và tóm tắt).

Trải nghiệm episodic quá 90 ngày được gom theo (loại việc, tháng): nhóm từ 3 mục trở lên thành MỘT bản tóm tắt trong
vùng nhớ riêng của agent. Bản gốc chuyển `retired` (không truy hồi nữa, vẫn lưu để tra lại).

Không dùng LLM, không làm mất bài học: góp ý/bài học (`metadata.guidance`) được giữ NGUYÊN VĂN trong bản tóm tắt, và các
kiểm tra tất định đi kèm (`metadata.checks`, AC-BRAIN-01) được gộp sang bản tóm tắt, nên lần truy hồi sau vẫn áp dụng.
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncConnection

AFTER_DAYS = 90
MIN_GROUP = 3
KEEP_GUIDANCE = 12
TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def summarize(task_type: str, period: str, items: list[dict[str, Any]]) -> tuple[str, str, dict[str, Any]]:
    """(tiêu đề, nội dung, metadata) của bản tóm tắt một nhóm."""
    yyyy, mm = period.split("-")
    cnt = {"success": 0, "failure": 0, "partial": 0}
    for e in items:
        if e["outcome"] in cnt:
            cnt[e["outcome"]] += 1
    cost = sum(float(e["cost_usd"] or 0) for e in items)
    guidance = [e for e in items if (e["metadata"] or {}).get("guidance")]
    checks: list[dict[str, Any]] = []
    seen: set[str] = set()
    for e in items:
        for ck in (e["metadata"] or {}).get("checks") or []:
            k = json.dumps(ck, sort_keys=True, ensure_ascii=False)
            if isinstance(ck, dict) and k not in seen:
                seen.add(k)
                checks.append(ck)
    lines = [
        f"Tóm tắt {len(items)} trải nghiệm «{task_type}» tháng {mm}/{yyyy}: {cnt['success']} xong, {cnt['failure']} không đạt, "
        f"{cnt['partial']} một phần; chi phí {cost:.2f} USD."
    ]
    if guidance:
        lines.append("Góp ý và bài học (giữ nguyên văn):")
        lines += [f"- {e['content'][:600]}" for e in guidance[:KEEP_GUIDANCE]]
        if len(guidance) > KEEP_GUIDANCE:
            lines.append(f"- … và {len(guidance) - KEEP_GUIDANCE} góp ý khác (xem các trải nghiệm gốc).")
    others = [e["title"] for e in items if e not in guidance]
    if others:
        lines.append("Các việc khác: " + "; ".join(t[:80] for t in others[:15]) + (" …" if len(others) > 15 else ""))
    meta = {"guidance": bool(guidance), "checks": checks, "period": period, "task_type": task_type, "counts": cnt}
    return f"Tóm tắt trải nghiệm «{task_type}» {mm}/{yyyy} ({len(items)} việc)"[:200], "\n".join(lines), meta


async def consolidate_agent(conn: AsyncConnection, agent: str) -> dict[str, int]:
    from app.memory import store as mem

    eps = await mem.old_episodes(conn, agent, AFTER_DAYS)
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for e in eps:
        groups[(e["task_type"] or "khác", e["created_at"].astimezone(TZ).strftime("%Y-%m"))].append(e)
    out = {"old": len(eps), "summaries": 0, "consolidated": 0}
    for (tt, period), items in sorted(groups.items()):
        if len(items) < MIN_GROUP:
            continue
        title, content, meta = summarize(tt, period, items)
        await mem.consolidate_episodes(
            conn, agent, [str(e["id"]) for e in items], title=title, content=content, task_type=tt, metadata=meta
        )
        out["summaries"] += 1
        out["consolidated"] += len(items)
    return out
