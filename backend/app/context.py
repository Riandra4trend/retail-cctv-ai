"""Process-wide service container shared by the API and the worker."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app.config import Settings

if TYPE_CHECKING:
    from app.auth.tokens import TokenVerifier
    from app.db import Database
    from app.llm.gateway import LLMGateway
    from app.services.analytics.base import AnalyticsStore
    from app.services.bus import Bus
    from app.services.edge_commands import EdgeCommandClient
    from app.services.edge_config import ConfigNotifier
    from app.services.live import LiveRelay
    from app.services.live_state import LiveStateCache
    from app.services.media_tokens import MediaSigner
    from app.services.storage import Storage
    from app.services.ws_hub import RealtimeHub

log = logging.getLogger(__name__)


@dataclass
class AppContext:
    settings: Settings
    db: Database
    storage: Storage
    analytics: AnalyticsStore
    bus: Bus
    verifier: TokenVerifier
    media: MediaSigner
    commands: EdgeCommandClient
    config_notifier: ConfigNotifier
    live_state: LiveStateCache
    hub: RealtimeHub
    live: LiveRelay
    llm: LLMGateway
    dispatcher_wakeup: asyncio.Event = field(default_factory=asyncio.Event)
    background: list[asyncio.Task[Any]] = field(default_factory=list)
    extras: dict[str, Any] = field(default_factory=dict)

    def wake_dispatcher(self) -> None:
        self.dispatcher_wakeup.set()

    def spawn(self, coro: Any, name: str) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro, name=name)
        self.background.append(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task[Any]) -> None:
        if task in self.background:
            self.background.remove(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("background task %s crashed", task.get_name(), exc_info=task.exception())


async def build_context(settings: Settings, *, bus: Bus | None = None, db_url: str | None = None) -> AppContext:
    """Create (but do not start) every shared service."""
    from app.auth.tokens import create_verifier
    from app.db import Database
    from app.llm.gateway import LLMGateway
    from app.services.analytics import create_analytics_store
    from app.services.bus import NatsBus, NullBus
    from app.services.edge_commands import EdgeCommandClient
    from app.services.edge_config import ConfigNotifier
    from app.services.live import LiveRelay
    from app.services.live_state import LiveStateCache
    from app.services.media_tokens import MediaSigner
    from app.services.storage import create_storage
    from app.services.ws_hub import RealtimeHub

    db = Database(settings, db_url)
    if bus is None:
        if settings.nats_url:
            bus = NatsBus(
                settings.nats_url,
                user=settings.nats_user,
                password=settings.nats_password.get_secret_value() if settings.nats_password else None,
                token=settings.nats_token.get_secret_value() if settings.nats_token else None,
                connect_timeout=settings.nats_connect_timeout_seconds,
            )
        else:
            bus = NullBus()
    commands = EdgeCommandClient(bus, settings)
    ctx = AppContext(
        settings=settings,
        db=db,
        storage=create_storage(settings),
        analytics=create_analytics_store(settings, db),
        bus=bus,
        verifier=create_verifier(settings),
        media=MediaSigner(settings),
        commands=commands,
        config_notifier=None,  # type: ignore[arg-type]
        live_state=LiveStateCache(),
        hub=None,  # type: ignore[arg-type]
        live=None,  # type: ignore[arg-type]
        llm=None,  # type: ignore[arg-type]
    )
    ctx.config_notifier = ConfigNotifier(ctx)
    ctx.hub = RealtimeHub(ctx)
    ctx.live = LiveRelay(ctx)
    ctx.llm = LLMGateway(settings, db)
    return ctx
