"""Manager views for office-PC activity: register PCs, list them, and read per-employee active-vs-idle time.

These are dashboard endpoints for signed-in users, so they go through the usual permission table (app.permissions):
reading activity needs reports.view; registering or removing a PC needs setup.manage. Employees (EMPLOYEE role)
can't reach these at all. Raw window content is never exposed beyond aggregate active/idle minutes.
"""

from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.activity_tokens import create_device
from app.database import get_db, utcnow
from app.errors import ApiError
from app.models import ActivityDevice, ActivityWindow, Employee, RecognitionEvent
from app.office_time import OFFICE_TZ, iso, local_date, office_time_utc
from app.permissions import Perm
from app.security import AuthUser, current_user, json_body, require_perm

router = APIRouter(prefix="/api/activity", tags=["activity"])

reports = require_perm(Perm.REPORTS_VIEW)
setup = require_perm(Perm.SETUP_MANAGE)
MAX_RANGE_DAYS = 92

# Anti-evasion (spacebar wedge / mouse jiggler / auto-clicker) heuristics. These NEVER look at content; they only
# compare the shape of the activity with the camera's "was at the desk" signal and with what a human day looks like.
AUTOMATION_RUN_MIN = 120      # a continuous run of 100%-active, same-app, unlocked minutes this long looks automated
ABSENCE_MIN_ACTIVE_MIN = 60   # only consider "active but not seen" once there is at least this much active time
ABSENCE_SEEN_RATIO = 0.15     # ...and the camera saw them in fewer than this fraction of the active minutes


def _find_employee(db: Session, code: str) -> Employee:
    emp = db.scalar(select(Employee).where(func.upper(Employee.employee_code) == (code or "").strip().upper()))
    if emp is None:
        raise ApiError(404, f"No employee with code '{code}'")
    return emp


def _device_json(d: ActivityDevice) -> dict:
    return {
        "id": d.id,
        "label": d.label,
        "hostname": d.hostname,
        "employeeCode": d.employee.employee_code if d.employee else None,
        "employeeName": d.employee.full_name if d.employee else None,
        "os": d.os,
        "agentVersion": d.agent_version,
        "lastSeenAt": iso(d.last_seen_at),
        "noticeAckAt": iso(d.notice_ack_at),
        "isActive": d.revoked_at is None,
        "createdAt": iso(d.created_at),
    }


@router.get("/devices")
def list_devices(db: Session = Depends(get_db), user: AuthUser = Depends(reports)):
    rows = db.scalars(select(ActivityDevice).order_by(ActivityDevice.created_at)).all()
    return {"success": True, "data": [_device_json(d) for d in rows]}


@router.post("/devices")
def register_device(body: dict = Depends(json_body), db: Session = Depends(get_db), user: AuthUser = Depends(setup)):
    """Register one office PC. Returns the device token ONCE -- copy it into that PC's agent config."""
    emp = _find_employee(db, body["employeeCode"]) if body.get("employeeCode") else None
    device, raw = create_device(
        db,
        label=body.get("label", ""),
        employee=emp,
        hostname=body.get("hostname"),
        enrolled_by_id=user.id,
    )
    if body.get("noticeAck"):  # the employee acknowledged the monitoring policy at install time
        device.notice_ack_at = utcnow()
    db.commit()
    data = _device_json(device)
    data["token"] = raw  # shown only here, never again
    return {"success": True, "data": data}


@router.patch("/devices/{device_id}")
def update_device(device_id: str, body: dict = Depends(json_body), db: Session = Depends(get_db), user: AuthUser = Depends(setup)):
    """Re-assign the PC to a different employee, rename it, or record the monitoring-notice acknowledgement."""
    d = db.get(ActivityDevice, device_id)
    if d is None or d.revoked_at is not None:
        raise ApiError(404, "No such device")
    if "label" in body and str(body["label"]).strip():
        d.label = str(body["label"]).strip()[:80]
    if "employeeCode" in body:
        d.employee_id = _find_employee(db, body["employeeCode"]).id if body["employeeCode"] else None
    if body.get("noticeAck"):
        d.notice_ack_at = utcnow()
    db.commit()
    return {"success": True, "data": _device_json(d)}


@router.post("/devices/{device_id}/revoke")
def revoke_device(device_id: str, db: Session = Depends(get_db), user: AuthUser = Depends(setup)):
    d = db.get(ActivityDevice, device_id)
    if d is None:
        raise ApiError(404, "No such device")
    d.revoked_at = d.revoked_at or utcnow()
    db.commit()
    return {"success": True, "data": _device_json(d)}


def _range(frm: str | None, to: str | None) -> tuple[date, date]:
    if not frm or not to:
        raise ApiError(400, "from and to are required (YYYY-MM-DD, office dates)")
    try:
        start, end = date.fromisoformat(frm), date.fromisoformat(to)
    except ValueError:
        raise ApiError(400, "from and to must be YYYY-MM-DD")
    if end < start:
        raise ApiError(400, "to must be on or after from")
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise ApiError(400, f"The range is limited to {MAX_RANGE_DAYS} days")
    return start, end


