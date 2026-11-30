"""Agent API used by the office-PC activity agent (authenticated with a per-device token, X-Device-Key).

Like /api/internal, this router has its own authentication (app.activity_tokens.current_device) and is therefore
outside the user permission table in app.permissions. A device token can only reach these two endpoints: read its
config and post its own activity windows. It can never read anyone's data.

What is accepted here is input PRESENCE, never content: how many seconds of a window had any input, the foreground
application's name, and whether the screen was locked. Keystrokes, key codes, text, mouse coordinates and window
titles are neither sent by the agent nor accepted here.
"""

import re
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.activity_tokens import AgentDevice, current_device
from app.database import get_db, utcnow
from app.errors import ApiError
from app.models import ActivityDevice, ActivityWindow
from app.security import json_body

router = APIRouter(prefix="/api/agent", tags=["agent"])

MAX_WINDOWS_PER_BATCH = 1000
MIN_WINDOW_SECONDS = 1
MAX_WINDOW_SECONDS = 3600
_APP_RE = re.compile(r"[^a-z0-9._-]")

# Defaults the agent polls for. Kept here (not a keystroke logger's config): sampling cadence and whether to record
# the foreground application name at all. Admins who don't want app names set collectForegroundApp to false.
DEFAULT_CONFIG = {
    "windowSeconds": 60,      # length of each reported window
    "sampleSeconds": 5,       # how often the agent reads the idle timer inside a window
    "idleThresholdSeconds": 60,  # no input for this long => the person is treated as away/idle
    "collectForegroundApp": True,
    "flushEverySeconds": 60,  # how often the agent posts a batch
}


@router.get("/config")
def config(device: AgentDevice = Depends(current_device)):
    """What the agent should collect and how often. The agent polls this so settings change without a reinstall."""
    cfg = dict(DEFAULT_CONFIG)
    try:  # allow central override from the Settings page if an "activity" section exists
        from app.services import settings_store

        saved = settings_store.get("activity") or {}
        for k in DEFAULT_CONFIG:
            if k in saved:
                cfg[k] = saved[k]
    except Exception:
        pass
    return {"success": True, "data": cfg}


def _clean_app(raw) -> str | None:
    if not raw:
        return None
    app = _APP_RE.sub("", str(raw).strip().lower())[:60]
    return app or None


def _parse_start(raw) -> datetime:
    """A window-start a PC sent -> naive UTC, rejecting clock skew and anything older than ~2 days."""
    if not raw:
        raise ApiError(400, "Each window needs a 'start' time (ISO 8601 with an offset)")
    try:
        dt = datetime.fromisoformat(str(raw))
    except ValueError:
        raise ApiError(400, f"Invalid window start: {raw}")
    if dt.tzinfo is None:
        raise ApiError(400, f"Window start '{raw}' needs a UTC offset, e.g. 2026-11-30T09:00:00+05:30")
    dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    now = utcnow()
    if dt > now + timedelta(minutes=2) or dt < now - timedelta(days=2):
        raise ApiError(400, "A window start is outside the accepted range (clock skew or too old)")
    return dt.replace(microsecond=0)


@router.post("/activity")
def ingest(body: dict = Depends(json_body), device: AgentDevice = Depends(current_device), db: Session = Depends(get_db)):
    """Store a batch of activity windows from one PC. Idempotent: resending a window updates it, never duplicates."""
    windows = body.get("windows")
    if not isinstance(windows, list):
        raise ApiError(400, "Send 'windows': a list of {start, seconds, activeSeconds, app?, locked?}")
    if len(windows) > MAX_WINDOWS_PER_BATCH:
        raise ApiError(400, f"Too many windows in one batch (at most {MAX_WINDOWS_PER_BATCH})")

    # Record what the PC says about itself (host/OS/agent version), lightly.
    dev = db.get(ActivityDevice, device.id)
    if dev is None:  # revoked between auth and here
        raise ApiError(401, "This device has been removed.")
    host = body.get("hostname")
    if host and not dev.hostname:
        dev.hostname = str(host)[:200]
    if body.get("os"):
        dev.os = str(body["os"])[:120]
    if body.get("agentVersion"):
        dev.agent_version = str(body["agentVersion"])[:40]

    stored = 0
    for w in windows:
        if not isinstance(w, dict):
            raise ApiError(400, "Each window must be an object")
        seconds = int(w.get("seconds") or DEFAULT_CONFIG["windowSeconds"])
        if not (MIN_WINDOW_SECONDS <= seconds <= MAX_WINDOW_SECONDS):
            raise ApiError(400, f"'seconds' must be {MIN_WINDOW_SECONDS}..{MAX_WINDOW_SECONDS}")
        active = int(w.get("activeSeconds") or 0)
        active = max(0, min(active, seconds))  # can't be active longer than the window
        locked = bool(w.get("locked", False))
        row = {
            "id": uuid.uuid4().hex,
            "device_id": dev.id,
            "employee_id": dev.employee_id,  # denormalised; survives a later re-assignment of the PC
            "window_start": _parse_start(w.get("start")),
            "window_seconds": seconds,
            "active_seconds": 0 if locked else active,
            "mouse_events": 0 if locked else max(0, min(int(w.get("mouseEvents") or 0), 1_000_000)),
            "foreground_app": None if locked else _clean_app(w.get("app")),
            "locked": locked,
        }
        stmt = (
            pg_insert(ActivityWindow)
            .values(**row)
            .on_conflict_do_update(
                constraint="ActivityWindow_deviceId_windowStart_key",
                # NOTE: on_conflict set_ keys are emitted as literal SQL column names (unlike .values(), which maps
                # ORM attribute -> column), so these MUST be the real DB column names, not the snake_case attrs.
                set_={
                    "activeSeconds": row["active_seconds"],
                    "mouseEvents": row["mouse_events"],
                    "foregroundApp": row["foreground_app"],
                    "locked": row["locked"],
                    "windowSeconds": row["window_seconds"],
                    "employeeId": row["employee_id"],
                },
            )
        )
        db.execute(stmt)
        stored += 1

    db.commit()
    return {"success": True, "data": {"stored": stored}}
