"""Delete old activity windows, so only as much history as the reports need is kept (PDPA: keep data no longer
than necessary). Run it on a schedule -- e.g. a nightly cron / systemd timer on the server:

    # every day at 02:30, keep 90 days
    30 2 * * *  cd /var/www/camera && docker compose exec -T backend python -m app.activity_retention --days 90

or once by hand:

    python -m app.activity_retention --days 90
    python -m app.activity_retention --days 90 --dry-run

Only ActivityWindow rows are removed; devices, their tokens and the monitoring-notice audit trail are kept.
"""

import argparse
import sys
from datetime import timedelta

from sqlalchemy import delete, func, select

from app.database import SessionLocal, utcnow
from app.models import ActivityWindow

DEFAULT_RETENTION_DAYS = 90


def purge(db, days: int, dry_run: bool = False) -> int:
    """Delete activity windows whose start is older than `days` days. Returns how many rows match / were deleted."""
    if days < 1:
        raise ValueError("days must be at least 1")
    cutoff = utcnow() - timedelta(days=days)
    matched = db.scalar(select(func.count()).select_from(ActivityWindow).where(ActivityWindow.window_start < cutoff)) or 0
    if not dry_run and matched:
        db.execute(delete(ActivityWindow).where(ActivityWindow.window_start < cutoff))
        db.commit()
    return int(matched)


def _main(argv: list) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.activity_retention", description="Delete old activity windows.")
    ap.add_argument("--days", type=int, default=DEFAULT_RETENTION_DAYS, help=f"days to keep (default {DEFAULT_RETENTION_DAYS})")
    ap.add_argument("--dry-run", action="store_true", help="report how many rows would be deleted, delete nothing")
    args = ap.parse_args(argv)
    try:
        with SessionLocal() as db:
            n = purge(db, args.days, dry_run=args.dry_run)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    verb = "would delete" if args.dry_run else "deleted"
    print(f"{verb} {n} activity window(s) older than {args.days} day(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