def _automation_run_minutes(windows: list) -> int:
    """Longest unbroken run of pegged (100%-active), unlocked, same-foreground-app minutes, in whole minutes.

    `windows` is a list of (window_start, window_seconds, active_seconds, locked, app). A stuck key or a jiggler
    produces exactly this -- a long run of maxed-out activity in one app with the screen never locked -- whereas a
    real person switches apps, pauses and locks the screen. Content is never inspected; only this coarse shape.
    """
    best = run = 0
    prev_end = None
    run_app = None
    for ws, secs, active, locked, app in windows:
        pegged = (not locked) and secs > 0 and active >= secs
        adjacent = prev_end is not None and abs((ws - prev_end).total_seconds()) <= 10
        if pegged and adjacent and app == run_app:
            run += secs
        elif pegged:
            run, run_app = secs, app
        else:
            run, run_app = 0, None
        best = max(best, run)
        prev_end = ws + timedelta(seconds=secs)
    return int(best // 60)


@router.get("/employees/{code}/summary")
def employee_summary(
    code: str,
    frm: str = Query(..., alias="from", description="office date YYYY-MM-DD"),
    to: str = Query(..., description="office date YYYY-MM-DD"),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(reports),
):
    """Per-day active-vs-idle minutes for one employee, from the activity agent on their PC(s).

    `activeMinutes` is time with keyboard/mouse input; `coveredMinutes` is how much of the day the agent reported
    at all (so you can tell "idle" from "PC off / agent not running"). Pair this with camera desk-presence: at the
    desk (camera) + input (agent) is the strong "actually working" signal.
    """
    emp = _find_employee(db, code)
    start, end = _range(frm, to)
    # office-local day range -> naive-UTC bounds [lo, hi)
    lo = office_time_utc(start, "00:00")
    hi = office_time_utc(end + timedelta(days=1), "00:00")

    rows = db.execute(
        select(
            ActivityWindow.window_start,
            ActivityWindow.window_seconds,
            ActivityWindow.active_seconds,
            ActivityWindow.locked,
            ActivityWindow.foreground_app,
        ).where(
            ActivityWindow.employee_id == emp.id,
            ActivityWindow.window_start >= lo,
            ActivityWindow.window_start < hi,
        )
    ).all()

    # Camera cross-check: the office-local minutes the cameras actually saw this employee (face matches). A spacebar
    # wedge or mouse jiggler can make the PC look active but cannot put a face at the desk, so "active but not seen"
    # is the strong tell. Sightings are ~every 30 s while visible, so we count distinct minutes seen, per day.
    seen_at_rows = db.scalars(
        select(RecognitionEvent.seen_at).where(
            RecognitionEvent.employee_id == emp.id,
            RecognitionEvent.seen_at >= lo,
            RecognitionEvent.seen_at < hi,
        )
    ).all()

    # bucket by office-local date
    days: dict[str, dict] = {}
    cur = start
    while cur <= end:
        days[cur.isoformat()] = {
            "date": cur.isoformat(),
            "activeSeconds": 0,
            "coveredSeconds": 0,
            "firstActiveAt": None,
            "lastActiveAt": None,
            "_windows": [],
            "_seen": set(),
        }
        cur += timedelta(days=1)

    for seen_at in seen_at_rows:
        loc = seen_at.replace(tzinfo=timezone.utc).astimezone(OFFICE_TZ)
        d = days.get(loc.date().isoformat())
        if d is not None:
            d["_seen"].add(loc.strftime("%H:%M"))

    for window_start, window_seconds, active_seconds, locked, app in rows:
        d = days.get(local_date(window_start))
        if d is None:
            continue
        d["coveredSeconds"] += window_seconds
        d["activeSeconds"] += active_seconds
        d["_windows"].append((window_start, window_seconds, active_seconds, locked, app))
        if active_seconds > 0:
            at = iso(window_start)
            if d["firstActiveAt"] is None or window_start < d["_first_raw"]:
                d["firstActiveAt"], d["_first_raw"] = at, window_start
            if d["lastActiveAt"] is None or window_start > d["_last_raw"]:
                d["lastActiveAt"], d["_last_raw"] = at, window_start

    out = []
    for d in days.values():
        d.pop("_first_raw", None)
        d.pop("_last_raw", None)
        windows = sorted(d.pop("_windows"), key=lambda w: w[0])
        seen_minutes = len(d.pop("_seen"))
        active_minutes = d["activeSeconds"] / 60
        run_minutes = _automation_run_minutes(windows)
        d["activeMinutes"] = round(active_minutes, 1)
        d["coveredMinutes"] = round(d["coveredSeconds"] / 60, 1)
        d["seenMinutes"] = seen_minutes
        d["longestActiveRunMinutes"] = run_minutes
        # Soft warning: an improbably long, flat, single-app active run (stuck key / jiggler / auto-clicker).
        d["automationSuspected"] = run_minutes >= AUTOMATION_RUN_MIN
        # Strong flag: a lot of "active" time while the camera barely saw the person at all.
        d["activeButAbsent"] = (
            active_minutes >= ABSENCE_MIN_ACTIVE_MIN and seen_minutes < max(10, active_minutes * ABSENCE_SEEN_RATIO)
        )
        out.append(d)

    return {
        "success": True,
        "data": {
            "employeeCode": emp.employee_code,
            "fullName": emp.full_name,
            "from": start.isoformat(),
            "to": end.isoformat(),
            "days": out,
        },
    }
