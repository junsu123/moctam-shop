"""Lệnh quản trị chạy trong container: `python -m app.cli setup-token` | `verify-audit` | `sync-brains` | `embed-memories`
| `connect-website --file <json>` (nối website chạy thử của `docker-compose.yml` ở thư mục gốc)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from app.core import audit, db


async def _setup_token() -> int:
    from app.api.v1.auth import SETUP_TTL, issue_setup_token

    async with db.engine().begin() as conn:
        code = await issue_setup_token(conn)
    await db.dispose()
    if code is None:
        print("Đã có tài khoản Owner. Không cần mã thiết lập.")
        return 1
    print(f"Mã thiết lập: {code}  (dùng một lần, hết hạn sau {int(SETUP_TTL.total_seconds() // 60)} phút)")
    print("Mở http://127.0.0.1:3000/thiet-lap và nhập mã này.")
    return 0


async def _verify_audit() -> int:
    async with db.engine().connect() as conn:
        rep = await audit.verify_chain(conn)
    await db.dispose()
    if rep.ok:
        print(f"Nhật ký kiểm toán nguyên vẹn ({rep.checked} dòng).")
        return 0
    print(f"CẢNH BÁO: nhật ký bị sửa từ dòng #{rep.first_bad_id}.")
    return 2


async def _sync_brains() -> int:
    from app.brain import registry
    from app.core.config import get_settings
    from app.core.errors import AppError
    from app.knowledge import brand
    from app.tools.gateway import sync_registry

    root = get_settings().brains_dir
    async with db.engine().begin() as conn:
        n = await sync_registry(conn)
        items = await registry.sync_all(conn, root, "system:startup")
    async with db.engine().begin() as conn:
        try:
            bv = await brand.propose(conn, "system:startup")
            bv_text = f"giọng văn thương hiệu {bv['version']}: " + ("đã duyệt" if bv["status"] == "approved" else "chờ Owner duyệt")
        except AppError as e:
            bv_text = f"giọng văn thương hiệu: lỗi {e.code}"
    await db.dispose()
    print(f"Công cụ: {n}. Bộ não ({root}):")
    for i in items:
        print(f"  {i.agent_key:<20} {i.status:<12} {i.detail}")
    print(f"  {bv_text}")
    return 1 if any(i.status == "error" for i in items) else 0


async def _embed_memories() -> int:
    from app.memory.embedding import embed_pending

    async with db.engine().begin() as conn:
        rep = await embed_pending(conn, limit=10_000)
    await db.dispose()
    print(f"Nhúng trí nhớ: {rep.status}, đã nhúng {rep.embedded}, còn {rep.remaining} ({rep.model or 'chưa có model'}). {rep.detail}")
    return 0 if rep.status in ("done", "not_configured") else 1


LOCAL_ACTOR = "system:local-website"


async def _connect_website(path: Path, raw: str | None) -> int:
    """Nối với website chạy thử trên máy (tệp khóa do `web/docker/setup.php` tạo). Chỉ ghi khi chưa nối website nào hoặc
    đang nối đúng website chạy thử này; Owner đã nối website thật (vd Hostinger) thì giữ nguyên."""
    from app.domain import store
    from app.integrations import website

    if raw is None:
        print(f"Không có website chạy thử ({path}): bỏ qua.")
        return 0
    try:
        data = json.loads(raw)
        target = store.Website(base_url=str(data["base_url"]).rstrip("/"))
        keys = {kind: str(data[f"{kind}_key"]) for kind in website.KEYS}
    except (ValueError, KeyError, TypeError) as e:
        print(f"Tệp khóa website hỏng ({path}): {type(e).__name__}.")
        return 1
    if not target.base_url or any(len(k) < 20 for k in keys.values()):
        print(f"Tệp khóa website thiếu địa chỉ hoặc khóa ({path}).")
        return 1
    async with db.engine().begin() as conn:
        cur = await store.get_setting(conn, "website")
        assert isinstance(cur, store.Website)
        if cur.base_url and cur.base_url != target.base_url:
            print(f"Đang nối website {cur.base_url}: giữ nguyên, không đổi sang website chạy thử.")
            await db.dispose()
            return 0
        changed = []
        if cur.base_url != target.base_url:
            await store.put_setting(conn, "website", target, LOCAL_ACTOR)
            changed.append("địa chỉ")
        for kind, name in website.KEYS.items():
            if await store.get_secret(conn, name) != keys[kind]:
                await store.put_secret(conn, name, keys[kind], LOCAL_ACTOR)
                changed.append(f"khóa {kind}")
        if changed:
            await audit.record(
                conn, LOCAL_ACTOR, "website.local_connected", "settings:website", {"base_url": target.base_url, "changed": changed}
            )
    await db.dispose()
    print(f"Website chạy thử {target.base_url}: " + (f"đã cập nhật {', '.join(changed)}." if changed else "đã nối sẵn."))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.cli")
    p.add_argument("command", choices=["setup-token", "verify-audit", "sync-brains", "embed-memories", "connect-website"])
    p.add_argument("--file", help="connect-website: tệp JSON khóa website (mặc định /handoff/website.json)")
    a = p.parse_args(argv)
    if a.command == "connect-website":
        path = Path(a.file or "/handoff/website.json")
        return asyncio.run(_connect_website(path, path.read_text(encoding="utf-8") if path.is_file() else None))
    run = {"setup-token": _setup_token, "verify-audit": _verify_audit, "sync-brains": _sync_brains, "embed-memories": _embed_memories}[
        a.command
    ]
    return asyncio.run(run())


if __name__ == "__main__":
    sys.exit(main())
