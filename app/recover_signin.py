"""Break-glass recovery CLI (Phase 6).

Reopens setup for sign-in settings only, revokes console sessions and pending logins,
and prints one new single-use setup code. No web route. Run as the service user:

  python -m app.recover_signin
  docker compose exec signops python -m app.recover_signin
"""

from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Reopen SignOps sign-in setup and print a one-time setup code.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip the confirmation prompt (non-interactive hosts only).",
    )
    args = parser.parse_args(argv)

    interactive = sys.stdin.isatty()
    if args.yes and interactive:
        print(
            "Refusing --yes on an interactive terminal. Confirm at the prompt, "
            "or run from a non-interactive host (for example docker compose exec).",
            file=sys.stderr,
        )
        return 2
    if not args.yes:
        if not interactive:
            print(
                "Refusing to run without confirmation on a non-interactive terminal. "
                "Re-run with --yes after reviewing the recovery docs.",
                file=sys.stderr,
            )
            return 2
        answer = input(
            "This revokes every console session and reopens setup for sign-in only. "
            "Directory and signature data are kept. Continue? [y/N] "
        ).strip().lower()
        if answer not in {"y", "yes"}:
            print("Cancelled.", file=sys.stderr)
            return 1

    from app.db import init_db
    from app import setup_wizard

    init_db()
    overrides = setup_wizard.env_signin_overrides()
    code = setup_wizard.begin_recovery(actor="server-recovery")
    print("SignOps recovery started.")
    print("Setup is open for sign-in settings only.")
    print(
        f"One-time setup code (expires in {setup_wizard.SETUP_CODE_TTL_SECONDS // 60} minutes; "
        f"recovery window {setup_wizard.RECOVERY_TTL_SECONDS // 60} minutes):"
    )
    print(code)
    print("Open /setup on this install and enter the code. Do not share it in chat or tickets.")
    print("Localhost unlock without the code is disabled during recovery.")
    if overrides:
        print(
            "Environment overrides wizard IdP settings (change these on the server if they conflict): "
            + ", ".join(overrides)
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
