"""Operator commands. Run from apps/backend: `uv run python -m app.cli --help`."""

import argparse
import asyncio
import getpass
import os
import sys
import uuid
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import Session

from app.ai import verify_provider as vp
from app.ai.providers.registry import ProviderRegistry
from app.api.deps import get_catalog
from app.core.config import get_settings
from app.database.access import APP_ROLE, give_access
from app.database.session import get_engine
from app.demo import DEMO_EMAIL, DEMO_EVENT, seed_demo, simulate_event
from app.modules.audit import service as audit
from app.modules.events import queue
from app.modules.push.webpush import new_private_key
from app.modules.users.service import UserExistsError, create_initial_user

PASSWORD_ENV = "CIELITH_BOOTSTRAP_PASSWORD"  # noqa: S105 - env var name, not a secret


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    env_value = os.environ.get(PASSWORD_ENV)
    if env_value:
        return env_value
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Repeat password: "):
        raise ValueError("Passwords do not match.")
    return password


def _create_user(args: argparse.Namespace) -> int:
    try:
        password = _read_password(args.password_stdin)
        with Session(get_engine()) as db:
            user = create_initial_user(
                db, email=args.email, password=password, display_name=args.name
            )
            db.commit()
            # Read while the session is open: commit expires the instance.
            created = f"Created user {user.email} ({user.id})."
    except UserExistsError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(created)
    return 0


def _eur(value: str) -> Decimal:
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError(f"not an amount: {value!r}") from exc
    if not amount.is_finite():
        raise argparse.ArgumentTypeError(f"not an amount: {value!r}")
    return amount


def _confirm(prompt: str) -> bool:
    try:
        return input(prompt).strip() == vp.CONFIRM_WORD
    except EOFError:
        return False


def _verify_provider(args: argparse.Namespace) -> int:
    settings = get_settings()
    options = vp.Options(
        provider=args.provider or settings.ai_default_provider,
        models=args.model or [],
        execute=args.execute,
        yes=args.yes,
        max_cost_eur=args.max_cost_eur,
        report=args.report,
    )
    try:
        vp.check_options(options, os.environ, sys.stdin.isatty())
    except vp.UsageError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    def now() -> datetime:
        return datetime.now(UTC)

    # No retries: one call is at most one billed request.
    registry = ProviderRegistry(settings, max_retries=0)
    report, code = asyncio.run(
        vp.run(
            options,
            load_catalog=lambda: get_catalog(settings),
            get_provider=registry.get,
            confirm=_confirm,
            now=now,
            request_timeout_seconds=float(settings.ai_request_timeout_seconds),
            out=print,
        )
    )
    path = options.report or vp.default_report_path(now())
    vp.write_report(report, path)
    print(f"Report: {path}")
    return code


def _seed_demo(args: argparse.Namespace) -> int:
    if not get_settings().demo_mode:
        print("Error: seed-demo only runs with DEMO_MODE=true.", file=sys.stderr)
        return 2
    with Session(get_engine()) as db:
        created = seed_demo(db)
        db.commit()
    print(f"Demo account ready: {DEMO_EMAIL}" if created else "An account exists; nothing to do.")
    return 0


def _simulate_event(args: argparse.Namespace) -> int:
    if not get_settings().demo_mode:
        print("Error: simulate-event only runs with DEMO_MODE=true.", file=sys.stderr)
        return 2
    try:
        with Session(get_engine()) as db:
            new = simulate_event(db, text=args.text, external_id=args.id or str(uuid.uuid4()))
            db.commit()
    except NoResultFound:
        print("Error: no demo account; run seed-demo first.", file=sys.stderr)
        return 1
    print("Event received. The bell will show it." if new else "Repeated event; nothing to do.")
    return 0


def _create_push_key(_: argparse.Namespace) -> int:
    print(new_private_key())
    return 0


def _protect_database(_: argparse.Namespace) -> int:
    settings = get_settings()
    if not settings.postgres_app_password:
        print(
            "POSTGRES_APP_PASSWORD is empty: the application uses the role that owns the tables, "
            "which can turn off the protection of the audit log."
        )
        return 0
    if settings.postgres_app_password == settings.postgres_password:
        print("Error: the two database passwords must be different.", file=sys.stderr)
        return 1
    with get_engine().begin() as connection:
        give_access(connection, settings.postgres_app_password)
    print(f"The application uses the role {APP_ROLE}.")
    return 0


