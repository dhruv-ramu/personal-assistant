"""`della` command line: process entry points and SSH-only admin commands."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from della.config import get_settings
from della.core.clock import SystemClock
from della.core.errors import AppError
from della.db import make_engine, make_session_factory, transaction
from della.domain.domains import DomainScope
from della.domain.tasks import Actor
from della.logs import configure_logging
from della.reminders.service import ReminderConfig


def _factory() -> sessionmaker[Session]:
    s = get_settings()
    return make_session_factory(make_engine(s.database_url.get_secret_value()))


def cmd_api(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run(
        "della.app:app_factory",
        factory=True,
        host=args.host,
        port=args.port,
        proxy_headers=True,
        forwarded_allow_ips=args.forwarded_allow_ips,
        log_config=None,
        access_log=False,
    )
    return 0


def cmd_worker(args: argparse.Namespace) -> int:
    from della.jobs.runner import worker_forever

    s = get_settings()
    configure_logging(s.log_level)
    worker_forever(_factory(), s, SystemClock().now, queue_name=args.queue)
    return 0


def cmd_scheduler(_: argparse.Namespace) -> int:
    from della.jobs.runner import scheduler_forever

    s = get_settings()
    configure_logging(s.log_level)
    scheduler_forever(_factory(), s, SystemClock().now)
    return 0


def cmd_migrate(_: argparse.Namespace) -> int:
    from alembic import command

    from della.migrations_info import alembic_config

    command.upgrade(alembic_config(get_settings().database_url.get_secret_value()), "head")
    print("migrations applied")
    return 0


def cmd_bootstrap(args: argparse.Namespace) -> int:
    from della.auth.pairing import bootstrap_owner, create_pairing_code

    settings, now = get_settings(), SystemClock().now()
    with transaction(_factory()) as s:
        bootstrap_owner(s, settings, now, display_name=args.name, timezone=args.timezone)
        code = create_pairing_code(s, settings, now)
    _print_code(code.code, code.expires_at.isoformat())
    return 0


def cmd_pairing_code(_: argparse.Namespace) -> int:
    from della.auth.pairing import create_pairing_code

    with transaction(_factory()) as s:
        code = create_pairing_code(s, get_settings(), SystemClock().now())
    _print_code(code.code, code.expires_at.isoformat())
    return 0


def _print_code(code: str, expires: str) -> None:
    pretty = f"{code[:4]}-{code[4:]}"
    print(
        f"\nOne-time pairing code: {pretty}\nExpires: {expires} (single use)\n"
        "Enter it in the Della app. Do not paste it into chats, tickets or reports.\n"
    )


def cmd_list_devices(_: argparse.Namespace) -> int:
    from della.models import Device

    with transaction(_factory()) as s:
        for d in s.scalars(select(Device).order_by(Device.created_at)):
            state = "revoked" if d.revoked_at else "active"
            print(f"{d.id}  {d.platform:6}  {state:8}  {d.friendly_name}")
    return 0


def cmd_revoke_device(args: argparse.Namespace) -> int:
    from della.audit import log as audit
    from della.auth.sessions import revoke_device_sessions
    from della.models import Device

    now = SystemClock().now()
    with transaction(_factory()) as s:
        d = s.get(Device, uuid.UUID(args.device_id))
        if d is None:
            print("no such device", file=sys.stderr)
            return 1
        d.revoked_at = d.revoked_at or now
        revoke_device_sessions(s, d.id, now, "admin_revoked")
        audit.record(
            s,
            now=now,
            action="device.revoke",
            result_code="ok",
            owner_id=d.user_id,
            actor_kind="admin_cli",
            source="cli",
            object_kind="device",
            object_id=d.id,
        )
    print("revoked")
    return 0


def cmd_domain_access(args: argparse.Namespace) -> int:
    from della.models import AccessGrant, Device, SecurityDomain

    now = SystemClock().now()
    with transaction(_factory()) as s:
        d = s.get(Device, uuid.UUID(args.device_id))
        dom = s.scalar(select(SecurityDomain).where(SecurityDomain.slug == args.domain))
        if d is None or dom is None:
            print("unknown device or domain", file=sys.stderr)
            return 1
        g = s.scalar(
            select(AccessGrant).where(
                AccessGrant.device_id == d.id, AccessGrant.domain_id == dom.id
            )
        )
        if args.action == "grant":
            if g is None:
                s.add(AccessGrant(device_id=d.id, domain_id=dom.id, granted_at=now))
            else:
                g.revoked_at = None
        elif g is not None:
            g.revoked_at = now
    print(f"{args.action} {args.domain} for {args.device_id}")
    return 0


def cmd_jobs(_: argparse.Namespace) -> int:
    from della.jobs import heartbeat, queue

    s_ = get_settings()
    now = SystemClock().now()
    with transaction(_factory()) as s:
        print(
            json.dumps(
                {
                    "jobs": queue.counts(s),
                    "late": queue.overdue_ready(s, now),
                    "heartbeats": heartbeat.status(s, now, s_.heartbeat_stale_seconds),
                },
                indent=2,
            )
        )
    return 0


def _dev_guard() -> None:
    if get_settings().env == "production":
        raise SystemExit("dev commands are disabled in production")


def _admin_actor(s: Session) -> tuple[Actor, DomainScope]:
    from della.auth.pairing import get_owner
    from della.models import SecurityDomain

    owner = get_owner(s)
    if owner is None:
        raise SystemExit("bootstrap the owner first")
    scope = DomainScope(
        {
            d.slug: d.id
            for d in s.scalars(select(SecurityDomain).where(SecurityDomain.owner_id == owner.id))
        }
    )
    return Actor("admin_cli", None, owner.id, owner.home_timezone), scope


def cmd_seed(_: argparse.Namespace) -> int:
    from della.domain.dates import NO_DUE, make_date_due, make_datetime_due
    from della.domain.tasks import create_task

    _dev_guard()
    settings, now = get_settings(), SystemClock().now()
    with transaction(_factory()) as s:
        actor, scope = _admin_actor(s)
        tz = actor.home_timezone
        samples = [
            ("[Sample] Finish draft", 3, make_datetime_due(now + timedelta(hours=6), tz)),
            ("[Sample] Review notes", 2, make_date_due((now + timedelta(days=1)).date(), tz)),
            ("[Sample] Plan week", 1, NO_DUE),
        ]
        for title, prio, due in samples:
            create_task(
                s,
                actor=actor,
                scope=scope,
                now=now,
                title=title,
                detail=None,
                priority=prio,
                due=due,
                domain="personal",
                source_kind="dev_seed",
                reminders=ReminderConfig.from_settings(settings),
            )
    print(f"seeded {len(samples)} synthetic [Sample] tasks")
    return 0


def cmd_inject_reminder(args: argparse.Namespace) -> int:
    from della.domain.dates import make_datetime_due
    from della.domain.tasks import create_task, reminders

    _dev_guard()
    settings, now = get_settings(), SystemClock().now()
    with transaction(_factory()) as s:
        actor, scope = _admin_actor(s)
        t = create_task(
            s,
            actor=actor,
            scope=scope,
            now=now,
            title="[Sample] Mock-sink reminder test",
            detail=None,
            priority=2,
            due=make_datetime_due(now + timedelta(seconds=args.seconds), actor.home_timezone),
            domain="personal",
            source_kind="dev_seed",
            reminders=ReminderConfig.from_settings(settings),
            reminder_policy="at_deadline",
        )
        print(json.dumps({"task_id": str(t.id), "reminders": reminders(s, t.id)}, indent=2))
    print("The worker will record it in the MOCK SINK; no device is notified.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="della")
    sub = p.add_subparsers(dest="cmd", required=True)
    api = sub.add_parser("api", help="run the HTTP API")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", type=int, default=8000)
    api.add_argument("--forwarded-allow-ips", default="127.0.0.1")
    api.set_defaults(fn=cmd_api)
    wk = sub.add_parser("worker", help="run a job worker")
    wk.add_argument(
        "--queue",
        choices=["default", "ai", "all"],
        default="default",
        help="default: reminders etc.; ai: model/media jobs; all: both (dev only)",
    )
    wk.set_defaults(fn=cmd_worker)
    sub.add_parser("scheduler", help="run the scheduler").set_defaults(fn=cmd_scheduler)
    sub.add_parser("migrate", help="apply database migrations").set_defaults(fn=cmd_migrate)

    admin = sub.add_parser("admin", help="owner administration (run on the server only)")
    asub = admin.add_subparsers(dest="admin_cmd", required=True)
    b = asub.add_parser("bootstrap-owner")
    b.add_argument("--name", default="Owner")
    b.add_argument("--timezone", default=get_settings().default_timezone)
    b.set_defaults(fn=cmd_bootstrap)
    asub.add_parser("pairing-code").set_defaults(fn=cmd_pairing_code)
    asub.add_parser("list-devices").set_defaults(fn=cmd_list_devices)
    r = asub.add_parser("revoke-device")
    r.add_argument("device_id")
    r.set_defaults(fn=cmd_revoke_device)
    da = asub.add_parser("domain-access")
    da.add_argument("action", choices=["grant", "revoke"])
    da.add_argument("device_id")
    da.add_argument("domain")
    da.set_defaults(fn=cmd_domain_access)
    asub.add_parser("jobs").set_defaults(fn=cmd_jobs)

    dev = sub.add_parser("dev", help="development-only helpers (refused in production)")
    dsub = dev.add_subparsers(dest="dev_cmd", required=True)
    dsub.add_parser("seed").set_defaults(fn=cmd_seed)
    ir = dsub.add_parser("inject-reminder")
    ir.add_argument("--seconds", type=int, default=10)
    ir.set_defaults(fn=cmd_inject_reminder)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.fn(args))
    except AppError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
