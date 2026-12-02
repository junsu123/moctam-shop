"""Worker agent: `python -m app.workers.agents`. Chạy task của các agent, phát Message Bus, lịch tự động, đối soát, đăng bài đến giờ.

- Nhận việc bằng lease (`engine.claim`), chạy đồ thị LangGraph (`graph.execute`), tối đa `AICO_WORKER_CONCURRENCY` việc song song.
- Đánh thức bằng Redis (`aico:tasks:wake`); mất Redis vẫn chạy nhờ quét bảng mỗi 3 giây.
- Một việc lỗi không làm chết worker; chết giữa chừng thì worker khác (hoặc chính nó sau khi bật lại) chạy tiếp từ checkpoint.
RAM: xem docs/progress/sprint-4.md (đo bằng `ps` khi chạy E2E).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import socket
import time

from app.content import publishing
from app.core import db
from app.core.config import get_settings
from app.core.logging import setup_logging
from app.evaluation import service as evaluation
from app.knowledge import brand  # noqa: F401 — duyệt giọng văn thương hiệu
from app.learning import feedback as learning_feedback
from app.learning import proposals as learning_proposals
from app.learning import scheduler as learning_scheduler
from app.learning import service as learning
from app.learning import sources as learning_sources
from app.tasks import bus, engine, graph, hooks, reconcile, scheduler  # noqa: F401 — hooks: đăng ký xử lý phê duyệt

log = logging.getLogger("aico.worker")
POLL_S = 3.0


def worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


_last_publish = 0.0
_last_phase = 0.0
_last_eval = 0.0
_last_products = 0.0
_last_feedback = 0.0
_last_learn = 0.0
_last_shadow = 0.0
PRODUCTS_EVERY_S = 3600  # nhãn sản phẩm website → kiến thức chung
FEEDBACK_EVERY_S = 3600  # nhân viên duyệt bản nháp AI trên website → điểm + ghi chú hướng dẫn
LEARN_EVERY_S = 600
SHADOW_EVERY_S = (
    60  # chạy bóng bộ não đề xuất trên việc thật vừa xong (mỗi lượt vài việc)  # Learning Scheduler: phiên học hằng đêm + sau thất bại
)
EVAL_EVERY_S = 15  # việc vừa xong được chấm trong vài chục giây; không có gì chờ thì không gọi model


async def housekeeping(force: bool = False) -> None:
    global _last_publish, _last_phase  # noqa: PLW0603
    await bus.dispatch()
    async with db.engine().begin() as c:
        await scheduler.tick(c)
        await engine.promote(c)
    now = time.monotonic()
    if force or now - _last_publish > 30:  # bài đến giờ đăng (lịch đăng theo phút)
        _last_publish = now
        try:
            await publishing.release_due()
        except Exception as e:  # noqa: BLE001 — lỗi xuất bản không được làm dừng việc của agent
            log.warning("Xuất bản lỗi %s", type(e).__name__)
    if force or now - _last_phase > 3600:
        _last_phase = now
        async with db.engine().begin() as c:
            await publishing.evaluate_phase(c)


async def claim(wid: str, n: int) -> list[dict[str, object]]:
    if n <= 0:
        return []
    async with db.engine().begin() as c:
        return await engine.claim(c, wid, n)


async def drain(wid: str | None = None, max_rounds: int = 50) -> int:
    """Chạy tuần tự tới khi không còn việc nào làm được ngay (dùng cho kiểm thử và lệnh `app.cli run-once`)."""
    wid = wid or worker_id()
    done = 0
    for _ in range(max_rounds):
        await housekeeping()
        ts = await claim(wid, 1)
        if not ts:
            await bus.dispatch()
            async with db.engine().begin() as c:
                await engine.promote(c)
            ts = await claim(wid, 1)
            if not ts:
                break
        for t in ts:
            await graph.execute(t, wid)
            done += 1
    return done


async def main() -> None:
    s = get_settings()
    setup_logging(s.log_level)
    wid = worker_id()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await graph.setup()
    from redis.asyncio import Redis

    r = Redis.from_url(s.redis_url)
    running: set[asyncio.Task[str]] = set()
    last_reconcile = 0.0
    log.info("Worker %s bắt đầu, chạy song song tối đa %d việc", wid, s.worker_concurrency)
    while not stop.is_set():
        try:
            await housekeeping()
            if time.monotonic() - last_reconcile > reconcile.EVERY_S:
                rep = await reconcile.run()
                last_reconcile = time.monotonic()
                if rep.requeued or rep.timed_out:
                    log.info("Đối soát: nhận lại %d, quá giờ %d", len(rep.requeued), len(rep.timed_out))
            global _last_eval, _last_products, _last_feedback, _last_learn, _last_shadow  # noqa: PLW0603
            if time.monotonic() - _last_eval > EVAL_EVERY_S:  # Evaluation Service + 5 cửa của Learning Engine
                _last_eval = time.monotonic()
                for name, fn in (("Chấm điểm", evaluation.run_pending), ("Duyệt kiến thức", learning.run_pending)):
                    try:  # lỗi của một bước định kỳ không được chặn việc nhận task bên dưới
                        await fn()
                    except Exception as e:  # noqa: BLE001
                        log.warning("%s lỗi %s %s", name, type(e).__name__, getattr(e, "code", ""))
            if time.monotonic() - _last_products > PRODUCTS_EVERY_S:
                _last_products = time.monotonic()
                try:
                    async with db.engine().begin() as c:
                        await learning_sources.sync_products(c)
                except Exception as e:  # noqa: BLE001 — website lỗi không được làm dừng worker
                    log.warning("Đồng bộ nhãn sản phẩm lỗi %s", type(e).__name__)
            if time.monotonic() - _last_feedback > FEEDBACK_EVERY_S:
                _last_feedback = time.monotonic()
                try:
                    async with db.engine().begin() as c:
                        await learning_feedback.import_website(c)
                except Exception as e:  # noqa: BLE001 — website lỗi không được làm dừng worker
                    log.warning("Nhập phản hồi website lỗi %s", type(e).__name__)
            if time.monotonic() - _last_learn > LEARN_EVERY_S:
                _last_learn = time.monotonic()
                try:
                    await learning_scheduler.tick()
                except Exception as e:  # noqa: BLE001
                    log.warning("Learning Scheduler lỗi %s", type(e).__name__)
            if time.monotonic() - _last_shadow > SHADOW_EVERY_S:
                _last_shadow = time.monotonic()
                try:
                    async with db.engine().begin() as c:
                        await learning_proposals.enqueue(c)
                    await learning_proposals.run_pending()
                except Exception as e:  # noqa: BLE001
                    log.warning("Chạy bóng lỗi %s", type(e).__name__)
            for t in await claim(wid, s.worker_concurrency - len(running)):
                job = asyncio.create_task(graph.execute(t, wid))
                running.add(job)
                job.add_done_callback(running.discard)
        except Exception as e:  # noqa: BLE001 — vòng lặp chính không được chết
            log.warning("Worker lỗi %s %s", type(e).__name__, getattr(e, "code", ""))
        with contextlib.suppress(Exception):
            await asyncio.wait_for(r.blpop(["aico:tasks:wake"], timeout=POLL_S), timeout=POLL_S + 1)
    log.info("Worker dừng, chờ %d việc đang chạy lưu checkpoint", len(running))
    if running:
        await asyncio.wait(running, timeout=30)
    await graph.close()
    await r.aclose()
    await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