def _verify_audit(args: argparse.Namespace) -> int:
    with Session(get_engine()) as db:
        count, broken, latest = audit.verify(db)
    if broken is not None:
        print(f"Error: the audit log is broken at entry {broken}.", file=sys.stderr)
        print(f"The {count} entries before it are intact; the last of them is {latest}.")
        return 1
    # Kept somewhere else, the latest hash also shows if entries were removed from the end.
    print(f"Audit log intact: {count} entries. Latest hash: {latest}")
    return 0


def _list_jobs(args: argparse.Namespace) -> int:
    with Session(get_engine()) as db:
        jobs = queue.list_needing_attention(db)
        for job in jobs:
            # repr: the kind can come from outside and must not reach the terminal raw.
            print(
                f"{job.id}  {job.status}  {job.kind!r}  attempts={job.attempts}  "
                f"{job.updated_at:%Y-%m-%d %H:%M}  {job.last_error or ''}"
            )
    if not jobs:
        print("No failed jobs.")
    return 0


def _retry_job(args: argparse.Namespace) -> int:
    with Session(get_engine()) as db:
        found = queue.retry(db, args.id)
        db.commit()
    if not found:
        print("Error: no failed job has that id.", file=sys.stderr)
        return 1
    print("The job will run again now.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-user", help="Create the initial (only) user.")
    create.add_argument("--email", required=True)
    create.add_argument("--name", required=True, help="Display name.")
    create.add_argument(
        "--password-stdin",
        action="store_true",
        help=f"Read the password from stdin. Otherwise {PASSWORD_ENV} or a hidden prompt is used.",
    )
    create.set_defaults(func=_create_user)
    demo = sub.add_parser("seed-demo", help="Create the demo account and data (DEMO_MODE only).")
    demo.set_defaults(func=_seed_demo)
    event = sub.add_parser(
        "simulate-event", help="Send an invented event to the demo account (DEMO_MODE only)."
    )
    event.add_argument("text", nargs="?", default=DEMO_EVENT, help="What happened.")
    event.add_argument("--id", help="The source's id; sending the same one twice does nothing.")
    event.set_defaults(func=_simulate_event)
    push_key = sub.add_parser(
        "create-push-key", help="Print a new value for PUSH_PRIVATE_KEY. It is not stored."
    )
    push_key.set_defaults(func=_create_push_key)
    protect = sub.add_parser(
        "protect-database",
        help="Give the application a role of its own (POSTGRES_APP_PASSWORD). After migrating.",
    )
    protect.set_defaults(func=_protect_database)
    verify_audit = sub.add_parser("verify-audit", help="Check that the audit log is intact.")
    verify_audit.set_defaults(func=_verify_audit)
    jobs = sub.add_parser("list-jobs", help="List the background jobs that failed for good.")
    jobs.set_defaults(func=_list_jobs)
    retry = sub.add_parser("retry-job", help="Run a failed background job again.")
    retry.add_argument("id", type=uuid.UUID, help="Job id, from list-jobs.")
    retry.set_defaults(func=_retry_job)
    verify = sub.add_parser(
        "verify-provider",
        help="Check catalog models against their provider (simulation unless --execute).",
        description=(
            "Without --execute nothing is sent to the provider. With --execute the input is "
            "counted by the provider, the estimate is shown, and one minimal generation per "
            "model runs only after confirmation. Estimates are not an invoice or a billing cap."
        ),
    )
    verify.add_argument("--provider", help="Catalog provider (default: AI_DEFAULT_PROVIDER).")
    verify.add_argument(
        "--model",
        action="append",
        help="Catalog model id; repeat for several (default: the provider's verified models).",
    )
    verify.add_argument("--execute", action="store_true", help="Make real provider calls.")
    verify.add_argument(
        "--yes", action="store_true", help="Skip the prompt (needs --execute and --max-cost-eur)."
    )
    verify.add_argument(
        "--max-cost-eur", type=_eur, help="Do not generate if the estimate is above this amount."
    )
    verify.add_argument(
        "--report",
        type=Path,
        help="Report path, outside the repository (default: ~/cielith-verify).",
    )
    verify.set_defaults(func=_verify_provider)
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
