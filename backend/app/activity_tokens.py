"""Device tokens for the activity agent (/api/agent): what each office PC signs in with.

A token looks like `ws_agent_<43 random characters>`. It is shown once when the device is registered; only its
SHA-256 hash is stored, so a leaked database doesn't leak working tokens. Each token belongs to one ActivityDevice
and can be revoked per PC. This is the same trust model as the integration API keys (app.api_keys), but a device
token can only do two things: post its own activity windows and read its own config. It can never read data.

Register and manage devices from the dashboard API (/api/activity/devices, needs setup.manage), or on the server:

    python -m app.activity_tokens create "Reception PC" --employee EMP-010
    python -m app.activity_tokens list
    python -m app.activity_tokens revoke <id>
"""

import argparse
import hashlib
import secrets
import sys
from dataclasses import dataclass
from datetime import timedelta
from typing import Optional

from fastapi import Depends, Request
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import SessionLocal, get_db, utcnow
from app.errors import ApiError
from app.models import ActivityDevice, Employee

TOKEN_PREFIX = "ws_agent_"

# last_seen_at is written at most this often per device, so the ingest doesn't write the device row on every batch.
_TOUCH_EVERY = timedelta(minutes=1)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def create_device(
    db: Session,
    label: str,
    employee: Optional[Employee] = None,
    hostname: Optional[str] = None,
    enrolled_by_id: Optional[str] = None,
) -> tuple[ActivityDevice, str]:
    """Register a PC and return it with the raw token (the only time the raw token exists). Caller commits."""
    label = (label or "").strip()
    if not label:
        raise ApiError(400, "Give the PC a label, e.g. 'Reception PC' or the asset tag")
    if len(label) > 80:
        raise ApiError(400, "Label is too long (80 characters at most)")
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    device = ActivityDevice(
        label=label,
        hostname=(hostname or None),
        token_prefix=raw[: len(TOKEN_PREFIX) + 6],
        token_hash=hash_token(raw),
        employee_id=(employee.id if employee else None),
        enrolled_by_id=enrolled_by_id,
    )
    db.add(device)
    return device, raw


# ---------------------------------------------------------------- request authentication

_bearer = HTTPBearer(auto_error=False, description="Authorization: Bearer ws_agent_...")
_header = APIKeyHeader(name="X-Device-Key", auto_error=False, description="X-Device-Key: ws_agent_...")


@dataclass
class AgentDevice:
    """The office PC calling the agent API, resolved from its device token."""

    id: str
    label: str
    employee_id: Optional[str]
    ip: Optional[str]


def current_device(
    request: Request,
    bearer: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
    header_key: Optional[str] = Depends(_header),
    db: Session = Depends(get_db),
) -> AgentDevice:
    raw = (header_key or (bearer.credentials if bearer else "") or "").strip()
    if not raw:
        raise ApiError(401, "Device token required. Send it as 'X-Device-Key: <token>' or 'Authorization: Bearer <token>'.")
    if not raw.startswith(TOKEN_PREFIX):
        raise ApiError(401, "That isn't a WorkSight device token. Tokens start with 'ws_agent_'.")
    device = db.scalar(select(ActivityDevice).where(ActivityDevice.token_hash == hash_token(raw)))
    if device is None:
        raise ApiError(401, "Invalid device token")
    if device.revoked_at is not None:
        raise ApiError(401, "This device has been removed. Ask your admin to register it again.")

    now = utcnow()
    if device.last_seen_at is None or now - device.last_seen_at >= _TOUCH_EVERY:
        device.last_seen_at = now
        db.commit()

    ip = request.headers.get("x-real-ip") or (request.client.host if request.client else None)
    return AgentDevice(id=device.id, label=device.label, employee_id=device.employee_id, ip=ip)


# ---------------------------------------------------------------- command line


def _main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.activity_tokens", description="Manage activity-agent devices.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create", help="register a PC (token printed once)")
    c.add_argument("label", help="a name for the PC, e.g. 'Reception PC'")
    c.add_argument("--employee", help="employeeCode of the person who uses this PC", default=None)
    c.add_argument("--hostname", help="the PC's hostname", default=None)
    sub.add_parser("list", help="list registered devices")
    r = sub.add_parser("revoke", help="remove a device")
    r.add_argument("id")
    args = parser.parse_args(argv)

    from app.database import engine

    ActivityDevice.__table__.create(engine, checkfirst=True)  # in case the backend hasn't restarted since this was added
    with SessionLocal() as db:
        if args.cmd == "create":
            emp = None
            if args.employee:
                emp = db.scalar(select(Employee).where(func.upper(Employee.employee_code) == args.employee.strip().upper()))
                if emp is None:
                    print(f"error: no employee with code '{args.employee}'", file=sys.stderr)
                    return 2
            try:
                device, raw = create_device(db, args.label, employee=emp, hostname=args.hostname)
            except ApiError as exc:
                print(f"error: {exc.message}", file=sys.stderr)
                return 2
            db.commit()
            who = f" for {emp.full_name} ({emp.employee_code})" if emp else ""
            print(f"Registered device {device.id}{who}.")
            print("Copy this token into that PC's agent config now, it won't be shown again:")
            print(raw)
        elif args.cmd == "list":
            for d in db.scalars(select(ActivityDevice).order_by(ActivityDevice.created_at)).all():
                state = "removed" if d.revoked_at else "active"
                seen = d.last_seen_at.isoformat(timespec="seconds") + "Z" if d.last_seen_at else "never"
                emp = f" -> {d.employee.employee_code}" if d.employee else ""
                print(f"{d.id}  {d.token_prefix}...  {state:7}  last seen {seen:22}  {d.label}{emp}")
        elif args.cmd == "revoke":
            d = db.get(ActivityDevice, args.id)
            if d is None:
                print("error: no device with that id", file=sys.stderr)
                return 2
            d.revoked_at = d.revoked_at or utcnow()
            db.commit()
            print(f"Removed {d.label} ({d.token_prefix}...)")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
