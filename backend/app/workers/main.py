"""Worker process (``python -m app.workers.main``).

Runs the JetStream ingest consumer, the alert dispatcher and the scheduler (summaries every
15 min, retention daily, stale-edge detection every 60 s, export cleanup hourly). The same
components run inside the API when ``CCTV_RUN_WORKERS_IN_API=true`` (single-process setups).
"""

from __future__ import annotations

import asyncio
import logging
import signal
from typing import TYPE_CHECKING, Any

from app.config import get_settings
from app.logging import SERVICE_WORKER, configure_logging

from . import jobs
from .ingest_consumer import IngestConsumer

if TYPE_CHECKING:
    from app.context import AppContext

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, ctx: AppContext, *, consume: bool = True, schedule: bool = True) -> None:
        self.ctx = ctx
        self.consume = consume
        self.schedule = schedule
        self.stop_event = asyncio.Event()
        self.tasks: list[asyncio.Task[Any]] = []
        self.scheduler: Any = None
        self.dispatcher: Any = None

    async def start(self) -> None:
        from app.services.alerts.dispatcher import AlertDispatcher

        self.dispatcher = AlertDispatcher(self.ctx)
        self.ctx.extras["dispatcher"] = self.dispatcher
        self.tasks.append(asyncio.create_task(self.dispatcher.run_forever(self.stop_event), name="alert-dispatcher"))
        if self.consume:
            self.tasks.append(asyncio.create_task(IngestConsumer(self.ctx).run(self.stop_event), name="ingest-consumer"))
        if self.schedule:
            self._start_scheduler()
        log.info("worker started (consumer=%s, scheduler=%s)", self.consume, self.schedule)

    def _start_scheduler(self) -> None:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler

        s = self.ctx.settings
        sched = AsyncIOScheduler(timezone="UTC", job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 300})
        sched.add_job(self._guard(jobs.mark_stale_edges), "interval", seconds=s.stale_edge_check_seconds, id="stale-edges")
        sched.add_job(self._guard(jobs.run_summaries), "interval", minutes=s.summary_check_minutes, id="summaries")
        # 02:30 WIB (19:30 UTC): after closing time for the default Asia/Jakarta stores.
        sched.add_job(self._guard(jobs.run_retention), "cron", hour=19, minute=30, id="retention")
        sched.add_job(self._guard(jobs.cleanup_exports), "interval", hours=1, id="export-cleanup")
        sched.start()
        self.scheduler = sched

    def _guard(self, fn: Any) -> Any:
        async def runner() -> None:
            try:
                await fn(self.ctx)
            except Exception:
                log.exception("scheduled job %s failed", getattr(fn, "__name__", fn))

        runner.__name__ = getattr(fn, "__name__", "job")
        return runner

    async def stop(self) -> None:
        self.stop_event.set()
        if self.scheduler is not None:
            self.scheduler.shutdown(wait=False)
        for task in self.tasks:
            task.cancel()
        for task in self.tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        if self.dispatcher is not None:
            await self.dispatcher.close()
            self.ctx.extras.pop("dispatcher", None)
        log.info("worker stopped")


async def amain() -> None:
    from app.context import build_context
    from app.main import start_context, stop_context

    settings = get_settings()
    configure_logging(settings, SERVICE_WORKER)
    problems = settings.production_problems()
    if problems:
        raise SystemExit("refusing to start: " + "; ".join(problems))
    ctx = await build_context(settings)
    await start_context(ctx, run_workers=False, dashboards=False)
    worker = Worker(ctx)
    await worker.start()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):  # Windows
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
    try:
        await stop.wait()
    finally:
        await worker.stop()
        await stop_context(ctx)


def main() -> None:
    asyncio.run(amain())


if __name__ == "__main__":
    main()
