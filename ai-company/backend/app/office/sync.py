"""Đồng bộ dữ liệu website tự động, có sổ ghi (DECISIONS lần 6: "tự đồng bộ dữ liệu, tôi chỉ thao tác trên trang quản trị").

Trước đây worker gọi đồng bộ theo bộ đếm trong bộ nhớ, không ghi lại kết quả: Owner không biết lần cuối đồng bộ lúc nào,
được bao nhiêu, lỗi gì; khởi động lại máy thì đếm lại từ đầu. Nay mỗi lượt là một dòng `sync_runs`:

- lịch: lượt gần nhất đã kết thúc cũ hơn `every_s` thì chạy (tính từ CSDL, nên tắt máy bật lại vẫn đúng nhịp);
- Owner bấm "Đồng bộ ngay" → dòng `queued` (có audit), worker nhận trong vài giây. Mỗi loại tối đa một lượt mở
  (chỉ mục `sync_runs_one_open`), bấm nhiều lần không chạy trùng;
- ghi sổ bằng **kết nối riêng commit ngay**; phần đồng bộ chạy trong giao dịch riêng, lỗi thì rollback phần đó, sổ vẫn còn;
- lượt `running` quá `STALE` (worker chết giữa chừng) được đóng là `failed` / `STALE`.

Không gọi website ở đây: dùng đúng các hàm hiện có (`learning.sources.sync_products`, `learning.feedback.import_website`),
vốn đi qua `app.integrations.website` (khóa theo phạm vi, chỉ đọc). Website chưa kết nối → `not_configured`, không đoán.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import audit, db
from app.core.errors import AppError
from app.core.ids import uuid7

log = logging.getLogger("aico.sync")
STALE = timedelta(minutes=15)
Kind = Literal["products", "feedback"]
COLS = "id, kind, trigger, status, requested_by, summary, error_code, created_at, started_at, finished_at"
REQUEST_SQL = (
    "INSERT INTO sync_runs(id, kind, trigger, status, requested_by) VALUES (:i, :k, 'owner', 'queued', :a) "  # noqa: S608 — COLS là hằng
    "ON CONFLICT (kind) WHERE status IN ('queued','running') DO NOTHING RETURNING " + COLS
)


@dataclass(frozen=True)
class Job:
    label: str
    every_s: int
    run: Callable[[AsyncConnection], Awaitable[dict[str, int]]]


async def _products(conn: AsyncConnection) -> dict[str, int]:
    from app.learning import sources

    return await sources.sync_products(conn)


async def _feedback(conn: AsyncConnection) -> dict[str, int]:
    from app.learning import feedback

    return await feedback.import_website(conn)


JOBS: dict[str, Job] = {
    "products": Job("Nhãn sản phẩm (website → kiến thức chung)", 3600, _products),
    "feedback": Job("Kết quả duyệt bản nháp AI (website → điểm + bài học)", 3600, _feedback),
}


async def request(conn: AsyncConnection, kind: str, actor: str, request_id: str | None = None) -> dict[str, Any]:
    """Owner bấm "Đồng bộ ngay". Đang có lượt chờ/chạy thì trả lượt đó (`already = True`)."""
    if kind not in JOBS:
        raise AppError("NOT_FOUND", "Không có loại đồng bộ này.", 404)
    row = await db.one(
        conn,
        REQUEST_SQL,
        {"i": uuid7(), "k": kind, "a": actor},
    )
    if row is None:
        open_ = await db.one(conn, f"SELECT {COLS} FROM sync_runs WHERE kind = :k AND status IN ('queued','running')", {"k": kind})  # noqa: S608
        return {**dict(open_ or {}), "already": True}
    await audit.record(conn, actor, "sync.requested", f"sync:{kind}", {"kind": kind}, request_id=request_id)
    return {**dict(row), "already": False}


async def _claim(kind: str, now: datetime) -> str | None:
    """Lấy lượt cần chạy: lượt Owner yêu cầu, hoặc tạo lượt theo lịch nếu đã tới nhịp. Commit ngay."""
    job = JOBS[kind]
    async with db.engine().begin() as c:
        await db.execute(
            c,
            "UPDATE sync_runs SET status = 'failed', error_code = 'STALE', finished_at = :n "
            "WHERE kind = :k AND status = 'running' AND started_at < :old",
            {"k": kind, "n": now, "old": now - STALE},
        )
        rid = await db.scalar(
            c,
            "UPDATE sync_runs SET status = 'running', started_at = :n WHERE id = "
            "(SELECT id FROM sync_runs WHERE kind = :k AND status = 'queued' ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING id",
            {"k": kind, "n": now},
        )
        if rid:
            return str(rid)
        last = await db.scalar(
            c,
            "SELECT max(coalesce(finished_at, created_at)) FROM sync_runs WHERE kind = :k AND error_code IS DISTINCT FROM 'STALE'",
            {"k": kind},
        )  # lượt chết giữa chừng không tính là đã chạy: chạy lại ngay
        if last and now - last < timedelta(seconds=job.every_s):
            return None
        rid = await db.scalar(
            c,
            "INSERT INTO sync_runs(id, kind, trigger, status, requested_by, started_at) VALUES (:i, :k, 'schedule', 'running', 'system:sync', :n) "
            "ON CONFLICT (kind) WHERE status IN ('queued','running') DO NOTHING RETURNING id",
            {"i": uuid7(), "k": kind, "n": now},
        )
        return str(rid) if rid else None


async def _finish(rid: str, status: str, summary: dict[str, Any], code: str | None) -> None:
    async with db.engine().begin() as c:
        await db.execute(
            c,
            "UPDATE sync_runs SET status = :s, summary = CAST(:j AS jsonb), error_code = :c, finished_at = now() WHERE id = :i",
            {"s": status, "j": json.dumps(summary), "c": code, "i": rid},
        )


async def run_one(kind: str, now: datetime | None = None) -> dict[str, Any] | None:
    """Chạy một lượt nếu tới lượt. Lỗi website không bao giờ ném ra ngoài (worker không được dừng)."""
    now = now or datetime.now(UTC)
    rid = await _claim(kind, now)
    if rid is None:
        return None
    status, code, out = "ok", None, {}
    try:
        async with db.engine().begin() as c:
            out = await JOBS[kind].run(c)
        if out.get("not_configured"):
            status, out = "not_configured", {}
    except AppError as e:
        status, code = "failed", e.code
    except Exception as e:  # noqa: BLE001 — mất mạng, website lỗi 5xx…: ghi mã, không lộ chi tiết
        status, code = "failed", type(e).__name__.upper()[:40]
    await _finish(rid, status, out, code)
    if status == "failed":
        log.warning("Đồng bộ %s lỗi %s", kind, code)
    return {"id": rid, "kind": kind, "status": status, "summary": out, "error_code": code}


async def tick(now: datetime | None = None) -> list[dict[str, Any]]:
    done = []
    for kind in JOBS:
        r = await run_one(kind, now)
        if r:
            done.append(r)
    return done


async def status(conn: AsyncConnection, now: datetime | None = None) -> list[dict[str, Any]]:
    """Mỗi loại đồng bộ: lượt gần nhất, lượt thành công gần nhất, lượt đang mở, lần chạy kế tiếp theo lịch."""
    now = now or datetime.now(UTC)
    out = []
    for kind, job in JOBS.items():
        last = await db.one(conn, f"SELECT {COLS} FROM sync_runs WHERE kind = :k ORDER BY created_at DESC LIMIT 1", {"k": kind})  # noqa: S608
        ok = await db.one(
            conn,
            f"SELECT {COLS} FROM sync_runs WHERE kind = :k AND status = 'ok' ORDER BY finished_at DESC LIMIT 1",  # noqa: S608
            {"k": kind},
        )
        open_ = await db.one(conn, f"SELECT {COLS} FROM sync_runs WHERE kind = :k AND status IN ('queued','running')", {"k": kind})  # noqa: S608
        ended = await db.scalar(
            conn, "SELECT max(finished_at) FROM sync_runs WHERE kind = :k AND error_code IS DISTINCT FROM 'STALE'", {"k": kind}
        )
        nxt = (ended + timedelta(seconds=job.every_s)) if ended else now
        out.append(
            {
                "kind": kind,
                "label": job.label,
                "every_s": job.every_s,
                "last": dict(last) if last else None,
                "last_ok": dict(ok) if ok else None,
                "open": dict(open_) if open_ else None,
                "next_at": max(nxt, now) if not open_ else None,
            }
        )
    return out


async def history(conn: AsyncConnection, limit: int = 30) -> list[dict[str, Any]]:
    rows = await db.all_(conn, f"SELECT {COLS} FROM sync_runs ORDER BY created_at DESC LIMIT :l", {"l": limit})  # noqa: S608
    return [dict(r) for r in rows]
