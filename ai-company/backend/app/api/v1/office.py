"""API Văn phòng 3D: cảnh văn phòng, họp giao ban, cài đặt giờ họp, đồng bộ dữ liệu website."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core import audit, db, security
from app.domain import store
from app.office import scene, standup, sync
from app.office import settings as office_settings

router = APIRouter(tags=["office"])
Owner = Depends(security.require_role("owner", "manager"))
Viewer = Depends(security.current_user)


def _rid(request: Request) -> str:
    return getattr(request.state, "request_id", "")


@router.get("/office/scene")
async def office_scene(conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Viewer) -> dict[str, Any]:
    return await scene.scene(conn)


@router.get("/office/standups")
async def standup_list(
    limit: int = Query(default=14, ge=1, le=60), conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Viewer
) -> list[dict[str, Any]]:
    return await standup.history(conn, limit)


@router.post("/office/standups", status_code=201)
async def standup_now(request: Request, conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Owner) -> dict[str, Any]:
    """Owner bấm "Họp ngay" (vd muốn xem giao ban trước giờ). Mỗi ngày vẫn chỉ một buổi."""
    return await standup.hold(conn, now=datetime.now(UTC), trigger="owner", actor=cur.actor, request_id=_rid(request))


@router.get("/office/settings")
async def get_office_settings(conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Viewer) -> office_settings.Office:
    return await office_settings.get(conn)


@router.put("/office/settings")
async def put_office_settings(
    body: office_settings.Office, request: Request, conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Owner
) -> office_settings.Office:
    old = await office_settings.get(conn)
    await store.put_setting(conn, "office", body, cur.actor)
    await audit.record(
        conn, cur.actor, "settings.office", "settings:office", {"from": old.model_dump(), "to": body.model_dump()}, request_id=_rid(request)
    )
    return body


@router.get("/sync")
async def sync_status(conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Viewer) -> dict[str, Any]:
    return {"jobs": await sync.status(conn), "history": await sync.history(conn)}


@router.post("/sync/{kind}/run", status_code=202)
async def sync_now(
    kind: str, request: Request, conn: AsyncConnection = Depends(db.get_db), cur: security.Current = Owner
) -> dict[str, Any]:
    """Xếp một lượt đồng bộ; worker chạy trong vài giây. Không gọi website trong request (giao dịch có audit)."""
    return await sync.request(conn, kind, cur.actor, _rid(request))
