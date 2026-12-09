"""Command line entry point: ``jobkb <command>``.

``bootstrap`` and ``create-key`` talk to the database directly. They are how the
first user and API key come into existence, since the HTTP API itself requires a key.
"""

import argparse
import asyncio
from collections.abc import Sequence
from datetime import timedelta

from jobkb import __version__
from jobkb.config import get_settings
from jobkb.core.db import Database, utcnow
from jobkb.core.errors import AppError
from jobkb.core.security import ALL_SCOPES, Scope
from jobkb.modules.identity.service import IdentityService


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run(
        "jobkb.main:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_config=None,  # logging is configured by the app factory
    )
    return 0


def _mcp(args: argparse.Namespace) -> int:
    from jobkb.mcp_server.stdio import run_stdio

    return asyncio.run(run_stdio(get_settings()))


def _database() -> Database:
    settings = get_settings()
    return Database(settings.sqlalchemy_url, pool_size=1, max_overflow=0)


def _parse_scopes(value: str) -> list[Scope]:
    try:
        return [Scope(item.strip()) for item in value.split(",") if item.strip()]
    except ValueError as exc:
        valid = ", ".join(scope.value for scope in Scope)
        raise argparse.ArgumentTypeError(f"{exc}. Valid scopes: {valid}") from exc


def _print_key(email: str, name: str, scopes: Sequence[str], raw_key: str) -> None:
    print(f"User:    {email}")
    print(f"Key:     {name}")
    print(f"Scopes:  {', '.join(scopes)}")
    print()
    print(f"API key: {raw_key}")
    print()
    print("This is the only time the key is shown. Store it somewhere safe.")


async def _create_key(
    *,
    email: str,
    display_name: str | None,
    key_name: str,
    scopes: Sequence[Scope],
    expires_days: int | None,
    create_user: bool,
) -> int:
    database = _database()
    try:
        async with database.session() as session:
            service = IdentityService(session)
            user = await service.get_user_by_email(email)
            if user is None:
                if not create_user:
                    print(f"No user with email {email}. Run 'jobkb bootstrap' first.")
                    return 1
                user = await service.create_user(email=email, display_name=display_name or email)

            expires_at = utcnow() + timedelta(days=expires_days) if expires_days else None
            api_key, raw_key = await service.create_api_key(
                user_id=user.id, name=key_name, scopes=scopes, expires_at=expires_at
            )
        _print_key(user.email, api_key.name, api_key.scopes, raw_key)
        return 0
    except AppError as exc:
        print(f"Error: {exc.detail or exc.code}")
        return 1
    finally:
        await database.dispose()


def _bootstrap(args: argparse.Namespace) -> int:
    return asyncio.run(
        _create_key(
            email=args.email,
            display_name=args.name,
            key_name=args.key_name,
            scopes=sorted(ALL_SCOPES),
            expires_days=None,
            create_user=True,
        )
    )


def _create_key_command(args: argparse.Namespace) -> int:
    return asyncio.run(
        _create_key(
            email=args.email,
            display_name=None,
            key_name=args.name,
            scopes=args.scopes,
            expires_days=args.expires_days,
            create_user=False,
        )
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jobkb", description="Job Application Knowledge Base")
    parser.add_argument("--version", action="version", version=f"jobkb {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="run the HTTP API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true", help="restart on code changes")
    serve.set_defaults(handler=_serve)

    mcp = commands.add_parser(
        "mcp",
        help="serve the agent tools over stdio, acting as the key in JOBKB_API_KEY",
    )
    mcp.set_defaults(handler=_mcp)

    bootstrap = commands.add_parser(
        "bootstrap",
        help="create a user (if missing) and an owner API key with every scope",
    )
    bootstrap.add_argument("--email", required=True)
    bootstrap.add_argument("--name", help="display name for a newly created user")
    bootstrap.add_argument("--key-name", default="owner")
    bootstrap.set_defaults(handler=_bootstrap)

    create_key = commands.add_parser("create-key", help="create an API key for an existing user")
    create_key.add_argument("--email", required=True)
    create_key.add_argument("--name", required=True, help="label for the key, e.g. the agent")
    create_key.add_argument(
        "--scopes",
        type=_parse_scopes,
        default=[Scope.READ],
        help="comma-separated: read, write, sensitive, admin (default: read)",
    )
    create_key.add_argument("--expires-days", type=int, help="key lifetime; omit for no expiry")
    create_key.set_defaults(handler=_create_key_command)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result: int = args.handler(args)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
