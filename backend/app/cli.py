"""Command line: ``python -m app.cli <command>``.

* ``seed-demo [--history-days 28] [--reset]`` - demo organization, stores and history
* ``create-admin --email you@example.com [--name ...]`` - owner at organization scope
* ``export-openapi [path]`` - write the OpenAPI document (default ``../docs/openapi.json``)
* ``migrate`` - ``alembic upgrade head``
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from pathlib import Path

from app.config import BACKEND_ROOT, get_settings
from app.logging import SERVICE_CLI, configure_logging


async def _with_context(fn, *, needs_bus: bool = False):  # type: ignore[no-untyped-def]
    from app.context import build_context
    from app.services.bus import NullBus

    settings = get_settings()
    ctx = await build_context(settings, bus=None if needs_bus else NullBus())
    if settings.is_sqlite and settings.db_auto_create:
        await ctx.db.create_all(include_analytics=settings.analytics_backend == "sql")
    await ctx.storage.start()
    await ctx.analytics.start()
    try:
        return await fn(ctx)
    finally:
        await ctx.analytics.close()
        await ctx.storage.close()
        await ctx.db.dispose()


def cmd_seed_demo(args: argparse.Namespace) -> int:
    from app.seed.demo import seed_demo

    async def run(ctx):  # type: ignore[no-untyped-def]
        return await seed_demo(ctx, history_days=args.history_days, reset=args.reset, out=print)

    result = asyncio.run(_with_context(run))
    print(json.dumps({k: v for k, v in result.items() if k != "history"}, indent=2))
    print("demo users: owner@demo.local, area.manager@demo.local, manager.kemang@demo.local, manager.senopati@demo.local, hr@demo.local, analyst@demo.local, admin@demo.local")
    return 0


def cmd_create_admin(args: argparse.Namespace) -> int:
    from sqlalchemy import func, select

    from app.auth.provisioning import ensure_org
    from app.models import RoleAssignment, User

    async def run(ctx):  # type: ignore[no-untyped-def]
        email = args.email.strip().lower()
        async with ctx.db.session() as session:
            org = await ensure_org(session, ctx.settings.bootstrap_org_name)
            user = (await session.execute(select(User).where(func.lower(User.email) == email))).scalar_one_or_none()
            if user is None:
                user = User(id=uuid.uuid4(), email=email, name=args.name or email.split("@")[0], locale="id", is_active=True, invited=True, invited_by="cli")
                session.add(user)
            user.org_id = org.id
            user.is_active = True
            await session.flush()
            exists = (
                await session.execute(
                    select(RoleAssignment.id).where(
                        RoleAssignment.user_id == user.id, RoleAssignment.role == "owner", RoleAssignment.scope_type == "org", RoleAssignment.scope_id == org.id
                    )
                )
            ).first()
            if exists is None:
                session.add(RoleAssignment(id=uuid.uuid4(), user_id=user.id, role="owner", scope_type="org", scope_id=org.id))
            await session.commit()
            return org.name

    org_name = asyncio.run(_with_context(run))
    print(f"{args.email} is now owner of {org_name!r}")
    return 0


def cmd_export_openapi(args: argparse.Namespace) -> int:
    from app.main import create_app

    app = create_app()
    target = Path(args.path) if args.path else (BACKEND_ROOT.parent / "docs" / "openapi.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {target}")
    return 0


def cmd_migrate(args: argparse.Namespace) -> int:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    command.upgrade(cfg, args.revision)
    print(f"database upgraded to {args.revision}")
    return 0


def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    configure_logging(settings, SERVICE_CLI)
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="CCTV backend utilities")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("seed-demo", help="seed the demo organization, stores and synthetic history")
    p.add_argument("--history-days", type=int, default=28)
    p.add_argument("--reset", action="store_true", help="delete the demo organization first")
    p.set_defaults(fn=cmd_seed_demo)

    p = sub.add_parser("create-admin", help="create or promote an owner at organization scope")
    p.add_argument("--email", required=True)
    p.add_argument("--name")
    p.set_defaults(fn=cmd_create_admin)

    p = sub.add_parser("export-openapi", help="write the OpenAPI JSON document")
    p.add_argument("path", nargs="?")
    p.set_defaults(fn=cmd_export_openapi)

    p = sub.add_parser("migrate", help="apply database migrations (alembic upgrade)")
    p.add_argument("revision", nargs="?", default="head")
    p.set_defaults(fn=cmd_migrate)

    args = parser.parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    sys.exit(main())
